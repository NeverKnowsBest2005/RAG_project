"""LDAP 客户端（S2-06）。

只做三件事：验证密码、取属性、按 ``memberOf`` 映射角色。
不做“LDAP 挂了就用本地账号”的降级——契约 §7.3 明确要求 503
``AUTH_LDAP_UNAVAILABLE``，静默回退会让“认证失败”在验收时看不出来。
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from urllib.parse import urlparse

from ldap3 import NONE, Connection, Server
from ldap3.core.exceptions import LDAPException, LDAPSocketOpenError
from ldap3.utils.conv import escape_filter_chars
from ldap3.utils.dn import escape_rdn

from ..config import PlatformSettings, get_platform_settings
from .errors import AUTH_LDAP_UNAVAILABLE, AuthError

logger = logging.getLogger(__name__)

DEFAULT_ADMIN_GROUP = "cn=rag-admins"
ROLE_ADMIN = "admin"
ROLE_EMPLOYEE = "employee"


@dataclass(frozen=True)
class DirectoryUser:
    """目录里的用户快照。``user_id`` 必须稳定，JWT 的 sub 依赖它。"""

    user_id: str
    username: str
    display_name: str
    role: str
    department: str
    groups: list[str] = field(default_factory=list)
    dn: str = ""


def stable_user_id(username: str) -> str:
    return "u_" + hashlib.sha1(username.encode("utf-8")).hexdigest()[:8]


def parse_ldap_url(url: str) -> tuple[str, int, bool]:
    parsed = urlparse(url if "://" in url else f"ldap://{url}")
    host = parsed.hostname or ""
    secure = parsed.scheme == "ldaps"
    port = parsed.port or (636 if secure else 389)
    return host, port, secure


class LdapAuthenticator:
    def __init__(self, settings: PlatformSettings | None = None) -> None:
        self.settings = settings or get_platform_settings()
        self.host, self.port, self.secure = parse_ldap_url(self.settings.ldap_url)
        # ldap3 2.9.1 在 Python 3.12 上收到 float 超时会抛
        # struct.error: required argument is not an integer（容器里才暴露）。
        # LDAP_TIMEOUT 单位是秒，取整即可。
        self.timeout = max(1, int(round(self.settings.ldap_timeout)))

    # ------------------------------------------------------------------
    # 连接
    # ------------------------------------------------------------------
    def _server(self) -> Server:
        return Server(
            self.host,
            port=self.port,
            use_ssl=self.secure,
            get_info=NONE,
            connect_timeout=self.timeout,
        )

    def _connection(self, user: str | None = None, password: str | None = None) -> Connection:
        return Connection(
            self._server(),
            user=user,
            password=password,
            receive_timeout=self.timeout,
            auto_bind=False,
            read_only=True,
        )

    def _bind_dn(self, username: str) -> str:
        template = self.settings.ldap_bind_template
        return template.format(
            username=escape_rdn(username), base_dn=self.settings.ldap_base_dn
        )

    def _service_connection(self) -> Connection:
        if self.settings.ldap_bind_dn:
            conn = self._connection(
                self.settings.ldap_bind_dn, self.settings.ldap_bind_password
            )
            try:
                if not conn.bind():
                    raise AuthError(
                        503,
                        AUTH_LDAP_UNAVAILABLE,
                        "认证服务配置异常（服务账号绑定失败），请联系管理员",
                    )
            except LDAPSocketOpenError as exc:
                raise AuthError(
                    503, AUTH_LDAP_UNAVAILABLE, "认证服务暂不可用，请联系管理员"
                ) from exc
            return conn
        # 没配服务账号时用匿名连接读属性；很多教学目录允许匿名读。
        conn = self._connection()
        try:
            conn.open()
        except LDAPSocketOpenError as exc:
            raise AuthError(
                503, AUTH_LDAP_UNAVAILABLE, "认证服务暂不可用，请联系管理员"
            ) from exc
        return conn

    # ------------------------------------------------------------------
    # 对外
    # ------------------------------------------------------------------
    def authenticate(self, username: str, password: str) -> DirectoryUser | None:
        """密码正确返回用户快照，密码错误返回 ``None``。

        ``None`` 与异常的区分是契约要求：401 ``AUTH_BAD_CREDENTIALS``
        和 503 ``AUTH_LDAP_UNAVAILABLE`` 对前端是两种完全不同的处置。
        """
        if not username or not password:
            return None

        conn = self._connection(self._bind_dn(username), password)
        try:
            if not conn.bind():
                return None
        except LDAPSocketOpenError as exc:
            raise AuthError(
                503, AUTH_LDAP_UNAVAILABLE, "认证服务暂不可用，请联系管理员"
            ) from exc
        except LDAPException as exc:  # 协议层异常按不可用处理
            logger.warning("LDAP 绑定异常：%s", exc)
            raise AuthError(
                503, AUTH_LDAP_UNAVAILABLE, "认证服务暂不可用，请联系管理员"
            ) from exc
        finally:
            try:
                conn.unbind()
            except Exception:  # noqa: BLE001 - 关闭失败不影响结果
                pass

        return self._lookup(username)

    def _lookup(self, username: str) -> DirectoryUser:
        conn = self._service_connection()
        try:
            search_filter = f"(uid={escape_filter_chars(username)})"
            found = conn.search(
                search_base=self.settings.ldap_base_dn,
                search_filter=search_filter,
                attributes=["cn", "displayName", "uid", "department", "departmentNumber", "ou", "memberOf"],
                size_limit=2,
            )
            if not found or not conn.entries:
                # 密码对了但目录里查不到：按未授权处理，不编造角色。
                raise AuthError(401, "AUTH_BAD_CREDENTIALS", "用户名或密码错误")
            attributes = conn.entries[0].entry_attributes_as_dict
            groups = [str(item) for item in (attributes.get("memberOf") or [])]
            if not groups:
                # 没开 memberOf overlay 的目录很常见（教学用的 OpenLDAP 默认就没有）。
                # 退化成反向查询：哪些组把这个人列成了 member。
                groups = self._groups_by_member(conn, self._bind_dn(username))
        except LDAPSocketOpenError as exc:
            raise AuthError(
                503, AUTH_LDAP_UNAVAILABLE, "认证服务暂不可用，请联系管理员"
            ) from exc
        except LDAPException as exc:
            logger.warning("LDAP 查询异常：%s", exc)
            raise AuthError(
                503, AUTH_LDAP_UNAVAILABLE, "认证服务暂不可用，请联系管理员"
            ) from exc
        finally:
            try:
                conn.unbind()
            except Exception:  # noqa: BLE001
                pass

        def first(name: str) -> str:
            value = attributes.get(name) or [""]
            if isinstance(value, list):
                return str(value[0]) if value else ""
            return str(value)

        department = first("department") or first("departmentNumber") or first("ou") or "public"
        display_name = first("displayName") or first("cn") or username

        return DirectoryUser(
            user_id=stable_user_id(username),
            username=username,
            display_name=display_name,
            role=self.role_for(groups),
            department=department,
            groups=groups,
            dn=self._bind_dn(username),
        )

    def _search_root(self) -> str:
        """从 ``ou=people,dc=example,dc=com`` 推出 ``dc=example,dc=com``。

        组通常在 ``ou=groups`` 下，不在用户搜索基点里；不往上退一层，
        反向查询永远查不到组。
        """
        parts = [part.strip() for part in self.settings.ldap_base_dn.split(",")]
        for index, part in enumerate(parts):
            if part.lower().startswith("dc="):
                return ",".join(parts[index:])
        return self.settings.ldap_base_dn

    def _groups_by_member(self, conn: Connection, user_dn: str) -> list[str]:
        try:
            conn.search(
                search_base=self._search_root(),
                search_filter=f"(member={escape_filter_chars(user_dn)})",
                attributes=["cn"],
                size_limit=32,
            )
        except LDAPException as exc:  # 反向查询失败不影响登录，只是没有角色
            logger.warning("LDAP 组反查失败：%s", exc)
            return []
        # 返回完整 DN：角色映射既可能配 ``cn=rag-editor``，也可能配整条 DN，
        # role_for 会同时比较完整 DN 与首个 RDN。
        return [str(entry.entry_dn) for entry in conn.entries]

    def role_for(self, groups: list[str]) -> str:
        """自上而下首个命中生效（契约 §7.3）。

        比较时同时看完整 DN 和首个 RDN：``memberOf`` 给的是完整 DN，
        反向查询给的是条目 DN，配置里写短名（``cn=rag-editor``）也能命中。
        """
        keys: set[str] = set()
        for group in groups:
            lowered = group.strip().lower()
            if not lowered:
                continue
            keys.add(lowered)
            keys.add(lowered.split(",", 1)[0])

        admin_group = (self.settings.ldap_admin_group or DEFAULT_ADMIN_GROUP).lower()
        if any(key.startswith(admin_group) for key in keys):
            return ROLE_ADMIN
        for group_dn, role in self.settings.ldap_role_map.items():
            if group_dn.strip().lower() in keys:
                return role
        return ROLE_EMPLOYEE

    def health(self) -> str:
        try:
            conn = self._service_connection()
            try:
                conn.search(
                    search_base=self.settings.ldap_base_dn,
                    search_filter="(objectClass=*)",
                    attributes=[],
                    size_limit=1,
                )
            finally:
                conn.unbind()
            return "ok"
        except Exception as exc:  # noqa: BLE001 - 健康检查不抛
            logger.warning("LDAP 健康检查失败：%s", exc)
            return "unavailable"
