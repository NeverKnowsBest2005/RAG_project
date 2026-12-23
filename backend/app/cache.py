"""可选的 Redis 缓存（成员五 S5-06）。

设计目标只有两个：
1. 配置了 ``REDIS_URL`` 时，把一次性 password_token、JWT jti 黑名单、
   TOTP 重放标记等跨请求状态放到 Redis，让 backend 多副本/重启后仍然有效；
2. Redis 不可达时 fail-open：所有操作退回进程内数据，登录/问答不中断，
   同时 ``/health`` 的 ``cache`` 分段返回 ``degraded``。

没有配置 ``REDIS_URL`` 时不尝试连接 Redis，``cache`` 分段为 ``in-process/ok``，
保证本地与 AUTH_MODE=off 回归测试不需要额外服务。
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .config import get_platform_settings

try:  # 单元测试环境可能没装 redis，只有配置了 REDIS_URL 时才需要它
    import redis as _redis
except ImportError:  # pragma: no cover - 取决于运行环境
    _redis = None  # type: ignore[assignment]

_lock = threading.Lock()
_client: Any = None
_client_url: str | None = None
_last_error: str = ""


def redis_url() -> str:
    return (get_platform_settings().redis_url or "").strip()


def _redacted(url: str) -> str:
    parts = urlsplit(url)
    host = parts.hostname or "redis"
    port = f":{parts.port}" if parts.port else ""
    path = parts.path or ""
    return f"redis://{host}{port}{path}"


def _reset_if_url_changed() -> None:
    global _client, _client_url, _last_error
    url = redis_url()
    with _lock:
        if _client_url != url:
            _client = None
            _client_url = url
            _last_error = ""


def _get_client() -> Any | None:
    global _client, _last_error
    _reset_if_url_changed()
    url = redis_url()
    if not url:
        return None
    with _lock:
        if _client is not None:
            return _client
        if _redis is None:
            _last_error = "未安装 redis 依赖（fail-open）"
            return None
        try:
            _client = _redis.Redis.from_url(
                url,
                socket_timeout=0.6,
                socket_connect_timeout=0.6,
                decode_responses=True,
            )
            return _client
        except Exception as exc:  # noqa: BLE001 - 缓存故障不能拖垮业务
            _last_error = f"{type(exc).__name__}: {exc}"
            _client = None
            return None


def _drop_client(message: str) -> None:
    global _client, _last_error
    with _lock:
        _client = None
        _last_error = message


def health() -> dict[str, str]:
    """返回契约 §7.11 的 cache 分段。Redis 配置了但连不上 = degraded。"""
    url = redis_url()
    if not url:
        return {
            "backend": "in-process",
            "status": "ok",
            "detail": "未配置 REDIS_URL，使用进程内缓存（AUTH_MODE=off/本地测试）",
        }
    client = _get_client()
    if client is None:
        return {
            "backend": "redis",
            "status": "degraded",
            "detail": f"Redis 不可达，已 fail-open：{_last_error or '未连接'}",
        }
    try:
        if client.ping():
            return {
                "backend": "redis",
                "status": "ok",
                "detail": _redacted(url),
            }
        _last_error = "ping 返回 false"
    except Exception as exc:  # noqa: BLE001
        _last_error = f"{type(exc).__name__}: {exc}"
        _drop_client(_last_error)
    return {
        "backend": "redis",
        "status": "degraded",
        "detail": f"Redis 不可达，已 fail-open：{_last_error}",
    }


def set_json(key: str, value: Any, ttl: int) -> bool:
    client = _get_client()
    if client is None:
        return False
    try:
        client.setex(key, max(1, int(ttl)), json.dumps(value, ensure_ascii=False))
        return True
    except Exception as exc:  # noqa: BLE001
        _drop_client(f"{type(exc).__name__}: {exc}")
        return False


def get_json(key: str) -> Any | None:
    client = _get_client()
    if client is None:
        return None
    try:
        raw = client.get(key)
    except Exception as exc:  # noqa: BLE001
        _drop_client(f"{type(exc).__name__}: {exc}")
        return None
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None


def pop_json(key: str) -> Any | None:
    """取出并删除：password_token 必须一次性，不能 GET 后再 DEL 留竞态。"""
    client = _get_client()
    if client is None:
        return None
    try:
        if hasattr(client, "getdel"):
            raw = client.getdel(key)
        else:  # pragma: no cover - 兼容旧 redis-py/Redis
            raw = client.execute_command("GETDEL", key)
    except Exception as exc:  # noqa: BLE001
        _drop_client(f"{type(exc).__name__}: {exc}")
        return None
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None


def set_int(key: str, value: int, ttl: int) -> bool:
    return set_json(key, int(value), ttl)


def get_int(key: str) -> int | None:
    value = get_json(key)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def delete(key: str) -> None:
    client = _get_client()
    if client is None:
        return
    try:
        client.delete(key)
    except Exception as exc:  # noqa: BLE001
        _drop_client(f"{type(exc).__name__}: {exc}")


def delete_prefix(prefix: str) -> None:
    client = _get_client()
    if client is None:
        return
    try:
        for key in client.scan_iter(match=f"{prefix}*", count=200):
            client.delete(key)
    except Exception as exc:  # noqa: BLE001
        _drop_client(f"{type(exc).__name__}: {exc}")


def reset_cache_state() -> None:
    """测试用：丢弃客户端与上次错误，下一次操作按当前 REDIS_URL 重建。"""
    global _client, _client_url, _last_error
    with _lock:
        _client = None
        _client_url = None
        _last_error = ""


def wait_until_available(timeout_seconds: float = 2.0) -> bool:
    """启动/测试辅助：短轮询 Redis；不影响业务 fail-open。"""
    deadline = time.time() + max(0.0, timeout_seconds)
    while True:
        status = health()
        if status["status"] == "ok" or not redis_url():
            return status["status"] == "ok" or not redis_url()
        if time.time() >= deadline:
            return False
        time.sleep(0.1)
