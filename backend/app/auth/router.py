"""``/api/auth/*`` 契约实现（S2-08，契约 §7.3）。

两段式登录的中间态 ``password_token``：一次性、5 分钟、绑定 ip+ua。
配置 ``REDIS_URL`` 时写入 Redis（跨进程可用），同时保留进程内副本，
Redis 不可达时 fail-open，不影响登录。
"""

from __future__ import annotations

import base64
import secrets
import time
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import cache
from ..config import get_platform_settings
from . import jwt as jwt_mod
from . import store
from .deps import AuthUser, current_user, virtual_admin
from .errors import (
    AUTH_BAD_CREDENTIALS,
    AUTH_LDAP_UNAVAILABLE,
    AUTH_LOCKED,
    AUTH_PASSWORD_UNSUPPORTED,
    AUTH_REQUIRED,
    AUTH_TOTP_INVALID,
    AUTH_TOTP_REPLAY,
    AuthError,
)
from .ldap_client import LdapAuthenticator
from .totp import TotpService

router = APIRouter(prefix="/api/auth", tags=["auth"])

PASSWORD_TOKEN_TTL = 300
_PASSWORD_TOKENS: dict[str, dict[str, Any]] = {}


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class TotpLoginRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    password_token: str = Field(min_length=1, max_length=128)
    code: str = Field(min_length=1, max_length=16)


class ActivateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    code: str = Field(min_length=1, max_length=16)


class PasswordChangeRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


# ----------------------------------------------------------------------
# 中间态
# ----------------------------------------------------------------------
def _client_meta(request: Request) -> tuple[str, str]:
    ip = request.client.host if request.client else ""
    return ip, request.headers.get("User-Agent", "")[:256]


def _issue_password_token(user_id: str, username: str, request: Request) -> str:
    token = "tkt_" + secrets.token_urlsafe(18)
    ip, ua = _client_meta(request)
    record = {
        "user_id": user_id,
        "username": username,
        "exp": time.time() + PASSWORD_TOKEN_TTL,
        "ip": ip,
        "ua": ua,
    }
    _PASSWORD_TOKENS[token] = record
    cache.set_json(f"rag:auth:pwd:{token}", record, PASSWORD_TOKEN_TTL)
    _prune_tokens()
    return token


def _consume_password_token(token: str, request: Request) -> dict[str, Any]:
    # Redis 侧 GETDEL 保证跨副本一次性；Redis 不可达时退回本地字典（fail-open）。
    record = cache.pop_json(f"rag:auth:pwd:{token}")
    local = _PASSWORD_TOKENS.pop(token, None)
    if record is None:
        record = local
    if record is None:
        raise AuthError(401, AUTH_REQUIRED, "password_token 无效或已使用，请重新登录")
    if record["exp"] < time.time():
        raise AuthError(401, AUTH_REQUIRED, "password_token 已过期，请重新登录")
    ip, ua = _client_meta(request)
    if record["ip"] != ip or record["ua"] != ua:
        # 绑定来源：token 被搬到另一台机器上不能直接用。
        raise AuthError(401, AUTH_REQUIRED, "password_token 与请求来源不匹配")
    return record


def _prune_tokens() -> None:
    now = time.time()
    for key in [key for key, value in _PASSWORD_TOKENS.items() if value["exp"] < now]:
        _PASSWORD_TOKENS.pop(key, None)


def reset_password_tokens() -> None:
    """测试用：清空一次性凭证（含 Redis 中的同名键）。"""
    _PASSWORD_TOKENS.clear()
    cache.delete_prefix("rag:auth:pwd:")


# ----------------------------------------------------------------------
# 视图
# ----------------------------------------------------------------------
def _user_payload(user: dict[str, Any]) -> dict[str, Any]:
    import json

    groups: list[str] = []
    raw = user.get("groups_json")
    if raw:
        try:
            groups = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            groups = []
    return {
        "user_id": user.get("user_id"),
        "username": user.get("username"),
        "display_name": user.get("display_name") or user.get("username"),
        "role": user.get("role") or "employee",
        "department": user.get("department") or "public",
        "groups": groups,
        "totp_enabled": bool(user.get("totp_enabled")),
    }


def _issue_access_token(user: dict[str, Any]) -> dict[str, Any]:
    cfg = get_platform_settings()
    if not cfg.jwt_secret:
        # AUTH_MODE=off 且未配密钥：不签 token，前端也不会用。
        return {"access_token": "", "token_type": "Bearer", "expires_in": 0}
    issued = jwt_mod.issue(
        user_id=str(user["user_id"]),
        username=str(user["username"]),
        role=str(user.get("role") or "employee"),
        department=str(user.get("department") or "public"),
        secret=cfg.jwt_secret,
        ttl_minutes=cfg.access_token_ttl_min,
    )
    return {
        "access_token": issued["access_token"],
        "token_type": "Bearer",
        "expires_in": issued["expires_in"],
    }


