"""工具审计（M3-05）。

只记录“谁在什么时候调用了哪个工具、参数哈希、耗时和错误码”，
不记录 query / 工单描述等正文，避免审计文件变成敏感数据副本。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
import threading
import time
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()
_DEFAULT_NAME = "mcp.jsonl"
logger = logging.getLogger(__name__)


def _audit_path() -> Path:
    raw_dir = os.getenv("TOOL_AUDIT_DIR", "").strip()
    if raw_dir:
        return Path(raw_dir) / f"mcp-{time.strftime('%Y%m%d')}.jsonl"

    raw = os.getenv("TOOL_AUDIT_PATH", "").strip()
    if raw:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
        if os.getenv("TOOL_AUDIT_ROTATE", "").lower() in {"1", "true", "yes", "on"}:
            return path.parent / f"mcp-{time.strftime('%Y%m%d')}.jsonl"
        return path

    try:
        from backend.app.config import get_upload_settings

        base = get_upload_settings().data_dir / "audit"
    except Exception:
        base = Path("data") / "audit"

    if os.getenv("TOOL_AUDIT_ROTATE", "").lower() in {"1", "true", "yes", "on"}:
        return base / f"mcp-{time.strftime('%Y%m%d')}.jsonl"
    return base / _DEFAULT_NAME


def args_hash(args: Any) -> str:
    """稳定哈希，不保留参数正文。"""
    payload = json.dumps(args, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:32]


def audit_tool_call(
    *,
    trace_id: str,
    context: dict[str, Any] | None,
    tool: str,
    args: Any,
    ok: bool,
    latency_ms: int,
    error_code: str | None,
) -> None:
    row = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "trace_id": trace_id,
        "user_id": str((context or {}).get("user_id") or ""),
        "session_id": str((context or {}).get("session_id") or ""),
        "tool": tool,
        "args_hash": args_hash(args),
        "ok": bool(ok),
        "latency_ms": int(latency_ms),
        "error_code": error_code,
        "container": os.getenv("CONTAINER_NAME") or socket.gethostname(),
        "pid": os.getpid(),
    }
    line = json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"

    path = _audit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()

    logger.info(
        "tool_audit tool=%s ok=%s latency_ms=%s trace_id=%s container=%s pid=%s",
        row["tool"],
        row["ok"],
        row["latency_ms"],
        row["trace_id"],
        row["container"],
        row["pid"],
    )
