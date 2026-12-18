"""S2-06 LDAP 客户端测试（需要 OpenLDAP 容器，连不上自动 skip）。

用 ``deploy/ldap/seed.ldif`` 里的三个真实用户，验证四件事：
1. 密码对不对（错误密码返回 ``None``，不是抛异常）；
2. ``memberOf`` 缺失时能否通过反向查询拿到组（教学镜像默认没开 overlay）；
3. 角色映射是否符合契约（admin / editor / employee）；
4. LDAP 连不上必须抛 503，而不是静默放行。
"""

from __future__ import annotations

import pytest

from app.auth.errors import AUTH_LDAP_UNAVAILABLE, AuthError
from app.auth.ldap_client import LdapAuthenticator, stable_user_id

# 本模块所有用例都需要 ldap_env 提供的 LDAP_URL / BASE_DN / 角色映射
pytestmark = pytest.mark.usefixtures("ldap_env")


def test_authenticate_employee() -> None:
    user = LdapAuthenticator().authenticate("zhangsan", "Passw0rd!")

    assert user is not None
    assert user.username == "zhangsan"
    assert user.display_name == "张三"
    assert user.department == "hr"
    assert user.role == "employee"
    assert user.user_id == stable_user_id("zhangsan")
    assert any("rag-users" in group for group in user.groups)


def test_wrong_password_returns_none() -> None:
    assert LdapAuthenticator().authenticate("zhangsan", "wrong-password") is None


def test_unknown_user_returns_none() -> None:
    assert LdapAuthenticator().authenticate("nobody", "Passw0rd!") is None


def test_empty_credentials_rejected_without_ldap_call() -> None:
    assert LdapAuthenticator().authenticate("", "") is None


def test_admin_group_mapping() -> None:
    user = LdapAuthenticator().authenticate("wangwu", "Passw0rd!")
    assert user is not None
    assert user.role == "admin"
    assert user.department == "it"


def test_role_map_mapping() -> None:
    """LDAP_ROLE_MAP={"cn=rag-editor":"editor"} 必须命中 lisi。"""
    user = LdapAuthenticator().authenticate("lisi", "Passw0rd!")
    assert user is not None
    assert user.role == "editor"


def test_username_with_ldap_metacharacters_is_escaped() -> None:
    """``)(uid=*`` 这类注入串必须被当成普通用户名，不能扩大搜索范围。"""
    assert LdapAuthenticator().authenticate("zhangsan)(uid=*", "Passw0rd!") is None


def test_role_for_prefers_admin_then_map_then_employee() -> None:
    auth = LdapAuthenticator()
    assert auth.role_for(["cn=rag-admins,ou=groups,dc=example,dc=com"]) == "admin"
    assert auth.role_for(["cn=rag-kb-admin,ou=groups,dc=example,dc=com"]) == "kb_admin"
    assert auth.role_for(["cn=rag-editor,ou=groups,dc=example,dc=com"]) == "editor"
    assert auth.role_for(["cn=rag-users,ou=groups,dc=example,dc=com"]) == "employee"
    assert auth.role_for([]) == "employee"


def test_unavailable_ldap_raises_503(env) -> None:
    """连不上目录服务时必须是 503，不允许回退本地账号。"""
    with env(
        AUTH_MODE="ldap",
        JWT_SECRET="x" * 32,
        LDAP_URL="ldap://127.0.0.1:1",
        LDAP_BASE_DN="ou=people,dc=example,dc=com",
        LDAP_BIND_DN="cn=admin,dc=example,dc=com",
        LDAP_BIND_PASSWORD="admin",
        LDAP_TIMEOUT="1",
    ):
        with pytest.raises(AuthError) as exc:
            LdapAuthenticator().authenticate("zhangsan", "Passw0rd!")

    assert exc.value.status_code == 503
    assert exc.value.code == AUTH_LDAP_UNAVAILABLE


def test_float_timeout_is_coerced_to_int(env) -> None:
    """回归：ldap3 2.9.1 + Python 3.12 收到 float 超时会抛
    ``struct.error: required argument is not an integer``。

    这个 bug 只在容器里出现（宿主 Python 3.13 不复现），所以必须有一条
    “把 LDAP_TIMEOUT 写成小数”的用例钉住它。
    """
    with env(LDAP_TIMEOUT="2.5"):
        auth = LdapAuthenticator()
        assert isinstance(auth.timeout, int)
        assert auth.authenticate("zhangsan", "Passw0rd!") is not None


def test_health_ok() -> None:
    assert LdapAuthenticator().health() == "ok"


def test_stable_user_id_is_deterministic() -> None:
    assert stable_user_id("zhangsan") == stable_user_id("zhangsan")
    assert stable_user_id("zhangsan") != stable_user_id("lisi")
    assert stable_user_id("zhangsan").startswith("u_")
