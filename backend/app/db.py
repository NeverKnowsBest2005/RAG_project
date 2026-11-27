from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Callable, Iterator

from .config import get_upload_settings

SCHEMA_VERSION = 5

_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    doc_id          TEXT PRIMARY KEY,
    kb_id           TEXT NOT NULL DEFAULT 'default',
    doc_name        TEXT NOT NULL,
    mime            TEXT NOT NULL DEFAULT '',
    size_bytes      INTEGER NOT NULL,
    sha256          TEXT NOT NULL,
    version         INTEGER NOT NULL DEFAULT 1,
    status          TEXT NOT NULL,
    chunk_count     INTEGER NOT NULL DEFAULT 0,
    embedding_model TEXT NOT NULL DEFAULT '',
    error_code      TEXT,
    error_message   TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    deleted_at      TEXT
);

CREATE INDEX IF NOT EXISTS idx_documents_dedupe ON documents (kb_id, sha256);
CREATE INDEX IF NOT EXISTS idx_documents_status ON documents (status, updated_at);

CREATE TABLE IF NOT EXISTS document_versions (
    doc_id      TEXT NOT NULL,
    version     INTEGER NOT NULL,
    sha256      TEXT NOT NULL,
    size_bytes  INTEGER NOT NULL,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'active',
    file_path   TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (doc_id, version)
);

