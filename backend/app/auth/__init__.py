"""认证层（S2-06/07/08）。

模块划分：
- ``ldap_client``：目录服务，只负责“这个人是谁、属于哪些组”；
- ``totp``：动态码与 secret 加密；
- ``jwt``：访问令牌签发/校验/吊销；
- ``store``：users / auth_events 两张表的读写（SQL 只有这一处）；
- ``deps``：FastAPI 依赖，``AUTH_MODE=off`` 时返回虚拟 admin；
- ``router``：``/api/auth/*`` 契约实现。
"""

from .errors import AuthError, register_auth_handlers

__all__ = ["AuthError", "register_auth_handlers"]
