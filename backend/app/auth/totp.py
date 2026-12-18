"""TOTP（S2-07）。

两个容易踩的点，代码里已经处理：

1. **secret 不能明文落库**：``Fernet`` 对称加密，密钥由 ``TOTP_ENC_KEY``
   派生；没配就退化为 ``JWT_SECRET``，再没有就用开发默认值（并在启动日志
   里警告）。换密钥会导致老用户需要重新绑定，这是有意为之。
2. **动态码只能一次有效**：``valid_window=1`` 允许前后 30 秒漂移，
   因此用 ``totp_last_step`` 记录已用窗口，``step <= last_step`` 判重放。
"""

from __future__ import annotations

import base64
import hashlib
import io
import secrets
import time
from dataclasses import dataclass

import pyotp
from cryptography.fernet import Fernet, InvalidToken

from ..config import PlatformSettings, get_platform_settings

STEP_SECONDS = 30


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    step: int
    reason: str  # ok | invalid | replay


class TotpService:
    def __init__(self, settings: PlatformSettings | None = None) -> None:
        self.settings = settings or get_platform_settings()
        self.issuer = self.settings.totp_issuer
        self.window = self.settings.totp_window
        self._fernet = Fernet(self._fernet_key())

    def _fernet_key(self) -> bytes:
        material = (
            self.settings.totp_enc_key
            or self.settings.jwt_secret
            or "rag-dev-only-not-for-production"
        )
        digest = hashlib.sha256(material.encode("utf-8")).digest()
        return base64.urlsafe_b64encode(digest)

    # -- secret --
    def new_secret(self) -> str:
        return pyotp.random_base32()

    def encrypt(self, secret: str) -> str:
        return self._fernet.encrypt(secret.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> str | None:
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError):
            return None

    # -- 绑定 --
    def provisioning_uri(self, username: str, secret: str) -> str:
        return pyotp.TOTP(secret).provisioning_uri(
            name=username, issuer_name=self.issuer
        )

    def qr_png(self, uri: str) -> bytes:
        import qrcode

        image = qrcode.make(uri)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    # -- 校验 --
    @staticmethod
    def current_step() -> int:
        return int(time.time()) // STEP_SECONDS

    def verify(self, secret: str, code: str, last_step: int = 0) -> VerifyResult:
        code = (code or "").strip().replace(" ", "")
        current = self.current_step()
        if len(code) != 6 or not code.isdigit():
            return VerifyResult(False, current, "invalid")

        totp = pyotp.TOTP(secret)
        matched: int | None = None
        # 逐个候选窗口校验，记录真正命中的 step；不能只拿 current_step 判重放，
        # 否则上一窗口的码与下一窗口的码会互相误判。
        for candidate in range(current - self.window, current + self.window + 1):
            if secrets.compare_digest(str(totp.at(candidate * STEP_SECONDS)), code):
                matched = candidate
                break
        if matched is None:
            return VerifyResult(False, current, "invalid")
        if matched <= int(last_step or 0):
            return VerifyResult(False, current, "replay")
        return VerifyResult(True, matched, "ok")

    @staticmethod
    def recovery_codes(count: int = 10) -> list[str]:
        return [secrets.token_hex(4).upper() for _ in range(count)]
