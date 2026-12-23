"""S5-07 权限矩阵验收：12 条越权/未认证用例 + 2 条正向用例。

只需要 Python 依赖即可运行（SQLite + 本地对象存储 + 测试 JWT），不依赖 LDAP 容器；
LDAP/TOTP 真实登录链路由 backend/tests/v3/test_s208_auth_api.py 覆盖，这里用 JWT
直接签发不同角色，验证路由依赖和部门/用户归属判定。

矩阵口径：
- 未认证：401 AUTH_REQUIRED
- 角色不足 / 跨部门上传 / 访问他人偏好：403 AUTH_FORBIDDEN
- 跨部门文档读取、删除、重索引：404 DOC_NOT_FOUND（契约 §7.4 防枚举，不返回 403）
- AUTH_MODE=off：不校验 Bearer，X-User-Id 视为 admin（由 test_s208 覆盖）
"""

from __future__ import annotations

import os
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

JWT_SECRET = "unit-test-permission-secret-0123456789"
TOTP_KEY = "bTYKxQ0k9TBu51J3LabbK7ik-bx1NqAY1AP-N29hcg0="
_ENV_OVERRIDES = {
    "DB_BACKEND": "sqlite",
    "STORAGE_BACKEND": "local",
    "AUTH_MODE": "ldap",
    "JWT_SECRET": JWT_SECRET,
    "TOTP_ENC_KEY": TOTP_KEY,
    "ACCESS_TOKEN_TTL_MIN": "60",
    "LDAP_URL": "ldap://127.0.0.1:3890",
    "LDAP_BASE_DN": "ou=people,dc=example,dc=com",
    "LDAP_BIND_TEMPLATE": "uid={username},{base_dn}",
    "LDAP_BIND_DN": "cn=admin,dc=example,dc=com",
    "LDAP_BIND_PASSWORD": "admin",
    "LDAP_ADMIN_GROUP": "cn=rag-admins",
    "FORCE_MOCK": "true",
    "LLM_API_KEY": "",
    "RETRIEVAL_BACKEND": "local",
    "MCP_FALLBACK_LOCAL": "0",
}

_jwt_mod: Any | None = None


@pytest.fixture(scope="module")
def client():
    """在 fixture 内设置并恢复环境，避免污染同一 pytest 进程里的其他测试。"""
    global _jwt_mod
    saved = {key: os.environ.get(key) for key in _ENV_OVERRIDES}
    saved_data_dir = os.environ.get("APP_DATA_DIR")
    data_dir = tempfile.mkdtemp(prefix="rag-permissions-")
    os.environ.update(_ENV_OVERRIDES)
    os.environ["APP_DATA_DIR"] = data_dir

    from app.auth import jwt as jwt_mod
    from app.config import get_platform_settings, get_settings, get_upload_settings
    from app.main import app

    caches = (get_platform_settings, get_settings, get_upload_settings)
    for cache in caches:
        cache.cache_clear()
    _jwt_mod = jwt_mod
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        _jwt_mod = None
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        if saved_data_dir is None:
            os.environ.pop("APP_DATA_DIR", None)
        else:
            os.environ["APP_DATA_DIR"] = saved_data_dir
        for cache in caches:
            cache.cache_clear()


def _token(role: str, user_id: str, department: str = "hr") -> dict[str, str]:
    assert _jwt_mod is not None, "client fixture 必须先初始化测试环境"
    issued = _jwt_mod.issue(
        user_id=user_id,
        username=user_id,
        role=role,
        department=department,
        secret=JWT_SECRET,
        ttl_minutes=60,
    )
    return {"Authorization": f"Bearer {issued['access_token']}"}


def _admin() -> dict[str, str]:
    return _token("admin", "u_perm_admin", "it")


def _editor() -> dict[str, str]:
    return _token("editor", "u_perm_editor", "hr")


def _employee() -> dict[str, str]:
    return _token("employee", "u_perm_employee", "hr")


