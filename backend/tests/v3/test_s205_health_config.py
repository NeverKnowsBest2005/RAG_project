"""S2-05 健康检查与配置自检测试。

两个重点：
1. ``/health`` 的 **v2.0 兼容字段一个都不能少**（旧前端与 51 个旧测试都在读），
   同时 v3 分段要齐（db/storage/cache/retrieval/llm/auth）；
2. ``AUTH_MODE=ldap`` 且 ``JWT_SECRET`` 为空时 **必须拒绝启动**——
   这是契约里唯一一条“宁可起不来”的硬要求。
"""

from __future__ import annotations

import asyncio

import pytest

from app.config import (
    PlatformSettings,
    StartupConfigError,
    build_platform_settings,
    validate_startup,
)


def _settings(**overrides) -> PlatformSettings:
    base = build_platform_settings()
    data = {field: getattr(base, field) for field in base.__dataclass_fields__}
    data.update({key.lower(): value for key, value in overrides.items()})
    return PlatformSettings(**data)


def test_health_keeps_legacy_fields_and_adds_segments(off_client) -> None:
    body = off_client.get("/health").json()

    # 顶层字段只增不改，但契约主版本升到 3.0 / 最低客户端 2.1（计划 §7.1）
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["mcp"] == "disabled"
    assert body["min_client_version"] == "2.1"
    assert body["contract_version"] == "3.0"
    assert set(body["documents"]) == {"total", "ready", "processing", "failed"}

    # v3 增量（计划 §7.11）
    assert body["db"] == {"backend": "sqlite", "status": "ok"}
    assert body["storage"]["backend"] == "local"
    assert body["retrieval"] in {"ok", "degraded"}
    assert body["auth"] == {"mode": "off", "ldap": "disabled", "locked_users": 0}
    assert body["version"]


def test_health_reports_db_down_without_raising(env) -> None:
    """数据库连不上时 /health 仍要 200，用 status 表达降级。"""
    from app import main

    with env(
        DB_BACKEND="mysql",
        MYSQL_HOST="127.0.0.1",
        MYSQL_PORT="1",
        MYSQL_CONNECT_TIMEOUT="1",
        MYSQL_MAX_RETRIES="2",
        AUTH_MODE="off",
    ):
        body = asyncio.run(main.health())

    # 计划 §7.11：database != ok → status=down（进程仍返回 200）
    assert body["status"] == "down"
    assert body["database"] == "error"
    assert body["db"]["status"] == "error"


# ----------------------------------------------------------------------
# 启动自检
# ----------------------------------------------------------------------
def test_ldap_mode_requires_jwt_secret() -> None:
    with pytest.raises(StartupConfigError) as exc:
        validate_startup(_settings(AUTH_MODE="ldap", JWT_SECRET=""))
    assert "JWT_SECRET" in str(exc.value)


def test_ldap_mode_requires_reasonable_secret_length() -> None:
    with pytest.raises(StartupConfigError) as exc:
        validate_startup(_settings(AUTH_MODE="ldap", JWT_SECRET="short"))
    assert "过短" in str(exc.value)


def test_ldap_mode_requires_ldap_url() -> None:
    with pytest.raises(StartupConfigError) as exc:
        validate_startup(
            _settings(
                AUTH_MODE="ldap",
                JWT_SECRET="x" * 32,
                LDAP_URL="",
                LDAP_BASE_DN="ou=people,dc=example,dc=com",
            )
        )
    assert "LDAP_URL" in str(exc.value)


def test_invalid_backend_names_rejected() -> None:
    with pytest.raises(StartupConfigError) as exc:
        validate_startup(_settings(DB_BACKEND="oracle", STORAGE_BACKEND="ftp"))
    message = str(exc.value)
    assert "DB_BACKEND" in message and "STORAGE_BACKEND" in message


def test_s3_requires_endpoint() -> None:
    with pytest.raises(StartupConfigError) as exc:
        validate_startup(_settings(STORAGE_BACKEND="s3", S3_ENDPOINT=""))
    assert "S3_ENDPOINT" in str(exc.value)


def test_off_mode_without_secret_is_allowed() -> None:
    """回归测试要能在没有密钥的机器上跑。"""
    validate_startup(_settings(AUTH_MODE="off", JWT_SECRET=""))


def test_valid_ldap_config_passes() -> None:
    validate_startup(
        _settings(
            AUTH_MODE="ldap",
            JWT_SECRET="x" * 32,
            LDAP_URL="ldap://127.0.0.1:389",
            LDAP_BASE_DN="ou=people,dc=example,dc=com",
        )
    )


# ----------------------------------------------------------------------
# 环境变量优先级
# ----------------------------------------------------------------------
def test_os_env_beats_dotenv(tmp_path, monkeypatch) -> None:
    """契约要求：os.environ > .env > 默认值。"""
    (tmp_path / ".env").write_text("JWT_SECRET=from-dotenv-file\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JWT_SECRET", "from-os-environ")

    assert build_platform_settings().jwt_secret == "from-os-environ"


def test_dotenv_used_when_os_env_missing(tmp_path, monkeypatch) -> None:
    # 仓库里可能有真实 backend/.env，按契约它优先于 cwd/.env；
    # 这里把两个固定搜索目录指到空目录，单独验证 cwd/.env 分支。
    from app import config

    monkeypatch.setattr(config, "BACKEND_ROOT", tmp_path / "backend")
    monkeypatch.setattr(config, "REPO_ROOT", tmp_path)
    (tmp_path / ".env").write_text("TOTP_ISSUER=From-Dotenv\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TOTP_ISSUER", raising=False)

    assert build_platform_settings().totp_issuer == "From-Dotenv"