CREATE TABLE IF NOT EXISTS ingest_jobs (
    job_id        TEXT PRIMARY KEY,
    doc_id        TEXT NOT NULL,
    status        TEXT NOT NULL,
    stage         TEXT NOT NULL,
    progress      INTEGER NOT NULL DEFAULT 0,
    attempts      INTEGER NOT NULL DEFAULT 0,
    error_code    TEXT,
    error_message TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_doc ON ingest_jobs (doc_id, created_at);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON ingest_jobs (status, updated_at);

CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    title      TEXT NOT NULL DEFAULT '',
    status     TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions (user_id, updated_at);

CREATE TABLE IF NOT EXISTS messages (
    message_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    role       TEXT NOT NULL,
    content    TEXT NOT NULL,
    refs_json  TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_session ON messages (session_id, created_at);

CREATE TABLE IF NOT EXISTS preferences (
    user_id    TEXT NOT NULL,
    key        TEXT NOT NULL,
    value      TEXT NOT NULL,
    source     TEXT NOT NULL DEFAULT 'explicit',
    confidence REAL NOT NULL DEFAULT 1.0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, key)
);

CREATE TABLE IF NOT EXISTS session_memories (
    session_id                   TEXT PRIMARY KEY,
    summary                      TEXT,
    summary_tokens               INTEGER NOT NULL DEFAULT 0,
    summary_covered_message_id   TEXT,
    compressed                   INTEGER NOT NULL DEFAULT 0,
    kept_turns                   INTEGER NOT NULL DEFAULT 0,
    updated_at                   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_settings (
    user_id            TEXT PRIMARY KEY,
    inference_enabled  INTEGER NOT NULL DEFAULT 1,
    updated_at         TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    settings = get_upload_settings()
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=10000")
        # Avoid taking an exclusive lock when the database is already in WAL
        # mode; this matters when another request holds a read transaction.
        # A concurrent connection may briefly block the mode switch; that is
        # not a fatal error because WAL is already the steady state.
        try:
            current_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            if str(current_mode).lower() != "wal":
                conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower():
                raise
        conn.execute("PRAGMA foreign_keys=ON")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _read_schema_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT value FROM schema_meta WHERE key = 'version'").fetchone()
    if row is None:
        return 0
    try:
        return int(row["value"])
    except (TypeError, ValueError):
        return 0


def _write_schema_version(conn: sqlite3.Connection, version: int) -> None:
    conn.execute(
        "INSERT INTO schema_meta (key, value) VALUES ('version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(version),),
    )


def _migrate_3(conn: sqlite3.Connection) -> None:
    """v3：为未删除文档加 (kb_id, sha256) 唯一约束，堵住并发重复入库。"""
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_kb_sha_active "
            "ON documents (kb_id, sha256) WHERE deleted_at IS NULL"
        )
    except sqlite3.IntegrityError as exc:
        raise RuntimeError(
            "数据库中存在重复的 (kb_id, sha256) 文档，无法升级到 schema v3；"
            "请先人工合并或软删重复行后重试。"
        ) from exc


def _migrate_4(conn: sqlite3.Connection) -> None:
    """v4：偏好来源/置信度与按会话保存的长期记忆摘要。"""
    columns = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(preferences)").fetchall()
    }
    if "source" not in columns:
        conn.execute(
            "ALTER TABLE preferences ADD COLUMN source TEXT NOT NULL DEFAULT 'explicit'"
        )
    if "confidence" not in columns:
        conn.execute(
            "ALTER TABLE preferences ADD COLUMN confidence REAL NOT NULL DEFAULT 1.0"
        )


def _migrate_5(conn: sqlite3.Connection) -> None:
    """v5：保存用户级记忆开关（是否允许 AI 自动推断偏好）。"""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS memory_settings ("
        "user_id TEXT PRIMARY KEY, "
        "inference_enabled INTEGER NOT NULL DEFAULT 1, "
        "updated_at TEXT NOT NULL)"
    )


_MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {
    3: _migrate_3,
    4: _migrate_4,
    5: _migrate_5,
}


def init_db() -> None:
    """建表并顺序应用迁移。

    迁移以 schema_meta.version 为准；全新库从 0 升到 SCHEMA_VERSION，
    已有库只执行缺失版本，避免“只改常量不升级表结构”。
    """
    with connect() as conn:
        conn.executescript(_SCHEMA)
        # v4 曾在 schema_meta 已写 4 但迁移函数尚未落地的中间版本上运行过；
        # 这里做一次幂等修复，保证旧库最终一定具备 source/confidence。
        _migrate_4(conn)
        current = _read_schema_version(conn)
        if current > SCHEMA_VERSION:
            raise RuntimeError(
                f"数据库 schema v{current} 高于代码支持的 v{SCHEMA_VERSION}，请升级后端。"
            )
        for version in range(current + 1, SCHEMA_VERSION + 1):
            migration = _MIGRATIONS.get(version)
            if migration is not None:
                migration(conn)
        _write_schema_version(conn, SCHEMA_VERSION)


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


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
        row = conn.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
    return _row_to_dict(row)


def get_job(job_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM ingest_jobs WHERE job_id = ?", (job_id,)).fetchone()
    return _row_to_dict(row)


def get_latest_job(doc_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM ingest_jobs WHERE doc_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (doc_id,),
        ).fetchone()
    return _row_to_dict(row)


def create_document_with_job(
    document: dict[str, Any], job: dict[str, Any], file_path: str
) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO documents (doc_id, kb_id, doc_name, mime, size_bytes, sha256, version, "
            "status, chunk_count, embedding_model, error_code, error_message, created_at, updated_at) "
            "VALUES (:doc_id, :kb_id, :doc_name, :mime, :size_bytes, :sha256, :version, :status, "
            ":chunk_count, :embedding_model, :error_code, :error_message, :created_at, :updated_at)",
            document,
        )
        conn.execute(
            "INSERT INTO document_versions (doc_id, version, sha256, size_bytes, chunk_count, "
            "status, file_path, created_at) "
            "VALUES (:doc_id, :version, :sha256, :size_bytes, :chunk_count, 'active', :file_path, "
            ":created_at)",
            {**document, "file_path": file_path},
        )
        conn.execute(
            "INSERT INTO ingest_jobs (job_id, doc_id, status, stage, progress, attempts, "
            "error_code, error_message, created_at, updated_at) "
            "VALUES (:job_id, :doc_id, :status, :stage, :progress, :attempts, "
            ":error_code, :error_message, :created_at, :updated_at)",
            job,
        )


def list_documents(
    *,
    kb_id: str | None = None,
    status: str | None = None,
    q: str | None = None,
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
    if q:
        where.append("(doc_name LIKE ? OR doc_id LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%"])

    clause = " AND ".join(where)
    with connect() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM documents WHERE {clause}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM documents WHERE {clause} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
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
        row = conn.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
    return _row_to_dict(row)


_DOCUMENT_FIELDS = {
    "kb_id",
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
    assignments = ", ".join(f"{key} = :{key}" for key in fields)
    with connect() as conn:
        conn.execute(
            f"UPDATE documents SET {assignments} WHERE doc_id = :doc_id",
            {**fields, "doc_id": doc_id},
        )
        row = conn.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
    return _row_to_dict(row)


def create_job(
    doc_id: str,
    *,
    stage: str,
    status: str = "queued",
    progress: int = 0,
    attempts: int = 0,
) -> dict[str, Any]:
    import uuid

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
            "error_code, error_message, created_at, updated_at) VALUES (:job_id, :doc_id, "
            ":status, :stage, :progress, :attempts, :error_code, :error_message, :created_at, :updated_at)",
            job,
        )
    return job


def update_job(job_id: str, **fields: Any) -> dict[str, Any] | None:
    if not fields:
        return get_job(job_id)
    unknown = set(fields) - _JOB_FIELDS
    if unknown:
        raise ValueError(f"unsupported job fields: {sorted(unknown)}")
    fields["updated_at"] = now_iso()
    assignments = ", ".join(f"{key} = :{key}" for key in fields)
    with connect() as conn:
        conn.execute(
            f"UPDATE ingest_jobs SET {assignments} WHERE job_id = :job_id",
            {**fields, "job_id": job_id},
        )
        row = conn.execute("SELECT * FROM ingest_jobs WHERE job_id = ?", (job_id,)).fetchone()
    return _row_to_dict(row)


def queued_job_ids(limit: int = 100) -> list[str]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT job_id FROM ingest_jobs WHERE status = 'queued' "
            "ORDER BY created_at ASC, rowid ASC LIMIT ?",
            (limit,),
        ).fetchall()
    return [str(row["job_id"]) for row in rows]


def recover_interrupted_jobs() -> int:
    """把进程退出时卡在 processing 的任务重新排队；返回恢复条数。"""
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
    import uuid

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
            "VALUES (:session_id, :user_id, :title, :status, :created_at, :updated_at)",
            session,
        )
    return session