def _upload(client: TestClient, headers: dict[str, str], department: str | None = None, name: str = "权限测试.md") -> str:
    data = {"department": department} if department else None
    unique = uuid.uuid4().hex
    response = client.post(
        "/api/documents",
        files={
            "file": (
                name,
                f"# permission test {unique}\n\nannual leave policy {unique}.".encode("utf-8"),
                "text/markdown",
            )
        },
        data=data,
        headers=headers,
    )
    assert response.status_code == 202, response.text
    return response.json()["doc_id"]


# ---------------------------------------------------------------------------
# 401：未认证 / 无效凭证
# ---------------------------------------------------------------------------
def test_01_missing_bearer_401(client) -> None:
    response = client.get("/api/documents")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_REQUIRED"
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_02_invalid_token_401(client) -> None:
    response = client.get("/api/documents", headers={"Authorization": "Bearer not-a-jwt"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_REQUIRED"


def test_03_auth_me_requires_bearer_401(client) -> None:
    response = client.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_REQUIRED"


def test_04_sessions_requires_bearer_401(client) -> None:
    response = client.get("/api/sessions")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_REQUIRED"


# ---------------------------------------------------------------------------
# 403：角色不足 / 部门越权 / 访问他人偏好
# ---------------------------------------------------------------------------
def test_05_employee_cannot_upload_403(client) -> None:
    response = client.post(
        "/api/documents",
        files={"file": ("employee.md", b"# employee\n\nnot allowed.", "text/markdown")},
        headers=_employee(),
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "AUTH_FORBIDDEN"


def test_06_employee_cannot_delete_document_403(client) -> None:
    doc_id = _upload(client, _admin(), name="delete-target.md")
    response = client.delete(f"/api/documents/{doc_id}", headers=_employee())
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "AUTH_FORBIDDEN"


def test_07_employee_cannot_reindex_document_403(client) -> None:
    doc_id = _upload(client, _admin(), name="reindex-target.md")
    response = client.post(f"/api/documents/{doc_id}/reindex", headers=_employee())
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "AUTH_FORBIDDEN"


def test_08_editor_cannot_upload_other_department_403(client) -> None:
    response = client.post(
        "/api/documents",
        files={"file": ("cross.md", b"# cross dept\n\nnot allowed.", "text/markdown")},
        data={"department": "it"},
        headers=_editor(),
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "AUTH_FORBIDDEN"


def test_09_employee_cannot_get_other_preference_403(client) -> None:
    response = client.get("/api/users/u_other/preferences", headers=_employee())
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "AUTH_FORBIDDEN"


def test_10_employee_cannot_put_other_preference_403(client) -> None:
    response = client.put(
        "/api/users/u_other/preferences/answer_style",
        json={"value": "concise"},
        headers=_employee(),
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "AUTH_FORBIDDEN"


def test_11_employee_cannot_delete_other_preference_403(client) -> None:
    response = client.delete(
        "/api/users/u_other/preferences/answer_style", headers=_employee()
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "AUTH_FORBIDDEN"


def test_12_employee_cannot_read_other_memory_settings_403(client) -> None:
    response = client.get("/api/users/u_other/memory-settings", headers=_employee())
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "AUTH_FORBIDDEN"


# ---------------------------------------------------------------------------
# 补充：跨部门文档按契约返回 404；管理员全量管理
# ---------------------------------------------------------------------------
def test_13_cross_department_document_is_404_not_403(client) -> None:
    doc_id = _upload(client, _admin(), department="it", name="it-only.md")
    response = client.get(f"/api/documents/{doc_id}", headers=_employee())
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "DOC_NOT_FOUND"


def test_14_admin_can_upload_any_department_and_see_it(client) -> None:
    doc_id = _upload(client, _admin(), department="it", name="admin-it.md")
    response = client.get(f"/api/documents/{doc_id}", headers=_admin())
    assert response.status_code == 200
    assert response.json()["department"] == "it"
