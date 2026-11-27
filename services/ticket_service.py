"""工单服务（M3-03）。

SQLite 存储，默认与平台数据目录共用 ``data/``，但使用独立文件
``tickets.db``，避免成员二的 ``app.db`` 迁移被工具层反向依赖。

关键语义
--------
* 工单状态：``open -> in_progress -> resolved -> closed``；``open/in_progress`` 可 ``cancelled``；
* ``request_id`` 幂等：同一 user 在 10 分钟内用同一个 request_id 只会创建一张工单；
* 超过 10 分钟后允许同一个 request_id 重新建单（旧映射被替换，旧工单保留）。
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

IDEMPOTENCY_WINDOW_SECONDS = 10 * 60
STATUSES = ("open", "in_progress", "resolved", "closed", "cancelled")
TRANSITIONS = {
    "open": {"in_progress", "resolved", "cancelled"},
    "in_progress": {"resolved", "cancelled"},
    "resolved": {"closed", "in_progress"},
    "closed": set(),
    "cancelled": set(),
}
PRIORITIES = ("low", "normal", "high", "urgent")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id   TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL,
    title       TEXT NOT NULL,
    description TEXT NOT NULL,
    category    TEXT NOT NULL DEFAULT 'general',
    priority    TEXT NOT NULL DEFAULT 'normal',
    status      TEXT NOT NULL DEFAULT 'open',
    resolution  TEXT NOT NULL DEFAULT '',
    request_id  TEXT,
    created_at  TEXT NOT NULL,
    created_ts  REAL NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tickets_user ON tickets (user_id, created_ts DESC);
CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets (status, created_ts DESC);

CREATE TABLE IF NOT EXISTS ticket_requests (
    user_id     TEXT NOT NULL,
    request_id  TEXT NOT NULL,
    ticket_id   TEXT NOT NULL,
    created_ts  REAL NOT NULL,
    PRIMARY KEY (user_id, request_id)
);
"""


class TicketError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _utc_now() -> tuple[str, float]:
    now = datetime.now(timezone.utc)
    return now.isoformat(timespec="seconds"), now.timestamp()


def _db_path() -> Path:
    raw = os.getenv("TICKET_DB_PATH", "").strip()
    if raw:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
        return path
    try:
        from backend.app.config import get_upload_settings

        return get_upload_settings().data_dir / "tickets.db"
    except Exception:
        return Path("data") / "tickets.db"


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    try:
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


def _ticket_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {key: row[key] for key in row.keys()}


def _clean_text(value: Any, name: str, *, max_length: int, required: bool = True) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise TicketError("TOOL_ARG_INVALID", f"{name} 不能为空")
    if len(text) > max_length:
        raise TicketError("TOOL_ARG_INVALID", f"{name} 不能超过 {max_length} 个字符")
    return text


def _new_ticket_id(conn: sqlite3.Connection) -> str:
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    for _ in range(8):
        candidate = f"TKT-{day}-{uuid.uuid4().hex[:6].upper()}"
        exists = conn.execute(
            "SELECT 1 FROM tickets WHERE ticket_id = ?", (candidate,)
        ).fetchone()
        if not exists:
            return candidate
    raise TicketError("TICKET_UNAVAILABLE", "工单号生成失败，请稍后重试")