def list_sessions(user_id: str, *, limit: int = 20, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    with connect() as conn:
        total = conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE user_id = ? AND deleted_at IS NULL", (user_id,)
        ).fetchone()[0]
        rows = conn.execute(
            "SELECT s.*, (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.session_id) "
            "AS message_count FROM sessions s WHERE s.user_id = ? AND s.deleted_at IS NULL "
            "ORDER BY s.updated_at DESC LIMIT ? OFFSET ?",
            (user_id, limit, offset),
        ).fetchall()
    return [dict(row) for row in rows], int(total)


def get_session(session_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
    return _row_to_dict(row)


def rename_session(session_id: str, title: str) -> dict[str, Any] | None:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE sessions SET title = ?, updated_at = ? WHERE session_id = ? AND deleted_at IS NULL",
            (title, now_iso(), session_id),
        )
        if cur.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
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
    """写入一条消息，并刷新会话 updated_at；refs 以 JSON 存储。"""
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


def _message_row(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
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
            "SELECT COUNT(*) FROM messages WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        rows = conn.execute(
            "SELECT * FROM messages WHERE session_id = ? ORDER BY rowid ASC LIMIT ? OFFSET ?",
            (session_id, limit, offset),
        ).fetchall()
    return [_message_row(row) for row in rows], int(total)


def list_preferences(user_id: str) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT key, value, source, confidence, updated_at "
            "FROM preferences WHERE user_id = ? ORDER BY key",
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_preference(user_id: str, key: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT key, value, source, confidence, updated_at "
            "FROM preferences WHERE user_id = ? AND key = ?",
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
            "INSERT INTO preferences "
            "(user_id, key, value, source, confidence, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value, "
            "source = excluded.source, confidence = excluded.confidence, "
            "updated_at = excluded.updated_at",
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
            "compressed, kept_turns, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(session_id) DO UPDATE SET summary = excluded.summary, "
            "summary_tokens = excluded.summary_tokens, "
            "summary_covered_message_id = excluded.summary_covered_message_id, "
            "compressed = excluded.compressed, kept_turns = excluded.kept_turns, "
            "updated_at = excluded.updated_at",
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
    """读取用户级记忆开关；没有记录时默认开启自动推断。"""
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
            "VALUES (?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "inference_enabled = excluded.inference_enabled, "
            "updated_at = excluded.updated_at",
            (user_id, 1 if inference_enabled else 0, stamp),
        )
    return {"inference_enabled": bool(inference_enabled), "updated_at": stamp}


def delete_preference(user_id: str, key: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM preferences WHERE user_id = ? AND key = ?", (user_id, key)
        )
    return cur.rowcount > 0


def document_counts() -> dict[str, int]:
    counts = {"total": 0, "ready": 0, "processing": 0, "failed": 0}
    with connect() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) FROM documents WHERE deleted_at IS NULL GROUP BY status"
        ).fetchall()
    for status, count in rows:
        counts["total"] += int(count)
        if status == "ready":
            counts["ready"] = int(count)
        elif status == "failed":
            counts["failed"] = int(count)
        else:
            counts["processing"] += int(count)
    return counts
