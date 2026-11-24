from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

from .config import get_upload_settings

SCHEMA_VERSION = 1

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

CREATE INDEX IF NOT EXISTS idx_jobs_doc ON ingest_jobs (doc_id);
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


def create_document_with_job(document: dict[str, Any], job: dict[str, Any]) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO documents (doc_id, kb_id, doc_name, mime, size_bytes, sha256, version, "
            "status, chunk_count, embedding_model, error_code, error_message, created_at, updated_at) "
            "VALUES (:doc_id, :kb_id, :doc_name, :mime, :size_bytes, :sha256, :version, :status, "
            ":chunk_count, :embedding_model, :error_code, :error_message, :created_at, :updated_at)",
            document,
        )
        conn.execute(
            "INSERT INTO ingest_jobs (job_id, doc_id, status, stage, progress, attempts, "
            "error_code, error_message, created_at, updated_at) "
            "VALUES (:job_id, :doc_id, :status, :stage, :progress, :attempts, "
            ":error_code, :error_message, :created_at, :updated_at)",
            job,
        )
