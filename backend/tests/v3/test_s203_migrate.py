"""S2-03 迁移脚本测试（需要 MySQL，连不上自动 skip）。

测试思路：先用 SQLite 后端造一份“真实形状”的数据（文档 + 任务 + 会话 + 消息），
再切到 MySQL 后端跑脚本，最后逐表比计数。

三个必须验证的点：
- ``--dry-run`` 不写库（很多人会在这里翻车：预览模式偷偷写了）；
- ``--commit`` 幂等（跑第二遍计数不变）；
- 源库多出来的列被忽略而不是整批失败。
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = REPO_ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import migrate_sqlite_to_mysql as migration  # noqa: E402

STAMP = "2026-12-14T20:00:00+08:00"


def _seed_sqlite(data_dir: Path, env) -> Path:
    """用 sqlite 后端造数据，返回 app.db 路径。"""
    with env(DB_BACKEND="sqlite", APP_DATA_DIR=str(data_dir)):
        from app import db

        db.init_db()
        for index in range(2):
            doc_id = f"doc_{index}"
            db.create_document_with_job(
                {
                    "doc_id": doc_id,
                    "kb_id": "default",
                    "doc_name": f"制度{index}.md",
                    "mime": "text/markdown",
                    "size_bytes": 10,
                    "sha256": str(index) * 64,
                    "version": 1,
                    "status": "ready",
                    "chunk_count": 2,
                    "embedding_model": "hash",
                    "error_code": None,
                    "error_message": None,
                    "created_at": STAMP,
                    "updated_at": STAMP,
                },
                {
                    "job_id": f"job_{index}",
                    "doc_id": doc_id,
                    "status": "ready",
                    "stage": "ready",
                    "progress": 100,
                    "attempts": 1,
                    "error_code": None,
                    "error_message": None,
                    "created_at": STAMP,
                    "updated_at": STAMP,
                },
                f"uploads/{doc_id}/original.md",
            )

        db.create_session("demo-user", "迁移测试", session_id="s_1")
        for index in range(3):
            db.create_message(f"m{index}", "s_1", "user", f"第{index}句")
        db.upsert_preference("demo-user", "answer_style", "表格")

    return data_dir / "app.db"


def test_dry_run_does_not_connect_to_mysql(tmp_path, capsys, env, monkeypatch) -> None:
    """预览模式只读 SQLite，即使 MySQL 不可用也不应连接/建表。"""
    sqlite_path = _seed_sqlite(tmp_path / "source", env)

    def _boom(*args, **kwargs):
        raise AssertionError("--dry-run 不应连接 MySQL")

    monkeypatch.setattr(migration.db_mysql, "connect", _boom)
    code = migration.main(["--sqlite", str(sqlite_path), "--dry-run"])
    assert code == 0
    out = capsys.readouterr().out
    assert "将写入" in out
    assert "未写库" in out


def test_dry_run_writes_nothing(mysql_env, tmp_path, capsys, env) -> None:
    sqlite_path = _seed_sqlite(tmp_path / "source", env)

    code = migration.main(["--sqlite", str(sqlite_path), "--dry-run"])

    assert code == 0
    assert "将写入" in capsys.readouterr().out
    with mysql_env.connect() as conn:
        assert mysql_env.document_counts()["total"] == 0


def test_commit_copies_all_tables_and_is_idempotent(mysql_env, tmp_path, capsys, env) -> None:
    sqlite_path = _seed_sqlite(tmp_path / "source", env)

    assert migration.main(["--sqlite", str(sqlite_path), "--commit"]) == 0
    assert mysql_env.document_counts()["total"] == 2
    assert mysql_env.list_documents()[1] == 2

    # 第二遍：upsert 不应产生重复行
    assert migration.main(["--sqlite", str(sqlite_path), "--commit"]) == 0
    assert mysql_env.list_documents()[1] == 2

    # 消息顺序必须与源库一致
    items, total = mysql_env.list_messages("s_1")
    assert total == 3
    assert [item["content"] for item in items] == ["第0句", "第1句", "第2句"]

    capsys.readouterr()
    assert migration.main(["--sqlite", str(sqlite_path), "--verify"]) == 0
    assert "所有表计数一致" in capsys.readouterr().out


def test_verify_detects_missing_rows(mysql_env, tmp_path, capsys, env) -> None:
    sqlite_path = _seed_sqlite(tmp_path / "source", env)
    assert migration.main(["--sqlite", str(sqlite_path), "--commit"]) == 0

    # 源库多一条，目标库没同步 → 必须报差异并返回 1
    with sqlite3.connect(str(sqlite_path)) as conn:
        conn.execute(
            "INSERT INTO sessions (session_id, user_id, title, status, created_at, updated_at) "
            "VALUES ('s_extra', 'demo-user', 'x', 'active', ?, ?)",
            (STAMP, STAMP),
        )
        conn.commit()

    assert migration.main(["--sqlite", str(sqlite_path), "--verify"]) == 1
    assert "差异" in capsys.readouterr().out


def test_extra_sqlite_columns_are_ignored(mysql_env, tmp_path, capsys, env) -> None:
    """源库多一列（模拟旧实验遗留字段）不应让整批迁移失败。"""
    sqlite_path = _seed_sqlite(tmp_path / "source", env)
    with sqlite3.connect(str(sqlite_path)) as conn:
        conn.execute("ALTER TABLE documents ADD COLUMN legacy_flag TEXT")
        conn.execute("UPDATE documents SET legacy_flag = 'x'")
        conn.commit()

    assert migration.main(["--sqlite", str(sqlite_path), "--commit"]) == 0
    assert "忽略 SQLite 独有列" in capsys.readouterr().out
    assert mysql_env.list_documents()[1] == 2


def test_missing_sqlite_file_returns_2(mysql_env, tmp_path) -> None:
    assert migration.main(["--sqlite", str(tmp_path / "nope.db"), "--commit"]) == 2
