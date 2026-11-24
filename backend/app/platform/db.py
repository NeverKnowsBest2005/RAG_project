from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

from ..config import get_upload_settings

SCHEMA_VERSION = 2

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
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, key)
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
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.executescript(_SCHEMA)
        conn.execute(
            "INSERT INTO schema_meta (key, value) VALUES ('version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(SCHEMA_VERSION),),
        )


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
            "SELECT * FROM ingest_jobs WHERE doc_id = ? ORDER BY created_at DESC LIMIT 1",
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


def update_document(doc_id: str, **fields: Any) -> dict[str, Any] | None:
    if not fields:
        return get_document(doc_id)
    fields["updated_at"] = now_iso()
    assignments = ", ".join(f"{key} = :{key}" for key in fields)
    with connect() as conn:
        conn.execute(
            f"UPDATE documents SET {assignments} WHERE doc_id = :doc_id",
            {**fields, "doc_id": doc_id},
        )
        row = conn.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
    return _row_to_dict(row)


def create_job(doc_id: str, *, stage: str, status: str = "queued", progress: int = 0) -> dict[str, Any]:
    import uuid

    stamp = now_iso()
    job = {
        "job_id": f"job_{uuid.uuid4().hex[:10].upper()}",
        "doc_id": doc_id,
        "status": status,
        "stage": stage,
        "progress": progress,
        "attempts": 0,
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


def create_session(user_id: str, title: str = "") -> dict[str, Any]:
    import uuid

    stamp = now_iso()
    session = {
        "session_id": f"s_{uuid.uuid4().hex[:10].upper()}",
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
    return [dict(row) for row in rows], int(total)


def list_preferences(user_id: str) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT key, value, updated_at FROM preferences WHERE user_id = ? ORDER BY key",
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def upsert_preference(user_id: str, key: str, value: str) -> dict[str, Any]:
    stamp = now_iso()
    with connect() as conn:
        conn.execute(
            "INSERT INTO preferences (user_id, key, value, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value, "
            "updated_at = excluded.updated_at",
            (user_id, key, value, stamp),
        )
    return {"key": key, "value": value, "updated_at": stamp}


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