def _ensure_not_locked(user: dict[str, Any]) -> None:
    remaining = store.lock_remaining(user)
    if remaining > 0:
        raise AuthError(
            429,
            AUTH_LOCKED,
            f"账号已锁定，请 {remaining} 秒后重试",
            extra={"retry_after": remaining},
        )


def _totp_service() -> TotpService:
    return TotpService()


# ----------------------------------------------------------------------
# 路由
# ----------------------------------------------------------------------
@router.post("/login", summary="第一步：LDAP 校验密码")
async def login(payload: LoginRequest, request: Request) -> dict[str, Any]:
    cfg = get_platform_settings()

    if not cfg.auth_enabled:
        user = virtual_admin(payload.username or "demo-user")
        token = _issue_access_token(
            {
                "user_id": user.user_id,
                "username": user.username,
                "role": user.role,
                "department": user.department,
            }
        )
        return {"next": "done", **token, "user": user.as_dict()}

    ip, ua = _client_meta(request)
    existing = store.get_by_username(payload.username)
    if existing is not None:
        _ensure_not_locked(existing)

    try:
        directory_user = LdapAuthenticator(cfg).authenticate(
            payload.username, payload.password
        )
    except AuthError as exc:
        store.log_event(
            event_type="login_password",
            username=payload.username,
            success=False,
            ip=ip,
            user_agent=ua,
            detail=exc.code,
        )
        raise

    if directory_user is None:
        store.log_event(
            event_type="login_password",
            username=payload.username,
            success=False,
            ip=ip,
            user_agent=ua,
            detail=AUTH_BAD_CREDENTIALS,
        )
        raise AuthError(
            401,
            AUTH_BAD_CREDENTIALS,
            "用户名或密码错误",
            extra={"next": "denied"},
        )

    row = store.sync_directory_user(directory_user)
    _ensure_not_locked(row)
    store.log_event(
        event_type="login_password",
        username=payload.username,
        success=True,
        user_id=str(row["user_id"]),
        ip=ip,
        user_agent=ua,
    )

    token = _issue_password_token(str(row["user_id"]), str(row["username"]), request)

    if not row.get("totp_enabled"):
        secret = _totp_service().new_secret()
        store.save_secret(str(row["user_id"]), secret, enabled=False)
        return {
            "next": "enroll",
            "password_token": token,
            "expires_in": PASSWORD_TOKEN_TTL,
            "otpauth_url": _totp_service().provisioning_uri(str(row["username"]), secret),
            "user": _user_payload(row),
        }

    return {
        "next": "totp",
        "password_token": token,
        "expires_in": PASSWORD_TOKEN_TTL,
    }


@router.post("/login/totp", summary="第二步：校验动态码并签发 JWT")
async def login_totp(payload: TotpLoginRequest, request: Request) -> dict[str, Any]:
    cfg = get_platform_settings()
    if not cfg.auth_enabled:
        user = virtual_admin()
        return {"next": "done", **_issue_access_token(user.as_dict()), "user": user.as_dict()}

    record = _consume_password_token(payload.password_token, request)
    row = store.get_by_id(record["user_id"])
    if row is None:
        raise AuthError(401, AUTH_BAD_CREDENTIALS, "用户名或密码错误")
    _ensure_not_locked(row)

    secret = store.totp_secret(row)
    if not secret:
        raise AuthError(401, AUTH_TOTP_INVALID, "尚未绑定动态码，请先完成绑定")

    replay_key = f"rag:auth:totp-step:{row['user_id']}"
    last_step = max(
        int(row.get("totp_last_step") or 0),
        cache.get_int(replay_key) or 0,
    )
    result = _totp_service().verify(secret, payload.code, last_step)
    ip, ua = _client_meta(request)

    if not result.ok:
        if result.reason == "replay":
            store.log_event(
                event_type="login_totp",
                username=str(row["username"]),
                success=False,
                user_id=str(row["user_id"]),
                ip=ip,
                user_agent=ua,
                detail=AUTH_TOTP_REPLAY,
            )
            raise AuthError(401, AUTH_TOTP_REPLAY, "该动态码已使用，请等待下一个")

        attempts = store.register_failure(str(row["user_id"]))
        remaining = max(0, cfg.totp_max_fails - attempts)
        store.log_event(
            event_type="login_totp",
            username=str(row["username"]),
            success=False,
            user_id=str(row["user_id"]),
            ip=ip,
            user_agent=ua,
            detail=f"{AUTH_TOTP_INVALID}:{attempts}",
        )
        if remaining == 0:
            raise AuthError(
                429,
                AUTH_LOCKED,
                f"连续验证失败，账号锁定 {cfg.totp_lock_min} 分钟",
                extra={"retry_after": cfg.totp_lock_min * 60},
            )
        raise AuthError(
            401,
            AUTH_TOTP_INVALID,
            "动态码错误",
            extra={"remaining_attempts": remaining},
        )

    store.update_last_step(str(row["user_id"]), result.step)
    cache.set_int(replay_key, result.step, 120)
    store.reset_failures(str(row["user_id"]))
    recovery_codes: list[str] | None = None
    if not row.get("totp_enabled"):
        # 首次登录：login 已经把待绑定 secret 写进 users，这里用首个动态码
        # 完成绑定，避免“没有 Bearer 就调不了 /totp/activate”的死循环。
        recovery_codes = _totp_service().recovery_codes()
        store.enable_totp(str(row["user_id"]), secret, recovery_codes)
        row = store.get_by_id(str(row["user_id"])) or row
    store.log_event(
        event_type="login_totp",
        username=str(row["username"]),
        success=True,
        user_id=str(row["user_id"]),
        ip=ip,
        user_agent=ua,
    )
    payload: dict[str, Any] = {
        "next": "done",
        **_issue_access_token(row),
        "user": _user_payload(row),
    }
    if recovery_codes:
        payload["recovery_codes"] = recovery_codes
    return payload


