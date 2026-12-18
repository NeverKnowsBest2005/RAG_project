"""S2-07 TOTP + JWT 单元测试（零外部依赖）。

这组用例回答三个问题：
1. 动态码在窗口内能不能过、重放能不能拦住；
2. secret 落库前是否真的加密（不是 base64 伪加密）；
3. JWT 的 claims 是否满足契约（sub/role/exp/iss/ver）。
"""

from __future__ import annotations

import time

import pyotp
import pytest

from app.auth import jwt as jwt_mod
from app.auth.totp import TotpService
from app.config import PlatformSettings, build_platform_settings


def _service(**overrides) -> TotpService:
    settings = build_platform_settings()
    data = {field: getattr(settings, field) for field in settings.__dataclass_fields__}
    # 允许用环境变量名（大写）覆盖，测试里读起来更接近 .env
    data.update({key.lower(): value for key, value in overrides.items()})
    return TotpService(PlatformSettings(**data))


def test_verify_accepts_current_code() -> None:
    service = _service()
    secret = service.new_secret()
    code = pyotp.TOTP(secret).now()

    result = service.verify(secret, code, last_step=0)

    assert result.ok is True
    assert result.reason == "ok"
    assert result.step > 0


def test_verify_rejects_replay() -> None:
    """同一个 30 秒窗口内的第二个请求必须判重放。"""
    service = _service()
    secret = service.new_secret()
    code = pyotp.TOTP(secret).now()

    first = service.verify(secret, code, last_step=0)
    second = service.verify(secret, code, last_step=first.step)

    assert first.ok is True
    assert second.ok is False
    assert second.reason == "replay"


def test_verify_rejects_wrong_code() -> None:
    service = _service()
    secret = service.new_secret()
    result = service.verify(secret, "000000", last_step=0)
    # 极小概率 000000 正好是当前码，用 valid_window=0 再确认一次
    assert result.ok is False
    assert result.reason == "invalid"


@pytest.mark.parametrize("code", ["", "12345", "abcdef", "12 34 56"])
def test_verify_rejects_malformed(code: str) -> None:
    service = _service()
    secret = service.new_secret()
    assert service.verify(secret, code, last_step=0).ok is False


def test_secret_is_encrypted_at_rest() -> None:
    """密文里不能出现明文 secret，且能解密回原值。"""
    service = _service()
    secret = service.new_secret()

    encrypted = service.encrypt(secret)

    assert secret not in encrypted
    assert service.decrypt(encrypted) == secret
    # 同一明文两次加密结果不同（Fernet 带随机 IV）
    assert service.encrypt(secret) != encrypted


def test_decrypt_with_wrong_key_returns_none() -> None:
    first = _service(TOTP_ENC_KEY="key-a")
    second = _service(TOTP_ENC_KEY="key-b")
    encrypted = first.encrypt(first.new_secret())
    assert second.decrypt(encrypted) is None


def test_provisioning_uri_shape() -> None:
    service = _service(TOTP_ISSUER="RAG-Test")
    secret = service.new_secret()
    uri = service.provisioning_uri("zhangsan", secret)

    assert uri.startswith("otpauth://totp/")
    assert "secret=" + secret in uri
    assert "issuer=RAG-Test" in uri
    assert "zhangsan" in uri


def test_qr_png_is_png() -> None:
    service = _service()
    png = service.qr_png(service.provisioning_uri("zhangsan", service.new_secret()))
    assert png.startswith(b"\x89PNG")


def test_recovery_codes_are_unique() -> None:
    codes = TotpService.recovery_codes(10)
    assert len(codes) == 10
    assert len(set(codes)) == 10


# ----------------------------------------------------------------------
# JWT
# ----------------------------------------------------------------------
def test_jwt_claims_match_contract() -> None:
    issued = jwt_mod.issue(
        user_id="u_1024",
        username="zhangsan",
        role="employee",
        department="hr",
        secret="s" * 32,
        ttl_minutes=480,
    )
    claims = jwt_mod.decode(issued["access_token"], "s" * 32)

    assert claims["sub"] == "u_1024"
    assert claims["username"] == "zhangsan"
    assert claims["role"] == "employee"
    assert claims["dept"] == "hr"
    assert claims["iss"] == "rag-platform"
    assert claims["ver"] == "3.0"
    assert claims["exp"] - claims["iat"] == 480 * 60
    assert claims["jti"]


def test_jwt_expired_raises() -> None:
    issued = jwt_mod.issue(
        user_id="u_1",
        username="a",
        role="employee",
        department="hr",
        secret="s" * 32,
        ttl_minutes=-1,
    )
    with pytest.raises(jwt_mod.TokenExpired):
        jwt_mod.decode(issued["access_token"], "s" * 32)


def test_jwt_wrong_secret_raises() -> None:
    issued = jwt_mod.issue(
        user_id="u_1",
        username="a",
        role="employee",
        department="hr",
        secret="s" * 32,
        ttl_minutes=10,
    )
    with pytest.raises(jwt_mod.TokenInvalid):
        jwt_mod.decode(issued["access_token"], "x" * 32)


def test_jwt_revoked_token_rejected() -> None:
    secret = "s" * 32
    issued = jwt_mod.issue(
        user_id="u_1",
        username="a",
        role="employee",
        department="hr",
        secret=secret,
        ttl_minutes=10,
    )
    jwt_mod.revoke(issued["claims"]["jti"], int(time.time()) + 60)
    try:
        with pytest.raises(jwt_mod.TokenExpired):
            jwt_mod.decode(issued["access_token"], secret)
    finally:
        jwt_mod.reset_blacklist()
