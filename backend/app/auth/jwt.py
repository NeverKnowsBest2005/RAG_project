"""JWT（S2-07）：HS256、8 小时、claims 固定（契约 §7.3）。

``jti`` 黑名单放在进程内字典里——单容器演示够用，阶段四换 Redis 后
只需替换 ``revoke`` / ``is_revoked`` 两个函数，调用方不动。
"""

from __future__ import annotations

import time
import uuid
from typing import Any

import jwt as pyjwt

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
    _revoked[jti] = int(exp or (time.time() + 8 * 3600))


def is_revoked(jti: str) -> bool:
    if not jti:
        return False
    _prune()
    return jti in _revoked


def _prune() -> None:
    now = int(time.time())
    for key in [key for key, exp in _revoked.items() if exp <= now]:
        _revoked.pop(key, None)


def reset_blacklist() -> None:
    """测试用：清空吊销表。"""
    _revoked.clear()
