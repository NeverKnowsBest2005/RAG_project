"""认证错误：HTTP 状态码 + 契约错误码（§7.3）。

单独一套而不是塞进 ``errors.ErrorCode``：那张表参与 SSE 的 fatal 判定，
认证错误永远发生在开流之前，混进去会让 ``FATAL_CODES`` 的语义变模糊。
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

AUTH_REQUIRED = "AUTH_REQUIRED"
AUTH_BAD_CREDENTIALS = "AUTH_BAD_CREDENTIALS"
AUTH_TOTP_REQUIRED = "AUTH_TOTP_REQUIRED"
AUTH_TOTP_INVALID = "AUTH_TOTP_INVALID"
AUTH_TOTP_REPLAY = "AUTH_TOTP_REPLAY"
AUTH_TOKEN_EXPIRED = "AUTH_TOKEN_EXPIRED"
AUTH_FORBIDDEN = "AUTH_FORBIDDEN"
AUTH_LOCKED = "AUTH_LOCKED"
AUTH_LDAP_UNAVAILABLE = "AUTH_LDAP_UNAVAILABLE"
AUTH_PASSWORD_UNSUPPORTED = "AUTH_PASSWORD_UNSUPPORTED"


class AuthError(Exception):
    """带状态码的认证异常；由 ``register_auth_handlers`` 转成统一错误体。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        extra: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra or {}

    def body(self) -> dict[str, object]:
        payload: dict[str, object] = {"code": self.code, "message": self.message}
        payload.update(self.extra)
        return {"error": payload}


def register_auth_handlers(app: FastAPI) -> None:
    @app.exception_handler(AuthError)
    async def _handle(request: Request, exc: AuthError) -> JSONResponse:
        response = JSONResponse(status_code=exc.status_code, content=exc.body())
        if exc.status_code == 401:
            response.headers["WWW-Authenticate"] = "Bearer"
        return response
