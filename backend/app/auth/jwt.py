"""JWT（S2-07）：HS256、8 小时、claims 固定（契约 §7.3）。

``jti`` 黑名单同时写进程内字典与可选的 Redis（``REDIS_URL``）；
Redis 不可达时 fail-open 退回进程内，保证 logout 之外的功能不中断。
"""

from __future__ import annotations

import time
import uuid
from typing import Any

import jwt as pyjwt

from .. import cache

ISSUER = "rag-platform"
CONTRACT_VER = "3.0"


class TokenExpired(Exception):
    pass


class TokenInvalid(Exception):
    pass


_revoked: dict[str, int] = {}


def issue(
    *,
    user_id: str,
    username: str,
    role: str,
    department: str,
    secret: str,
    ttl_minutes: int,
) -> dict[str, Any]:
    now = int(time.time())
    jti = uuid.uuid4().hex
    claims = {
        "sub": user_id,
        "username": username,
        "role": role,
        "dept": department,
        "jti": jti,
        "iat": now,
        "exp": now + ttl_minutes * 60,
        "iss": ISSUER,
        "ver": CONTRACT_VER,
    }
    token = pyjwt.encode(claims, secret, algorithm="HS256")
    return {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": ttl_minutes * 60,
        "claims": claims,
    }


def decode(token: str, secret: str) -> dict[str, Any]:
    if not secret:
        raise TokenInvalid("JWT_SECRET 未配置")
    try:
        claims = pyjwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            options={"require": ["exp", "iat", "sub"]},
            issuer=ISSUER,
        )
    except pyjwt.ExpiredSignatureError as exc:
        raise TokenExpired("令牌已过期") from exc
    except pyjwt.InvalidTokenError as exc:
        raise TokenInvalid(str(exc)) from exc
    if is_revoked(str(claims.get("jti", ""))):
        raise TokenExpired("令牌已注销")
    return claims


def revoke(jti: str, exp: int | None = None) -> None:
    expires_at = int(exp or (time.time() + 8 * 3600))
    _revoked[jti] = expires_at
    ttl = max(1, expires_at - int(time.time()))
    cache.set_json(f"rag:auth:revoked:{jti}", True, ttl)


def is_revoked(jti: str) -> bool:
    if not jti:
        return False
    _prune()
    if jti in _revoked:
        return True
    if cache.get_json(f"rag:auth:revoked:{jti}"):
        # 其他后端副本/其他进程写入的黑名单，缓存在本进程一小段时间。
        _revoked[jti] = int(time.time()) + 3600
        return True
    return False


def _prune() -> None:
    now = int(time.time())
    for key in [key for key, exp in _revoked.items() if exp <= now]:
        _revoked.pop(key, None)


def reset_blacklist() -> None:
    """测试用：清空吊销表（含 Redis 中的同名键）。"""
    _revoked.clear()
    cache.delete_prefix("rag:auth:revoked:")
