"""MySQL 数据层（S2-02）：与 ``db.py`` 同名、同返回形状的手写实现。

三条设计取舍（写进报告可以直接用）：

1. **不做方言翻译器**（计划 D-3）：SQL 各自手写，行为差异显式暴露在代码里，
   比一个“看起来通用”的翻译层更好调试。``_Conn.execute`` 只做 ``?`` → ``%s``
   的占位符替换，不做任何语义改写。
2. **时间统一 UTC、列类型 DATETIME(6)**：应用层仍以 ISO8601 字符串交互，
   ``_to_db_param`` 在写入前把带时区的字符串换算成 UTC naive datetime，
   ``_ResultCursor`` 在读取时还原成 UTC ISO 字符串。这样 SQLite 与 MySQL
   返回形状一致，TOTP/锁定逻辑也不受服务器时区影响。
3. **连接带指数退避重试**：容器启动顺序不保证，backend 先起来时 MySQL 可能
   还在初始化。重试放在连接层，业务代码不用感知。
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Iterator

import pymysql
from pymysql.cursors import DictCursor

from .config import get_platform_settings

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 8

#: 建表语句逐条执行；pymysql 默认不开 multi-statement，拼成一个大字符串会报错。
_SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS schema_meta (
        `key`   VARCHAR(64) PRIMARY KEY,
        `value` VARCHAR(255) NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS documents (
        doc_id          VARCHAR(64) PRIMARY KEY,
        kb_id           VARCHAR(64) NOT NULL DEFAULT 'default',
        department      VARCHAR(32) NOT NULL DEFAULT 'public',
        doc_name        VARCHAR(255) NOT NULL,
        mime            VARCHAR(128) NOT NULL DEFAULT '',
        size_bytes      BIGINT NOT NULL,
        sha256          CHAR(64) NOT NULL,
        version         INT NOT NULL DEFAULT 1,
        status          VARCHAR(32) NOT NULL,
        chunk_count     INT NOT NULL DEFAULT 0,
        embedding_model VARCHAR(128) NOT NULL DEFAULT '',
        error_code      VARCHAR(64) NULL,
        error_message   VARCHAR(1024) NULL,
        created_at      DATETIME(6) NOT NULL,
        updated_at      DATETIME(6) NOT NULL,
        deleted_at      DATETIME(6) NULL,
        -- 软删唯一索引：MySQL 的唯一索引允许 NULL 重复，
        -- 所以用生成列把“已删除”映射成 NULL，等价于 SQLite 的部分索引。
        sha256_active   VARCHAR(64) GENERATED ALWAYS AS (
            IF(deleted_at IS NULL, sha256, NULL)
        ) VIRTUAL,
        KEY idx_documents_status (status, updated_at),
        KEY idx_documents_dedupe (kb_id, sha256),
        UNIQUE KEY uq_documents_kb_sha_active (kb_id, sha256_active)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS document_versions (
        doc_id      VARCHAR(64) NOT NULL,
        version     INT NOT NULL,
        sha256      CHAR(64) NOT NULL,
        size_bytes  BIGINT NOT NULL,
        chunk_count INT NOT NULL DEFAULT 0,
        status      VARCHAR(32) NOT NULL DEFAULT 'active',
        file_path   VARCHAR(512) NOT NULL,
        created_at  DATETIME(6) NOT NULL,
        PRIMARY KEY (doc_id, version)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS ingest_jobs (
        job_id        VARCHAR(64) PRIMARY KEY,
        doc_id        VARCHAR(64) NOT NULL,
        status        VARCHAR(32) NOT NULL,
        stage         VARCHAR(32) NOT NULL,
        progress      INT NOT NULL DEFAULT 0,
        attempts      INT NOT NULL DEFAULT 0,
        error_code    VARCHAR(64) NULL,
        error_message VARCHAR(1024) NULL,
        created_at    DATETIME(6) NOT NULL,
        updated_at    DATETIME(6) NOT NULL,
        KEY idx_jobs_doc (doc_id, created_at),
        KEY idx_jobs_status (status, updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sessions (
        session_id VARCHAR(64) PRIMARY KEY,
        user_id    VARCHAR(64) NOT NULL,
        title      VARCHAR(255) NOT NULL DEFAULT '',
        status     VARCHAR(32) NOT NULL DEFAULT 'active',
        created_at DATETIME(6) NOT NULL,
        updated_at DATETIME(6) NOT NULL,
        deleted_at DATETIME(6) NULL,
        KEY idx_sessions_user (user_id, updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS messages (
        message_id VARCHAR(64) PRIMARY KEY,
        session_id VARCHAR(64) NOT NULL,
        role       VARCHAR(16) NOT NULL,
        content    MEDIUMTEXT NOT NULL,
        refs_json  LONGTEXT NULL,
        created_at DATETIME(6) NOT NULL,
        -- MySQL 没有 rowid，用自增列保留“插入顺序”，
        -- 否则同一秒内的多条消息会被 message_id 字典序打乱。
        seq        BIGINT NOT NULL AUTO_INCREMENT,
        UNIQUE KEY uq_messages_seq (seq),
        KEY idx_messages_session (session_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS preferences (
        user_id    VARCHAR(64) NOT NULL,
        `key`      VARCHAR(64) NOT NULL,
        `value`    VARCHAR(512) NOT NULL,
        source     VARCHAR(32) NOT NULL DEFAULT 'explicit',
        confidence DOUBLE NOT NULL DEFAULT 1.0,
        updated_at DATETIME(6) NOT NULL,
        PRIMARY KEY (user_id, `key`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS session_memories (
        session_id                 VARCHAR(64) PRIMARY KEY,
        summary                    MEDIUMTEXT NULL,
        summary_tokens             INT NOT NULL DEFAULT 0,
        summary_covered_message_id VARCHAR(64) NULL,
        compressed                 TINYINT(1) NOT NULL DEFAULT 0,
        kept_turns                 INT NOT NULL DEFAULT 0,
        updated_at                 DATETIME(6) NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS memory_settings (
        user_id           VARCHAR(64) PRIMARY KEY,
        inference_enabled TINYINT(1) NOT NULL DEFAULT 1,
        updated_at        DATETIME(6) NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
    """,
    # ---- v3 新增 4 张表 ----
    """
    CREATE TABLE IF NOT EXISTS users (
        user_id            VARCHAR(64) PRIMARY KEY,
        username           VARCHAR(64) NOT NULL,
        display_name       VARCHAR(128) NOT NULL DEFAULT '',
        role               VARCHAR(32) NOT NULL DEFAULT 'employee',
        department         VARCHAR(32) NOT NULL DEFAULT 'public',
        groups_json        LONGTEXT NULL,
        totp_secret_enc    VARCHAR(512) NULL,
        totp_enabled       TINYINT(1) NOT NULL DEFAULT 0,
        totp_last_step     BIGINT NOT NULL DEFAULT 0,
        failed_attempts    INT NOT NULL DEFAULT 0,
        locked_until       DATETIME(6) NULL,
        recovery_codes_json LONGTEXT NULL,
        created_at         DATETIME(6) NOT NULL,
        updated_at         DATETIME(6) NOT NULL,
        UNIQUE KEY uq_users_username (username)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS auth_events (
        event_id   VARCHAR(64) PRIMARY KEY,
        user_id    VARCHAR(64) NULL,
        username   VARCHAR(64) NOT NULL DEFAULT '',
        event_type VARCHAR(32) NOT NULL,
        success    TINYINT(1) NOT NULL DEFAULT 0,
        ip         VARCHAR(64) NOT NULL DEFAULT '',
        user_agent VARCHAR(256) NOT NULL DEFAULT '',
        detail     VARCHAR(512) NOT NULL DEFAULT '',
        created_at DATETIME(6) NOT NULL,
        KEY idx_auth_events_user (username, created_at),
        KEY idx_auth_events_type (event_type, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS skill_loads (
        load_id       VARCHAR(64) PRIMARY KEY,
        session_id    VARCHAR(64) NOT NULL DEFAULT '',
        user_id       VARCHAR(64) NOT NULL DEFAULT '',
        skill_name    VARCHAR(128) NOT NULL,
        skill_version VARCHAR(32) NOT NULL DEFAULT '',
        status        VARCHAR(32) NOT NULL DEFAULT 'loaded',
        score         DOUBLE NOT NULL DEFAULT 0,
        tokens        INT NOT NULL DEFAULT 0,
        truncated     TINYINT(1) NOT NULL DEFAULT 0,
        source        VARCHAR(512) NOT NULL DEFAULT '',
        latency_ms    INT NOT NULL DEFAULT 0,
        detail_json   LONGTEXT NULL,
        created_at    DATETIME(6) NOT NULL,
        KEY idx_skill_loads_session (session_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS npc_interactions (
        id           BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
        npc_id       VARCHAR(64) NOT NULL,
        session_id   VARCHAR(64) NOT NULL DEFAULT '',
        user_id      VARCHAR(64) NOT NULL DEFAULT '',
        question     TEXT NULL,
        answer       MEDIUMTEXT NULL,
        refs_json    LONGTEXT NULL,
        resolved     TINYINT(1) NOT NULL DEFAULT 0,
        skill_used   VARCHAR(128) NULL,
        ticket_no    VARCHAR(64) NULL,
        satisfaction TINYINT NULL,
        created_at   DATETIME(6) NOT NULL,
        KEY idx_npc_interactions (npc_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS npc_gaps (
        id            BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
        npc_id        VARCHAR(64) NOT NULL,
        session_id    VARCHAR(64) NOT NULL DEFAULT '',
        question      TEXT NULL,
        reason        VARCHAR(64) NOT NULL DEFAULT '',
        hit_count     INT NOT NULL DEFAULT 0,
        top_hits_json LONGTEXT NULL,
        created_at    DATETIME(6) NOT NULL,
        KEY idx_npc_gaps_npc (npc_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
    """,
)


