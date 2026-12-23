"""v3（成员二）测试公共设施。

三类外部依赖，统一策略：**能连就跑，连不上就 skip**。
这样“只装了 Python 的人”也能跑完单元测试，验收机器上则跑全量。

| 依赖 | 默认地址 | 覆盖方式 |
|---|---|---|
| MySQL | 127.0.0.1:3310 | ``RAG_TEST_MYSQL_PORT`` |
| MinIO | 127.0.0.1:9100 | ``RAG_TEST_MINIO_PORT`` |
| LDAP  | 127.0.0.1:3890 | ``RAG_TEST_LDAP_PORT`` |

每个测试函数用独立的 ``APP_DATA_DIR``（tmp_path），所以 SQLite 侧天然隔离；
MySQL 侧用独立库 ``rag_test``，每次 fixture 前清表。
"""

from __future__ import annotations

import os
import socket
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_ROOT.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

MYSQL_PORT = int(os.getenv("RAG_TEST_MYSQL_PORT", "3310"))
MINIO_PORT = int(os.getenv("RAG_TEST_MINIO_PORT", "9100"))
LDAP_PORT = int(os.getenv("RAG_TEST_LDAP_PORT", "3890"))

MYSQL_ROOT_PASSWORD = os.getenv("RAG_TEST_MYSQL_ROOT_PASSWORD", "rootpass")
MYSQL_APP_USER = os.getenv("RAG_TEST_MYSQL_USER", "rag")
MYSQL_APP_PASSWORD = os.getenv("RAG_TEST_MYSQL_PASSWORD", "ragpass")
MYSQL_TEST_DB = os.getenv("RAG_TEST_MYSQL_DB", "rag_test")

S3_ACCESS_KEY = os.getenv("RAG_TEST_S3_ACCESS_KEY", "ragadmin")
S3_SECRET_KEY = os.getenv("RAG_TEST_S3_SECRET_KEY", "ragsecret")

LDAP_ADMIN_DN = "cn=admin,dc=example,dc=com"
LDAP_ADMIN_PASSWORD = "admin"
LDAP_BASE_DN = "ou=people,dc=example,dc=com"

JWT_SECRET = "unit-test-secret-0123456789abcdef"
TOTP_ENC_KEY = "unit-test-totp-key"


def port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.4) -> bool:
    with socket.socket() as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


@contextmanager
def platform_env(**values: object):
    """临时改环境变量并清掉配置缓存，退出时还原。

    配置是 ``lru_cache`` 单例，只改 ``os.environ`` 不清缓存等于没改。
    """
    from app.config import get_platform_settings, get_settings, get_upload_settings

    saved = {key: os.environ.get(key) for key in values}
    os.environ.update({key: str(value) for key, value in values.items()})
    for clearer in (get_platform_settings, get_settings, get_upload_settings):
        clearer.cache_clear()
    try:
        from app import cache as cache_mod

        cache_mod.reset_cache_state()
    except Exception:  # pragma: no cover - 仅测试环境兜底
        pass
    try:
        yield
    finally:
        for key, previous in saved.items():
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous
        for clearer in (get_platform_settings, get_settings, get_upload_settings):
            clearer.cache_clear()
        try:
            from app import cache as cache_mod

            cache_mod.reset_cache_state()
        except Exception:  # pragma: no cover
            pass


@pytest.fixture()
def env():
    """把 ``platform_env`` 暴露成 fixture，测试里直接 ``env(KEY=value)``。"""
    return platform_env


