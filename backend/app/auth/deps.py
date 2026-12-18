"""FastAPI 认证依赖（S2-08）。

``AUTH_MODE=off`` 必须与 v2.0 完全一致：不要求 Bearer，``X-User-Id``
仍然生效，返回一个虚拟 admin。这是 165 个旧测试能继续跑的前提（红线 3）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from fastapi import Depends, Request

from ..config import get_platform_settings
from . import jwt as jwt_mod
from .errors import (
    AUTH_FORBIDDEN,
    AUTH_REQUIRED,
    AUTH_TOKEN_EXPIRED,
    AuthError,
)


@dataclass(frozen=True)
class AuthUser:
    user_id: str
    username: str
    display_name: str = ""
    role: str = "employee"
    department: str = "public"
    groups: tuple[str, ...] = field(default_factory=tuple)
    totp_enabled: bool = False

    def as_dict(self) -> dict[str, object]:
        return {
            "user_id": self.user_id,
            "username": self.username,
            "display_name": self.display_name,
            "role": self.role,
            "department": self.department,
            "groups": list(self.groups),
            "totp_enabled": self.totp_enabled,
        }


def virtual_admin(user_id: str = "demo-user") -> AuthUser:
    return AuthUser(
        user_id=user_id or "demo-user",
        username=user_id or "demo-user",
        display_name="演示用户",
        role="admin",
        department="public",
        groups=(),
        totp_enabled=False,
    )


def _bearer(request: Request) -> str:
    header = request.headers.get("Authorization") or ""
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AuthError(401, AUTH_REQUIRED, "缺少访问令牌")
    return token.strip()


def current_user(request: Request) -> AuthUser:
    cfg = get_platform_settings()

    if not cfg.auth_enabled:
        return virtual_admin(request.headers.get("X-User-Id") or "demo-user")

    token = _bearer(request)
    try:
        claims = jwt_mod.decode(token, cfg.jwt_secret)
    except jwt_mod.TokenExpired as exc:
        raise AuthError(401, AUTH_TOKEN_EXPIRED, "登录已过期，请重新登录") from exc
    except jwt_mod.TokenInvalid as exc:
        raise AuthError(401, AUTH_REQUIRED, "访问令牌无效") from exc

    return AuthUser(
        user_id=str(claims.get("sub") or ""),
        username=str(claims.get("username") or ""),
        role=str(claims.get("role") or "employee"),
        department=str(claims.get("dept") or "public"),
        groups=(),
        totp_enabled=True,
    )


def require_user(user: AuthUser = Depends(current_user)) -> AuthUser:
    return user


def require_role(*roles: str):
    """``admin`` 恒通过；其余按角色白名单。"""

    allowed = set(roles)

    def _dep(user: AuthUser = Depends(current_user)) -> AuthUser:
        if user.role == "admin" or user.role in allowed:
            return user
        raise AuthError(403, AUTH_FORBIDDEN, "当前角色无权执行该操作")

    return _dep