@router.post("/totp/enroll", summary="重新绑定动态码（取新密钥）")
async def enroll(user: AuthUser = Depends(current_user)) -> dict[str, Any]:
    cfg = get_platform_settings()
    if not cfg.auth_enabled:
        raise AuthError(400, AUTH_PASSWORD_UNSUPPORTED, "AUTH_MODE=off 时不需要绑定动态码")

    row = store.get_by_id(user.user_id)
    if row is None:
        raise AuthError(401, AUTH_REQUIRED, "用户不存在，请重新登录")

    secret = _totp_service().new_secret()
    store.save_secret(user.user_id, secret, enabled=False)
    uri = _totp_service().provisioning_uri(str(row["username"]), secret)
    png = _totp_service().qr_png(uri)
    return {
        "otpauth_url": uri,
        "qr_png_base64": base64.b64encode(png).decode("ascii"),
        "secret": secret,
    }


@router.post("/totp/activate", summary="提交首个动态码完成绑定")
async def activate(
    payload: ActivateRequest, user: AuthUser = Depends(current_user)
) -> dict[str, Any]:
    cfg = get_platform_settings()
    if not cfg.auth_enabled:
        raise AuthError(400, AUTH_PASSWORD_UNSUPPORTED, "AUTH_MODE=off 时不需要绑定动态码")

    row = store.get_by_id(user.user_id)
    if row is None:
        raise AuthError(401, AUTH_REQUIRED, "用户不存在，请重新登录")

    secret = store.totp_secret(row)
    if not secret:
        raise AuthError(400, AUTH_TOTP_INVALID, "请先调用 /totp/enroll 获取密钥")

    result = _totp_service().verify(secret, payload.code, 0)
    if not result.ok:
        raise AuthError(401, AUTH_TOTP_INVALID, "动态码错误，请确认手机时间是否准确")

    codes = _totp_service().recovery_codes()
    store.enable_totp(user.user_id, secret, codes)
    store.update_last_step(user.user_id, result.step)
    cache.set_int(f"rag:auth:totp-step:{user.user_id}", result.step, 120)
    return {"totp_enabled": True, "recovery_codes": codes}


@router.get("/me", summary="当前登录用户")
async def me(user: AuthUser = Depends(current_user)) -> dict[str, Any]:
    payload = user.as_dict()
    row = store.get_by_id(user.user_id)
    if row is not None:
        payload.update(_user_payload(row))
    return {"user": payload}


@router.post("/logout", summary="注销当前令牌")
async def logout(request: Request, user: AuthUser = Depends(current_user)) -> dict[str, Any]:
    cfg = get_platform_settings()
    if cfg.auth_enabled and cfg.jwt_secret:
        header = request.headers.get("Authorization") or ""
        token = header.partition(" ")[2].strip()
        try:
            claims = jwt_mod.decode(token, cfg.jwt_secret)
            jwt_mod.revoke(str(claims.get("jti", "")), int(claims.get("exp", 0)))
        except (jwt_mod.TokenExpired, jwt_mod.TokenInvalid):
            pass
    return {"ok": True}


@router.patch("/password", summary="修改 LDAP 密码")
async def change_password(
    payload: PasswordChangeRequest, user: AuthUser = Depends(current_user)
) -> dict[str, Any]:
    raise AuthError(
        501,
        AUTH_PASSWORD_UNSUPPORTED,
        "本阶段未开放自助改密，请联系管理员在目录服务中重置",
    )