# ----------------------------------------------------------------------
# MySQL
# ----------------------------------------------------------------------
@pytest.fixture(scope="session")
def mysql_dsn() -> dict[str, object]:
    if not port_open(MYSQL_PORT):
        pytest.skip(
            f"MySQL 未启动（127.0.0.1:{MYSQL_PORT}）。启动命令见 docs/成员二-验收与测试说明.md"
        )
    import pymysql

    conn = pymysql.connect(
        host="127.0.0.1",
        port=MYSQL_PORT,
        user="root",
        password=MYSQL_ROOT_PASSWORD,
        autocommit=True,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{MYSQL_TEST_DB}`")
            cur.execute(
                f"CREATE DATABASE `{MYSQL_TEST_DB}` CHARACTER SET utf8mb4 "
                "COLLATE utf8mb4_0900_ai_ci"
            )
            cur.execute(
                f"GRANT ALL ON `{MYSQL_TEST_DB}`.* TO '{MYSQL_APP_USER}'@'%'"
            )
    finally:
        conn.close()
    return {
        "host": "127.0.0.1",
        "port": MYSQL_PORT,
        "user": MYSQL_APP_USER,
        "password": MYSQL_APP_PASSWORD,
        "database": MYSQL_TEST_DB,
    }


@pytest.fixture()
def mysql_env(mysql_dsn: dict[str, object]):
    """切到 MySQL 后端，返回 db_mysql 模块；进入前清空所有表。"""
    with platform_env(
        DB_BACKEND="mysql",
        MYSQL_HOST=mysql_dsn["host"],
        MYSQL_PORT=mysql_dsn["port"],
        MYSQL_USER=mysql_dsn["user"],
        MYSQL_PASSWORD=mysql_dsn["password"],
        MYSQL_DATABASE=mysql_dsn["database"],
        MYSQL_MAX_RETRIES="2",
    ):
        from app import db_mysql

        db_mysql.init_db()
        with db_mysql.connect() as conn:
            for table in (
                "schema_meta",
                "documents",
                "document_versions",
                "ingest_jobs",
                "sessions",
                "messages",
                "preferences",
                "session_memories",
                "memory_settings",
                "users",
                "auth_events",
                "skill_loads",
                "npc_interactions",
                "npc_gaps",
            ):
                conn.execute(f"DELETE FROM `{table}`")
        yield db_mysql


# ----------------------------------------------------------------------
# MinIO
# ----------------------------------------------------------------------
@pytest.fixture()
def s3_env(tmp_path):
    if not port_open(MINIO_PORT):
        pytest.skip(f"MinIO 未启动（127.0.0.1:{MINIO_PORT}）")

    import uuid

    bucket = f"rag-test-{uuid.uuid4().hex[:8]}"
    with platform_env(
        STORAGE_BACKEND="s3",
        S3_ENDPOINT=f"http://127.0.0.1:{MINIO_PORT}",
        S3_ACCESS_KEY=S3_ACCESS_KEY,
        S3_SECRET_KEY=S3_SECRET_KEY,
        S3_BUCKET=bucket,
        S3_REGION="us-east-1",
        S3_SECURE="false",
        APP_DATA_DIR=str(tmp_path / "data"),
    ):
        from app.object_store import reset_storage_cache

        reset_storage_cache()
        yield bucket


# ----------------------------------------------------------------------
# LDAP
# ----------------------------------------------------------------------
@pytest.fixture(scope="session")
def ldap_ready() -> None:
    if not port_open(LDAP_PORT):
        pytest.skip(f"LDAP 未启动（127.0.0.1:{LDAP_PORT}）")


@pytest.fixture()
def ldap_env(tmp_path, ldap_ready):
    with platform_env(
        DB_BACKEND="sqlite",
        APP_DATA_DIR=str(tmp_path / "data"),
        AUTH_MODE="ldap",
        JWT_SECRET=JWT_SECRET,
        TOTP_ENC_KEY=TOTP_ENC_KEY,
        ACCESS_TOKEN_TTL_MIN="60",
        LDAP_URL=f"ldap://127.0.0.1:{LDAP_PORT}",
        LDAP_BASE_DN=LDAP_BASE_DN,
        LDAP_BIND_TEMPLATE="uid={username},{base_dn}",
        LDAP_BIND_DN=LDAP_ADMIN_DN,
        LDAP_BIND_PASSWORD=LDAP_ADMIN_PASSWORD,
        LDAP_ADMIN_GROUP="cn=rag-admins",
        LDAP_ROLE_MAP='{"cn=rag-kb-admin,ou=groups,dc=example,dc=com":"kb_admin","cn=rag-editor,ou=groups,dc=example,dc=com":"editor"}',
        LDAP_TIMEOUT="3",
        TOTP_ISSUER="RAG-Platform-Test",
        TOTP_MAX_FAILS="3",
        TOTP_LOCK_MIN="15",
    ):
        yield


@pytest.fixture()
def api_client(ldap_env):
    """认证开启状态下的 TestClient（lifespan 会跑启动自检）。"""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        yield client


@pytest.fixture()
def off_client(tmp_path):
    """AUTH_MODE=off：验证旧行为不被破坏。"""
    from fastapi.testclient import TestClient

    from app.main import app

    with platform_env(
        DB_BACKEND="sqlite",
        APP_DATA_DIR=str(tmp_path / "data"),
        AUTH_MODE="off",
        JWT_SECRET="",
    ):
        with TestClient(app) as client:
            yield client