def create_ticket(
    *,
    user_id: str,
    title: Any,
    description: Any,
    category: Any = "general",
    priority: Any = "normal",
    request_id: Any = None,
) -> tuple[dict[str, Any], bool]:
    """创建工单；返回 ``(ticket, deduped)``。"""
    uid = _clean_text(user_id, "user_id", max_length=80)
    title_text = _clean_text(title, "title", max_length=120)
    description_text = _clean_text(description, "description", max_length=4000)
    category_text = _clean_text(category or "general", "category", max_length=40)
    priority_text = _clean_text(priority or "normal", "priority", max_length=20).lower()
    if priority_text not in PRIORITIES:
        raise TicketError("TOOL_ARG_INVALID", f"priority 必须是 {PRIORITIES} 之一")
    request = _clean_text(request_id, "request_id", max_length=64, required=False) or None

    init_db()
    now_text, now_ts = _utc_now()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if request:
            existing = conn.execute(
                "SELECT t.*, r.created_ts AS request_ts FROM ticket_requests r "
                "JOIN tickets t ON t.ticket_id = r.ticket_id "
                "WHERE r.user_id = ? AND r.request_id = ?",
                (uid, request),
            ).fetchone()
            if existing is not None:
                if now_ts - float(existing["request_ts"] or 0) <= IDEMPOTENCY_WINDOW_SECONDS:
                    ticket = _ticket_row(existing)
                    assert ticket is not None
                    ticket.pop("request_ts", None)
                    return ticket, True
                conn.execute(
                    "DELETE FROM ticket_requests WHERE user_id = ? AND request_id = ?",
                    (uid, request),
                )

        ticket_id = _new_ticket_id(conn)
        conn.execute(
            "INSERT INTO tickets (ticket_id, user_id, title, description, category, priority, "
            "status, resolution, request_id, created_at, created_ts, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'open', '', ?, ?, ?, ?)",
            (ticket_id, uid, title_text, description_text, category_text, priority_text,
             request, now_text, now_ts, now_text),
        )
        if request:
            conn.execute(
                "INSERT OR REPLACE INTO ticket_requests "
                "(user_id, request_id, ticket_id, created_ts) VALUES (?, ?, ?, ?)",
                (uid, request, ticket_id, now_ts),
            )
        row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()

    ticket = _ticket_row(row)
    assert ticket is not None
    return ticket, False


def get_ticket(*, user_id: str, ticket_id: str) -> dict[str, Any]:
    init_db()
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM tickets WHERE ticket_id = ? AND user_id = ?",
            (str(ticket_id), str(user_id)),
        ).fetchone()
    ticket = _ticket_row(row)
    if ticket is None:
        raise TicketError("TICKET_NOT_FOUND", f"工单不存在：{ticket_id}")
    return ticket


def query_tickets(
    *,
    user_id: str,
    ticket_id: str | None = None,
    status: str | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    init_db()
    if ticket_id:
        return [get_ticket(user_id=user_id, ticket_id=ticket_id)]
    if status and status not in STATUSES:
        raise TicketError("TOOL_ARG_INVALID", f"status 必须是 {STATUSES} 之一")
    safe_limit = max(1, min(int(limit), 50))
    with connect() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM tickets WHERE user_id = ? AND status = ? "
                "ORDER BY created_ts DESC LIMIT ?",
                (str(user_id), status, safe_limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM tickets WHERE user_id = ? ORDER BY created_ts DESC LIMIT ?",
                (str(user_id), safe_limit),
            ).fetchall()
    return [item for item in (_ticket_row(row) for row in rows) if item is not None]


def transition_ticket(
    *,
    user_id: str,
    ticket_id: str,
    status: str,
    resolution: str = "",
) -> dict[str, Any]:
    """按状态机更新工单；用于后续 API / 管理端，不在 P0 工具中暴露。"""
    target = str(status or "").strip()
    if target not in STATUSES:
        raise TicketError("TOOL_ARG_INVALID", f"status 必须是 {STATUSES} 之一")
    ticket = get_ticket(user_id=user_id, ticket_id=ticket_id)
    current = str(ticket["status"])
    if target != current and target not in TRANSITIONS.get(current, set()):
        raise TicketError("TOOL_ARG_INVALID", f"不允许从 {current} 流转到 {target}")

    now_text, _ = _utc_now()
    with connect() as conn:
        conn.execute(
            "UPDATE tickets SET status = ?, resolution = ?, updated_at = ? "
            "WHERE ticket_id = ? AND user_id = ?",
            (target, _clean_text(resolution, "resolution", max_length=2000, required=False),
             now_text, ticket_id, user_id),
        )
        row = conn.execute(
            "SELECT * FROM tickets WHERE ticket_id = ? AND user_id = ?",
            (ticket_id, user_id),
        ).fetchone()
    updated = _ticket_row(row)
    assert updated is not None
    return updated


def stats() -> dict[str, int]:
    init_db()
    with connect() as conn:
        rows = conn.execute("SELECT status, COUNT(*) AS n FROM tickets GROUP BY status").fetchall()
    counts = {status: 0 for status in STATUSES}
    counts.update({str(row["status"]): int(row["n"]) for row in rows})
    return counts


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)
