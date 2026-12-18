"""users / auth_events 的读写（S2-06/07）。

全项目唯一写认证 SQL 的地方。占位符统一用 ``?``：SQLite 原生支持，
MySQL 由 ``db_mysql._Conn.execute`` 翻译成 ``%s``，所以同一段 SQL 两边都能跑。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from .. import db_factory as db
from ..config import get_platform_settings
from .ldap_client import DirectoryUser
from .totp import TotpService


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_utc(raw: str) -> datetime | None:
    text = str(raw).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _row(row: Any) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def get_by_username(username: str) -> dict[str, Any] | None:
    with db.connect() as conn:
        return _row(
            conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        )


def get_by_id(user_id: str) -> dict[str, Any] | None:
    with db.connect() as conn:
        return _row(
            conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        )


def sync_directory_user(user: DirectoryUser) -> dict[str, Any]:
    """把目录里的最新属性写进 users（只作缓存与审计，鉴权仍以 LDAP 为准）。"""
    stamp = _now_iso()
    groups_json = json.dumps(user.groups, ensure_ascii=False)
    existing = get_by_username(user.username)
    with db.connect() as conn:
        if existing is None:
            conn.execute(
                "INSERT INTO users (user_id, username, display_name, role, department, "
                "groups_json, totp_enabled, totp_last_step, failed_attempts, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 0, 0, 0, ?, ?)",
                (
                    user.user_id,
                    user.username,
                    user.display_name,
                    user.role,
                    user.department,
                    groups_json,
                    stamp,
                    stamp,
                ),
            )
        else:
            conn.execute(
                "UPDATE users SET display_name = ?, role = ?, department = ?, "
                "groups_json = ?, updated_at = ? WHERE user_id = ?",
                (
                    user.display_name,
                    user.role,
                    user.department,
                    groups_json,
                    stamp,
                    existing["user_id"],
                ),
            )
    return get_by_username(user.username) or {}


def totp_secret(row: dict[str, Any]) -> str | None:
    encrypted = row.get("totp_secret_enc")
    if not encrypted:
        return None
    return TotpService().decrypt(str(encrypted))


def save_secret(user_id: str, secret: str, *, enabled: bool) -> None:
    stamp = _now_iso()
    encrypted = TotpService().encrypt(secret)
    with db.connect() as conn:
        conn.execute(
            "UPDATE users SET totp_secret_enc = ?, totp_enabled = ?, updated_at = ? "
            "WHERE user_id = ?",
            (encrypted, 1 if enabled else 0, stamp, user_id),
        )


def enable_totp(user_id: str, secret: str, recovery_codes: list[str]) -> None:
    stamp = _now_iso()
    with db.connect() as conn:
        conn.execute(
            "UPDATE users SET totp_secret_enc = ?, totp_enabled = 1, totp_last_step = 0, "
            "recovery_codes_json = ?, failed_attempts = 0, locked_until = NULL, updated_at = ? "
            "WHERE user_id = ?",
            (
                TotpService().encrypt(secret),
                json.dumps(recovery_codes, ensure_ascii=False),
                stamp,
                user_id,
            ),
        )


def update_last_step(user_id: str, step: int) -> None:
    with db.connect() as conn:
        conn.execute(
            "UPDATE users SET totp_last_step = ? WHERE user_id = ?", (int(step), user_id)
        )


def register_failure(user_id: str) -> int:
    """失败计数 +1，达阈值写锁定时间；返回当前次数。"""
    cfg = get_platform_settings()
    now = datetime.now(timezone.utc)
    with db.connect() as conn:
        row = conn.execute(
            "SELECT failed_attempts FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        current = int(row["failed_attempts"]) + 1 if row else 1
        locked_until = None
        if current >= cfg.totp_max_fails:
            locked_until = (now + timedelta(minutes=cfg.totp_lock_min)).isoformat(
                timespec="seconds"
            )
        conn.execute(
            "UPDATE users SET failed_attempts = ?, locked_until = ?, updated_at = ? "
            "WHERE user_id = ?",
            (
                current,
                locked_until,
                now.isoformat(timespec="seconds"),
                user_id,
            ),
        )
    return current


def reset_failures(user_id: str) -> None:
    with db.connect() as conn:
        conn.execute(
            "UPDATE users SET failed_attempts = 0, locked_until = NULL, updated_at = ? "
            "WHERE user_id = ?",
            (_now_iso(), user_id),
        )


def lock_remaining(row: dict[str, Any]) -> int:
    """剩余锁定秒数；0 表示未锁定。"""
    raw = row.get("locked_until")
    if not raw:
        return 0
    until = _parse_utc(str(raw))
    if until is None:
        return 0
    remaining = (until - datetime.now(timezone.utc)).total_seconds()
    return max(0, int(remaining))


def log_event(
    *,
    event_type: str,
    username: str,
    success: bool,
    user_id: str | None = None,
    ip: str = "",
    user_agent: str = "",
    detail: str = "",
) -> None:
    with db.connect() as conn:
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
                _now_iso(),
            ),
        )


def list_events(username: str, limit: int = 20) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT event_type, success, detail, created_at FROM auth_events "
            "WHERE username = ? ORDER BY created_at DESC LIMIT ?",
            (username, limit),
        ).fetchall()
    return [dict(row) for row in rows]