class DbUnavailable(RuntimeError):
    """数据库连不上：调用方应转成 503，而不是 500。"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_ISO_DT = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)


def _to_db_value(value: Any) -> Any:
    """把应用层 ISO 时间串转成 MySQL DATETIME 可接受的 UTC naive datetime。"""
    if isinstance(value, str) and _ISO_DT.match(value):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed
    if isinstance(value, list):
        return [_to_db_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_to_db_value(item) for item in value)
    return value


def _from_db_value(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value.isoformat(timespec="seconds") + "+00:00"
    return value


def _row_to_public(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {key: _from_db_value(value) for key, value in row.items()}


class _ResultCursor:
    """pymysql 结果游标的薄代理：读取时把 DATETIME 还原为 ISO 字符串。"""

    def __init__(self, raw: Any) -> None:
        self._raw = raw

    def fetchone(self) -> dict[str, Any] | None:
        return _row_to_public(self._raw.fetchone())

    def fetchall(self) -> list[dict[str, Any]]:
        rows = self._raw.fetchall()
        return [_row_to_public(row) for row in rows]  # type: ignore[misc]

    @property
    def rowcount(self) -> int:
        return int(self._raw.rowcount)

    def __iter__(self):
        return iter(self.fetchall())


def _translate(sql: str) -> str:
    """把 qmark 占位符换成 pymysql 的 ``%s``。

    只替换占位符，不动 SQL 语义；字符串字面量里出现 ``?`` 的概率为零
    （所有可变值都走参数绑定）。
    """
    return sql.replace("?", "%s") if "?" in sql else sql


class _Conn:
    """给 pymysql 连接套一层 ``conn.execute()``，对齐 sqlite3 的用法。

    ``db.py`` 里有 40 多处 ``conn.execute(...).fetchone()``，如果逐处改成
    ``conn.cursor().execute(...)``，改动面比收益大得多。这一层只做转发。
    """

    def __init__(self, raw: pymysql.connections.Connection) -> None:
        self.raw = raw

    def execute(self, sql: str, params: Any = None):
        cursor = self.raw.cursor()
        converted = _to_db_value(params) if params else ()
        cursor.execute(_translate(sql), converted)
        return _ResultCursor(cursor)

    def executemany(self, sql: str, seq: Any):
        cursor = self.raw.cursor()
        rows = [_to_db_value(row) for row in seq]
        cursor.executemany(_translate(sql), rows)
        return _ResultCursor(cursor)

    def executescript(self, script: str) -> None:
        for statement in script.split(";"):
            if statement.strip():
                self.execute(statement)

    def commit(self) -> None:
        self.raw.commit()

    def rollback(self) -> None:
        self.raw.rollback()

    def close(self) -> None:
        self.raw.close()


def _connect_raw() -> pymysql.connections.Connection:
    cfg = get_platform_settings()
    return pymysql.connect(
        host=cfg.mysql_host,
        port=cfg.mysql_port,
        user=cfg.mysql_user,
        password=cfg.mysql_password,
        database=cfg.mysql_database,
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=False,
        connect_timeout=cfg.mysql_connect_timeout,
        read_timeout=30,
        write_timeout=30,
    )


@contextmanager
def connect() -> Iterator[_Conn]:
    """连接（带指数退避重试）+ 事务语义，与 ``db.connect()`` 对齐。"""
    cfg = get_platform_settings()
    attempts = max(1, cfg.mysql_max_retries)
    last_error: Exception | None = None

    for attempt in range(1, attempts + 1):
        try:
            raw = _connect_raw()
            break
        except pymysql.err.OperationalError as exc:  # 2003/2002/1049 等
            last_error = exc
            if attempt == attempts:
                raise DbUnavailable(
                    f"MySQL 连接失败（{cfg.mysql_dsn}，已重试 {attempts} 次）：{exc}"
                ) from exc
            delay = min(0.2 * (2 ** (attempt - 1)), 2.0)
            logger.warning(
                "MySQL 连接失败（第 %d/%d 次），%.1fs 后重试：%s",
                attempt,
                attempts,
                delay,
                exc,
            )
            time.sleep(delay)
    else:  # pragma: no cover - 循环内已 raise
        raise DbUnavailable(str(last_error))

    conn = _Conn(raw)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _read_schema_version(conn: _Conn) -> int:
    row = conn.execute(
        "SELECT `value` FROM schema_meta WHERE `key` = 'version'"
    ).fetchone()
    if row is None:
        return 0
    try:
        return int(row["value"])
    except (TypeError, ValueError):
        return 0


def _write_schema_version(conn: _Conn, version: int) -> None:
    conn.execute(
        "INSERT INTO schema_meta (`key`, `value`) VALUES ('version', ?) "
        "ON DUPLICATE KEY UPDATE `value` = VALUES(`value`)",
        (str(version),),
    )


def init_db() -> None:
    """建表 + 版本校验。幂等：可以重复执行（每次 /health 都会调一次）。"""
    with connect() as conn:
        for statement in _SCHEMA_STATEMENTS:
            conn.execute(statement)
        current = _read_schema_version(conn)
        if current > SCHEMA_VERSION:
            raise RuntimeError(
                f"数据库 schema v{current} 高于代码支持的 v{SCHEMA_VERSION}，请升级后端。"
            )
        # 老库的 CREATE TABLE IF NOT EXISTS 不会补列，这里显式做一次幂等升级。
        columns = conn.execute(
            "SHOW COLUMNS FROM documents LIKE 'department'"
        ).fetchall()
        if not columns:
            conn.execute(
                "ALTER TABLE documents ADD COLUMN department VARCHAR(32) "
                "NOT NULL DEFAULT 'public' AFTER kb_id"
            )
        _migrate_8(conn)
        _write_schema_version(conn, SCHEMA_VERSION)


def _migrate_8(conn: _Conn) -> None:
    """v8：补齐 SKILL 明细列，升级旧版仅存交互主表的 NPC 结构。"""
    existing = {
        str(row["Field"])
        for row in conn.execute("SHOW COLUMNS FROM skill_loads").fetchall()
    }
    for name, ddl in (
        ("user_id", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ("score", "DOUBLE NOT NULL DEFAULT 0"),
        ("tokens", "INT NOT NULL DEFAULT 0"),
        ("truncated", "TINYINT(1) NOT NULL DEFAULT 0"),
        ("source", "VARCHAR(512) NOT NULL DEFAULT ''"),
    ):
        if name not in existing:
            conn.execute(f"ALTER TABLE skill_loads ADD COLUMN {name} {ddl}")

    npc_columns = {
        str(row["Field"])
        for row in conn.execute("SHOW COLUMNS FROM npc_interactions").fetchall()
    }
    if npc_columns and "id" not in npc_columns:
        conn.execute("RENAME TABLE npc_interactions TO _npc_interactions_legacy")
        conn.execute(
            """
            CREATE TABLE npc_interactions (
                id           BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
                npc_id       VARCHAR(64) NOT NULL,
                session_id   VARCHAR(64) NOT NULL DEFAULT '',
                user_id      VARCHAR(64) NOT NULL DEFAULT '',
                question     TEXT NULL,
                answer       MEDIUMTEXT NULL,
                refs_json    LONGTEXT NULL,
                resolved     TINYINT(1) NOT NULL DEFAULT 0,
                skill_used   VARCHAR(128) NULL,
                ticket_no    VARCHAR(64) NULL,
                satisfaction TINYINT NULL,
                created_at   DATETIME(6) NOT NULL,
                KEY idx_npc_interactions (npc_id, created_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
            """
        )
        conn.execute(
            "INSERT INTO npc_interactions "
            "(npc_id, session_id, question, answer, refs_json, created_at) "
            "SELECT npc_id, session_id, question, answer, refs_json, created_at "
            "FROM _npc_interactions_legacy"
        )
        conn.execute("DROP TABLE _npc_interactions_legacy")


def ping() -> bool:
    with connect() as conn:
        conn.execute("SELECT 1").fetchone()
    return True


def _row_to_dict(row: dict[str, Any] | None) -> dict[str, Any] | None:
    return _row_to_public(row)


def find_by_sha(kb_id: str, sha256: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM documents WHERE kb_id = ? AND sha256 = ? AND deleted_at IS NULL "
            "ORDER BY created_at DESC LIMIT 1",
            (kb_id, sha256),
        ).fetchone()
    return _row_to_dict(row)


def get_document(doc_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM documents WHERE doc_id = ?", (doc_id,)
        ).fetchone()
    return _row_to_dict(row)


def get_job(job_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM ingest_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
    return _row_to_dict(row)


def get_latest_job(doc_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM ingest_jobs WHERE doc_id = ? "
            "ORDER BY created_at DESC, job_id DESC LIMIT 1",
            (doc_id,),
        ).fetchone()
    return _row_to_dict(row)


def create_document_with_job(
    document: dict[str, Any], job: dict[str, Any], file_path: str
) -> None:
    document = {**document, "department": document.get("department") or "public"}
    with connect() as conn:
        conn.execute(
            "INSERT INTO documents (doc_id, kb_id, department, doc_name, mime, size_bytes, "
            "sha256, version, status, chunk_count, embedding_model, error_code, error_message, "
            "created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                document["doc_id"],
                document["kb_id"],
                document["department"],
                document["doc_name"],
                document["mime"],
                document["size_bytes"],
                document["sha256"],
                document["version"],
                document["status"],
                document["chunk_count"],
                document["embedding_model"],
                document["error_code"],
                document["error_message"],
                document["created_at"],
                document["updated_at"],
            ),
        )
        conn.execute(
            "INSERT INTO document_versions (doc_id, version, sha256, size_bytes, chunk_count, "
            "status, file_path, created_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                document["doc_id"],
                document["version"],
                document["sha256"],
                document["size_bytes"],
                document["chunk_count"],
                file_path,
                document["created_at"],
            ),
        )
        conn.execute(
            "INSERT INTO ingest_jobs (job_id, doc_id, status, stage, progress, attempts, "
            "error_code, error_message, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                job["job_id"],
                job["doc_id"],
                job["status"],
                job["stage"],
                job["progress"],
                job["attempts"],
                job["error_code"],
                job["error_message"],
                job["created_at"],
                job["updated_at"],
            ),
        )


def list_documents(
    *,
    kb_id: str | None = None,
    status: str | None = None,
    q: str | None = None,
    department: str | None = None,
    departments: list[str] | tuple[str, ...] | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    where: list[str] = []
    params: list[Any] = []

    if status == "deleted":
        where.append("deleted_at IS NOT NULL")
    else:
        where.append("deleted_at IS NULL")
        if status:
            where.append("status = ?")
            params.append(status)
    if kb_id:
        where.append("kb_id = ?")
        params.append(kb_id)
    if department:
        where.append("department = ?")
        params.append(department)
    if departments is not None:
        visible = list(dict.fromkeys(departments))
        if visible:
            placeholders = ", ".join("?" for _ in visible)
            where.append(f"department IN ({placeholders})")
            params.extend(visible)
        else:
            where.append("1 = 0")
    if q:
        where.append("(doc_name LIKE ? OR doc_id LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%"])

    clause = " AND ".join(where)
    with connect() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) AS c FROM documents WHERE {clause}", params
        ).fetchone()["c"]
        rows = conn.execute(
            f"SELECT * FROM documents WHERE {clause} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
    return [dict(row) for row in rows], int(total)


def soft_delete_document(doc_id: str) -> dict[str, Any] | None:
    stamp = now_iso()
    with connect() as conn:
        cur = conn.execute(
            "UPDATE documents SET status = 'deleted', deleted_at = ?, updated_at = ? "
            "WHERE doc_id = ? AND deleted_at IS NULL",
            (stamp, stamp, doc_id),
        )
        if cur.rowcount == 0:
            return None
        row = conn.execute(
            "SELECT * FROM documents WHERE doc_id = ?", (doc_id,)
        ).fetchone()
    return _row_to_dict(row)


_DOCUMENT_FIELDS = {
    "kb_id",
    "department",
    "doc_name",
    "mime",
    "size_bytes",
    "sha256",
    "version",
    "status",
    "chunk_count",
    "embedding_model",
    "error_code",
    "error_message",
    "updated_at",
    "deleted_at",
}
_JOB_FIELDS = {
    "status",
    "stage",
    "progress",
    "attempts",
    "error_code",
    "error_message",
    "updated_at",
}


def update_document(doc_id: str, **fields: Any) -> dict[str, Any] | None:
    if not fields:
        return get_document(doc_id)
    unknown = set(fields) - _DOCUMENT_FIELDS
    if unknown:
        raise ValueError(f"unsupported document fields: {sorted(unknown)}")
    fields["updated_at"] = now_iso()
    assignments = ", ".join(f"`{key}` = ?" for key in fields)
    values = [*fields.values(), doc_id]
    with connect() as conn:
        conn.execute(
            f"UPDATE documents SET {assignments} WHERE doc_id = ?", values
        )
        row = conn.execute(
            "SELECT * FROM documents WHERE doc_id = ?", (doc_id,)
        ).fetchone()
    return _row_to_dict(row)


def create_job(
    doc_id: str,
    *,
    stage: str,
    status: str = "queued",
    progress: int = 0,
    attempts: int = 0,
) -> dict[str, Any]:
    stamp = now_iso()
    job = {
        "job_id": f"job_{uuid.uuid4().hex[:10].upper()}",
        "doc_id": doc_id,
        "status": status,
        "stage": stage,
        "progress": progress,
        "attempts": attempts,
        "error_code": None,
        "error_message": None,
        "created_at": stamp,
        "updated_at": stamp,
    }
    with connect() as conn:
        conn.execute(
            "INSERT INTO ingest_jobs (job_id, doc_id, status, stage, progress, attempts, "
            "error_code, error_message, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                job["job_id"],
                job["doc_id"],
                job["status"],
                job["stage"],
                job["progress"],
                job["attempts"],
                job["error_code"],
                job["error_message"],
                job["created_at"],
                job["updated_at"],
            ),
        )
    return job


def update_job(job_id: str, **fields: Any) -> dict[str, Any] | None:
    if not fields:
        return get_job(job_id)
    unknown = set(fields) - _JOB_FIELDS
    if unknown:
        raise ValueError(f"unsupported job fields: {sorted(unknown)}")
    fields["updated_at"] = now_iso()
    assignments = ", ".join(f"`{key}` = ?" for key in fields)
    values = [*fields.values(), job_id]
    with connect() as conn:
        conn.execute(f"UPDATE ingest_jobs SET {assignments} WHERE job_id = ?", values)
        row = conn.execute(
            "SELECT * FROM ingest_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
    return _row_to_dict(row)


def queued_job_ids(limit: int = 100) -> list[str]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT job_id FROM ingest_jobs WHERE status = 'queued' "
            "ORDER BY created_at ASC, job_id ASC LIMIT ?",
            (limit,),
        ).fetchall()
    return [str(row["job_id"]) for row in rows]


def recover_interrupted_jobs() -> int:
    stamp = now_iso()
    with connect() as conn:
        rows = conn.execute(
            "SELECT job_id FROM ingest_jobs WHERE status = 'processing'"
        ).fetchall()
        job_ids = [str(row["job_id"]) for row in rows]
        if job_ids:
            placeholders = ",".join("?" for _ in job_ids)
            conn.execute(
                f"UPDATE ingest_jobs SET status = 'queued', stage = 'queued', progress = 0, "
                f"error_code = 'WORKER_RESTART', error_message = '服务重启，任务已重新入队', "
                f"updated_at = ? WHERE job_id IN ({placeholders})",
                (stamp, *job_ids),
            )
            conn.execute(
                f"UPDATE documents SET status = 'queued', error_code = 'WORKER_RESTART', "
                f"error_message = '服务重启，任务已重新入队', updated_at = ? "
                f"WHERE doc_id IN (SELECT doc_id FROM ingest_jobs WHERE job_id IN ({placeholders})) "
                f"AND deleted_at IS NULL",
                (stamp, *job_ids),
            )
    return len(job_ids)


def create_session(
    user_id: str, title: str = "", session_id: str | None = None
) -> dict[str, Any]:
    stamp = now_iso()
    session = {
        "session_id": session_id or f"s_{uuid.uuid4().hex[:10].upper()}",
        "user_id": user_id,
        "title": title,
        "status": "active",
        "created_at": stamp,
        "updated_at": stamp,
    }
    with connect() as conn:
        conn.execute(
            "INSERT INTO sessions (session_id, user_id, title, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                session["session_id"],
                session["user_id"],
                session["title"],
                session["status"],
                session["created_at"],
                session["updated_at"],
            ),
        )
    return session


def list_sessions(
    user_id: str, *, limit: int = 20, offset: int = 0
) -> tuple[list[dict[str, Any]], int]:
    with connect() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS c FROM sessions WHERE user_id = ? AND deleted_at IS NULL",
            (user_id,),
        ).fetchone()["c"]
        rows = conn.execute(
            "SELECT s.*, (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.session_id) "
            "AS message_count FROM sessions s WHERE s.user_id = ? AND s.deleted_at IS NULL "
            "ORDER BY s.updated_at DESC LIMIT ? OFFSET ?",
            (user_id, limit, offset),
        ).fetchall()
    return [dict(row) for row in rows], int(total)


def get_session(session_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
    return _row_to_dict(row)


def rename_session(session_id: str, title: str) -> dict[str, Any] | None:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE sessions SET title = ?, updated_at = ? WHERE session_id = ? AND deleted_at IS NULL",
            (title, now_iso(), session_id),
        )
        if cur.rowcount == 0:
            return None
        row = conn.execute(
            "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
    return _row_to_dict(row)


def soft_delete_session(session_id: str) -> bool:
    stamp = now_iso()
    with connect() as conn:
        cur = conn.execute(
            "UPDATE sessions SET status = 'deleted', deleted_at = ?, updated_at = ? "
            "WHERE session_id = ? AND deleted_at IS NULL",
            (stamp, stamp, session_id),
        )
    return cur.rowcount > 0


def create_message(
    message_id: str,
    session_id: str,
    role: str,
    content: str,
    refs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if role not in {"user", "assistant", "system"}:
        raise ValueError(f"unsupported message role: {role}")
    stamp = now_iso()
    refs_json = json.dumps(refs, ensure_ascii=False) if refs else None
    with connect() as conn:
        conn.execute(
            "INSERT INTO messages (message_id, session_id, role, content, refs_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (message_id, session_id, role, content, refs_json, stamp),
        )
        conn.execute(
            "UPDATE sessions SET updated_at = ? WHERE session_id = ?",
            (stamp, session_id),
        )
    return {
        "message_id": message_id,
        "session_id": session_id,
        "role": role,
        "content": content,
        "refs": refs or [],
        "created_at": stamp,
    }


def _message_row(row: dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    item.pop("seq", None)
    raw = item.pop("refs_json", None)
    if raw:
        try:
            item["refs"] = json.loads(raw)
        except json.JSONDecodeError:
            item["refs"] = []
    else:
        item["refs"] = []
    return item


def list_messages(
    session_id: str, *, limit: int = 50, offset: int = 0
) -> tuple[list[dict[str, Any]], int]:
    with connect() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS c FROM messages WHERE session_id = ?", (session_id,)
        ).fetchone()["c"]
        rows = conn.execute(
            "SELECT * FROM messages WHERE session_id = ? ORDER BY seq ASC LIMIT ? OFFSET ?",
            (session_id, limit, offset),
        ).fetchall()
    return [_message_row(row) for row in rows], int(total)


def list_preferences(user_id: str) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT `key`, `value`, source, confidence, updated_at "
            "FROM preferences WHERE user_id = ? ORDER BY `key`",
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_preference(user_id: str, key: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT `key`, `value`, source, confidence, updated_at "
            "FROM preferences WHERE user_id = ? AND `key` = ?",
            (user_id, key),
        ).fetchone()
    return _row_to_dict(row)


def upsert_preference(
    user_id: str,
    key: str,
    value: str,
    *,
    source: str = "explicit",
    confidence: float = 1.0,
) -> dict[str, Any]:
    stamp = now_iso()
    with connect() as conn:
        conn.execute(
            "INSERT INTO preferences (user_id, `key`, `value`, source, confidence, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON DUPLICATE KEY UPDATE `value` = VALUES(`value`), source = VALUES(source), "
            "confidence = VALUES(confidence), updated_at = VALUES(updated_at)",
            (user_id, key, value, source, float(confidence), stamp),
        )
    return {
        "key": key,
        "value": value,
        "source": source,
        "confidence": float(confidence),
        "updated_at": stamp,
    }


def get_session_memory(session_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM session_memories WHERE session_id = ?", (session_id,)
        ).fetchone()
    if row is None:
        return None
    item = dict(row)
    item["compressed"] = bool(item.get("compressed"))
    return item


def upsert_session_memory(
    session_id: str,
    *,
    summary: str | None,
    summary_tokens: int,
    summary_covered_message_id: str | None,
    compressed: bool,
    kept_turns: int,
) -> dict[str, Any]:
    stamp = now_iso()
    with connect() as conn:
        conn.execute(
            "INSERT INTO session_memories "
            "(session_id, summary, summary_tokens, summary_covered_message_id, "
            "compressed, kept_turns, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON DUPLICATE KEY UPDATE summary = VALUES(summary), "
            "summary_tokens = VALUES(summary_tokens), "
            "summary_covered_message_id = VALUES(summary_covered_message_id), "
            "compressed = VALUES(compressed), kept_turns = VALUES(kept_turns), "
            "updated_at = VALUES(updated_at)",
            (
                session_id,
                summary,
                int(summary_tokens),
                summary_covered_message_id,
                1 if compressed else 0,
                int(kept_turns),
                stamp,
            ),
        )
    return {
        "session_id": session_id,
        "summary": summary,
        "summary_tokens": int(summary_tokens),
        "summary_covered_message_id": summary_covered_message_id,
        "compressed": bool(compressed),
        "kept_turns": int(kept_turns),
        "updated_at": stamp,
    }


def get_memory_settings(user_id: str) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute(
            "SELECT inference_enabled, updated_at FROM memory_settings WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    if row is None:
        return {"inference_enabled": True, "updated_at": None}
    return {
        "inference_enabled": bool(row["inference_enabled"]),
        "updated_at": row["updated_at"],
    }


def set_memory_settings(user_id: str, *, inference_enabled: bool) -> dict[str, Any]:
    stamp = now_iso()
    with connect() as conn:
        conn.execute(
            "INSERT INTO memory_settings (user_id, inference_enabled, updated_at) "
            "VALUES (?, ?, ?) ON DUPLICATE KEY UPDATE "
            "inference_enabled = VALUES(inference_enabled), updated_at = VALUES(updated_at)",
            (user_id, 1 if inference_enabled else 0, stamp),
        )
    return {"inference_enabled": bool(inference_enabled), "updated_at": stamp}


def delete_preference(user_id: str, key: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM preferences WHERE user_id = ? AND `key` = ?", (user_id, key)
        )
    return cur.rowcount > 0


def count_locked_users() -> int:
    """当前处于锁定状态的用户数（/health v3。auth.locked_users）。"""
    stamp = now_iso()
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM users "
            "WHERE locked_until IS NOT NULL AND locked_until > ?",
            (stamp,),
        ).fetchone()
    return int(row["c"]) if row else 0


def document_counts() -> dict[str, int]:
    counts = {"total": 0, "ready": 0, "processing": 0, "failed": 0}
    with connect() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS c FROM documents "
            "WHERE deleted_at IS NULL GROUP BY status"
        ).fetchall()
    for row in rows:
        status, count = row["status"], int(row["c"])
        counts["total"] += count
        if status == "ready":
            counts["ready"] = count
        elif status == "failed":
            counts["failed"] = count
        else:
            counts["processing"] += count
    return counts


# ------------------------------------------------------------------
# 认证相关（S2-06/07）：只在这一层写 SQL，auth/ 里不出现方言。
# ------------------------------------------------------------------


def get_user_by_username(username: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()
    return _row_to_dict(row)


def get_user(user_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
    return _row_to_dict(row)


def upsert_user(
    *,
    user_id: str,
    username: str,
    display_name: str,
    role: str,
    department: str,
    groups: list[str],
) -> dict[str, Any]:
    stamp = now_iso()
    groups_json = json.dumps(groups, ensure_ascii=False)
    with connect() as conn:
        conn.execute(
            "INSERT INTO users (user_id, username, display_name, role, department, groups_json, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON DUPLICATE KEY UPDATE display_name = VALUES(display_name), "
            "role = VALUES(role), department = VALUES(department), "
            "groups_json = VALUES(groups_json), updated_at = VALUES(updated_at)",
            (user_id, username, display_name, role, department, groups_json, stamp, stamp),
        )
        row = conn.execute(
            "SELECT * FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
    return dict(row)


def set_totp_secret(user_id: str, secret_enc: str, *, enabled: bool) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE users SET totp_secret_enc = ?, totp_enabled = ?, updated_at = ? "
            "WHERE user_id = ?",
            (secret_enc, 1 if enabled else 0, now_iso(), user_id),
        )


def set_totp_state(
    user_id: str, *, last_step: int | None = None, enabled: bool | None = None
) -> None:
    sets: list[str] = ["updated_at = ?"]
    values: list[Any] = [now_iso()]
    if last_step is not None:
        sets.append("totp_last_step = ?")
        values.append(int(last_step))
    if enabled is not None:
        sets.append("totp_enabled = ?")
        values.append(1 if enabled else 0)
    values.append(user_id)
    with connect() as conn:
        conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE user_id = ?", values)


def bump_failed_attempts(user_id: str, *, max_fails: int, lock_minutes: int) -> int:
    """失败计数 +1；达到阈值时写锁定时间（UTC）。返回当前计数。"""
    from datetime import timedelta

    with connect() as conn:
        row = conn.execute(
            "SELECT failed_attempts FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        current = int(row["failed_attempts"]) if row else 0
        current += 1
        locked_until = None
        if current >= max_fails:
            locked_until = (
                datetime.now(timezone.utc) + timedelta(minutes=lock_minutes)
            ).isoformat(timespec="seconds")
        conn.execute(
            "UPDATE users SET failed_attempts = ?, locked_until = ?, updated_at = ? "
            "WHERE user_id = ?",
            (current, locked_until, now_iso(), user_id),
        )
    return current


def reset_failed_attempts(user_id: str) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE users SET failed_attempts = 0, locked_until = NULL, updated_at = ? "
            "WHERE user_id = ?",
            (now_iso(), user_id),
        )


def record_auth_event(
    *,
    event_type: str,
    username: str,
    success: bool,
    user_id: str | None = None,
    ip: str = "",
    user_agent: str = "",
    detail: str = "",
) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO auth_events (event_id, user_id, username, event_type, success, "
            "ip, user_agent, detail, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                f"evt_{uuid.uuid4().hex[:12]}",
                user_id,
                username[:64],
                event_type[:32],
                1 if success else 0,
                ip[:64],
                user_agent[:256],
                detail[:512],
                now_iso(),
            ),
        )


def list_auth_events(username: str, limit: int = 20) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT event_type, success, detail, created_at FROM auth_events "
            "WHERE username = ? ORDER BY created_at DESC LIMIT ?",
            (username, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def record_skill_load(
    *,
    session_id: str,
    skill_name: str,
    score: float = 0.0,
    tokens: int = 0,
    truncated: bool = False,
    source: str = "",
    user_id: str = "",
    latency_ms: int = 0,
) -> dict[str, Any]:
    load_id = "skl-" + uuid.uuid4().hex[:12]
    stamp = now_iso()
    detail = json.dumps(
        {
            "score": round(float(score), 4),
            "tokens": int(tokens),
            "truncated": bool(truncated),
            "source": source,
            "user_id": user_id,
        },
        ensure_ascii=False,
    )
    status = "truncated" if truncated else "loaded"
    with connect() as conn:
        conn.execute(
            "INSERT INTO skill_loads "
            "(load_id, session_id, user_id, skill_name, skill_version, status, score, "
            "tokens, truncated, source, latency_ms, detail_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                load_id,
                session_id,
                user_id,
                skill_name,
                "1.0",
                status,
                round(float(score), 4),
                int(tokens),
                1 if truncated else 0,
                source,
                int(latency_ms),
                detail,
                stamp,
            ),
        )
    return {
        "load_id": load_id,
        "session_id": session_id,
        "user_id": user_id,
        "skill_name": skill_name,
        "status": status,
        "score": round(float(score), 4),
        "tokens": int(tokens),
        "truncated": bool(truncated),
        "source": source,
        "created_at": stamp,
    }


def record_npc_interaction(
    *,
    npc_id: str,
    session_id: str,
    user_id: str,
    question: str,
    answer: str,
    refs: list[dict[str, Any]] | None = None,
    resolved: bool = False,
    skill_used: str | None = None,
    ticket_no: str | None = None,
    satisfaction: int | None = None,
) -> int:
    stamp = now_iso()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO npc_interactions "
            "(npc_id, session_id, user_id, question, answer, refs_json, resolved, "
            "skill_used, ticket_no, satisfaction, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                npc_id,
                session_id,
                user_id,
                question,
                answer,
                json.dumps(refs or [], ensure_ascii=False),
                1 if resolved else 0,
                skill_used,
                ticket_no,
                satisfaction,
                stamp,
            ),
        )
        return int(cur.lastrowid or 0)


def record_npc_gap(
    *,
    npc_id: str,
    session_id: str,
    question: str,
    reason: str,
    hit_count: int = 0,
    top_hits: list[dict[str, Any]] | None = None,
) -> int:
    stamp = now_iso()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO npc_gaps "
            "(npc_id, session_id, question, reason, hit_count, top_hits_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                npc_id,
                session_id,
                question,
                reason,
                int(hit_count),
                json.dumps(top_hits or [], ensure_ascii=False),
                stamp,
            ),
        )
        return int(cur.lastrowid or 0)


def list_skill_loads(limit: int = 20) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM skill_loads ORDER BY created_at DESC, load_id DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    return [_row_to_public(row) for row in rows if row is not None]


def list_npc_interactions(limit: int = 20) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM npc_interactions ORDER BY id DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    return [_row_to_public(row) for row in rows if row is not None]


def list_npc_gaps(limit: int = 20) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM npc_gaps ORDER BY id DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    return [_row_to_public(row) for row in rows if row is not None]
