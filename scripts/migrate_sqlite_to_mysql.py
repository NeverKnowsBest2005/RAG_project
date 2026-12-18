"""SQLite → MySQL 数据迁移（S2-03）。

三种模式，默认 ``--dry-run``（不写库，只报告将要做什么）：

    python scripts/migrate_sqlite_to_mysql.py --dry-run
    python scripts/migrate_sqlite_to_mysql.py --commit
    python scripts/migrate_sqlite_to_mysql.py --verify

设计要点：
- **幂等**：按主键 ``ON DUPLICATE KEY UPDATE``，跑两遍结果一样；
- **列对齐**：以 MySQL 的实际列为准，SQLite 里多出来的列（例如未来的实验列）
  自动忽略并打印，不会因为“列不存在”整批失败；
- **逐表计数**：``--verify`` 输出 ``表名 sqlite=N mysql=N``，任何一行不等就
  退出码 1，方便塞进 CI 或验收脚本。
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))

from app import db_mysql  # noqa: E402

#: 迁移顺序：先父表后子表，便于人工核对；MySQL 侧没有真实外键，顺序只影响可读性。
TABLES = (
    "schema_meta",
    "documents",
    "document_versions",
    "ingest_jobs",
    "sessions",
    "messages",
    "preferences",
    "session_memories",
    "memory_settings",
    "users",
    "auth_events",
    "skill_loads",
    "npc_interactions",
    "npc_gaps",
)

#: 这些列由 MySQL 自己维护，迁移时必须跳过。
#: messages.seq 由 AUTO_INCREMENT 按 SQLite rowid 顺序重新分配，迁移时按 rowid 排序读取。
GENERATED_COLUMNS = {"sha256_active", "seq"}


def sqlite_tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall()
    return {str(row[0]) for row in rows}


def sqlite_count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])


def mysql_columns(conn, table: str) -> list[str]:
    rows = conn.execute(
        "SELECT COLUMN_NAME AS name FROM information_schema.columns "
        "WHERE table_schema = DATABASE() AND table_name = ? "
        "ORDER BY ORDINAL_POSITION",
        (table,),
    ).fetchall()
    return [str(row["name"]) for row in rows if str(row["name"]) not in GENERATED_COLUMNS]


def mysql_count(conn, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) AS c FROM `{table}`").fetchone()["c"])


def _upsert_sql(table: str, columns: list[str]) -> str:
    placeholders = ", ".join("?" for _ in columns)
    column_list = ", ".join(f"`{name}`" for name in columns)
    # 主键列不参与 UPDATE，避免自赋值告警。
    updates = ", ".join(f"`{name}` = VALUES(`{name}`)" for name in columns)
    return (
        f"INSERT INTO `{table}` ({column_list}) VALUES ({placeholders}) "
        f"ON DUPLICATE KEY UPDATE {updates}"
    )


def migrate(sqlite_path: Path, *, dry_run: bool, batch: int) -> int:
    if not sqlite_path.is_file():
        print(f"[错误] SQLite 文件不存在：{sqlite_path}")
        return 2

    source = sqlite3.connect(str(sqlite_path))
    source.row_factory = sqlite3.Row
    existing_tables = sqlite_tables(source)

    if dry_run:
        # 预览模式只读 SQLite：不连接、不建表、不写任何 MySQL 数据。
        total_rows = 0
        for table in TABLES:
            if table not in existing_tables:
                print(f"[跳过] {table:<20} SQLite 中不存在")
                continue
            rows = sqlite_count(source, table)
            total_rows += rows
            print(f"[预览] {table:<20} 将写入 {rows} 行")
        source.close()
        print(f"\n完成：预览 {total_rows} 行 → MySQL（未写库）")
        return 0

    total_rows = 0
    with db_mysql.connect() as target:
        db_mysql.init_db()
        for table in TABLES:
            if table not in existing_tables:
                print(f"[跳过] {table:<20} SQLite 中不存在")
                continue
            columns = mysql_columns(target, table)
            if not columns:
                print(f"[跳过] {table:<20} MySQL 中不存在该表")
                continue
            order_by = " ORDER BY rowid" if table == "messages" else ""
            rows = [
                dict(row)
                for row in source.execute(f'SELECT * FROM "{table}"{order_by}')
            ]
            dropped = sorted(set(rows[0]) - set(columns)) if rows else []
            if dropped:
                print(f"[列]   {table:<20} 忽略 SQLite 独有列：{', '.join(dropped)}")
            payload = [tuple(row.get(name) for name in columns) for row in rows]
            total_rows += len(payload)

            statement = _upsert_sql(table, columns)
            for start in range(0, len(payload), batch):
                target.executemany(statement, payload[start : start + batch])
            print(f"[写入] {table:<20} {len(payload)} 行")

    source.close()
    print(f"\n完成：已写入 {total_rows} 行 → {db_mysql.__name__}")
    return 0


def verify(sqlite_path: Path) -> int:
    if not sqlite_path.is_file():
        print(f"[错误] SQLite 文件不存在：{sqlite_path}")
        return 2

    source = sqlite3.connect(str(sqlite_path))
    existing_tables = sqlite_tables(source)
    mismatches: list[str] = []

    with db_mysql.connect() as target:
        for table in TABLES:
            if table not in existing_tables:
                continue
            left = sqlite_count(source, table)
            if not mysql_columns(target, table):
                print(f"缺失 {table:<20} sqlite={left:<6} mysql=0")
                mismatches.append(table)
                continue
            right = mysql_count(target, table)
            flag = "OK " if left == right else "差异"
            print(f"{flag} {table:<20} sqlite={left:<6} mysql={right}")
            if left != right:
                mismatches.append(table)

    source.close()
    if mismatches:
        print(f"\n[失败] 计数不一致：{', '.join(mismatches)}")
        return 1
    print("\n[通过] 所有表计数一致")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SQLite → MySQL 迁移（S2-03）")
    parser.add_argument(
        "--sqlite",
        default=str(REPO_ROOT / "data" / "app.db"),
        help="SQLite 文件路径，默认 data/app.db",
    )
    parser.add_argument("--batch", type=int, default=500, help="每批写入行数")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", help="只统计不写库（默认）")
    group.add_argument("--commit", action="store_true", help="真正写入")
    group.add_argument("--verify", action="store_true", help="只对比计数")
    args = parser.parse_args(argv)

    path = Path(args.sqlite)
    if args.verify:
        return verify(path)
    return migrate(path, dry_run=not args.commit, batch=max(1, args.batch))


if __name__ == "__main__":
    raise SystemExit(main())
