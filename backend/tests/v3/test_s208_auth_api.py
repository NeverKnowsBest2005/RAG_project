"""S2-08 认证路由与依赖测试（需要 LDAP 容器）。

这组用例按“用户真正会走的路径”串起来，而不是逐个函数打桩：

    login（密码）→ next=enroll → 扫码 → login/totp（动态码）→ JWT → /me
                                              ↓
                                    重放 / 错码 / 锁定 / 越权

``AUTH_MODE=off`` 的降级行为单独一组，保证旧前端与旧测试不被卡住。
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pyotp

PASSWORD = "Passw0rd!"


def _secret_from_uri(uri: str) -> str:
    return parse_qs(urlparse(uri).query)["secret"][0]


def _enroll(client, username: str = "zhangsan") -> tuple[dict, str]:
    """走完首次登录（含绑定），返回 (响应体, TOTP secret)。"""
    first = client.post(
        "/api/auth/login", json={"username": username, "password": PASSWORD}
    )
    body = first.json()
    assert body["next"] == "enroll", body
    secret = _secret_from_uri(body["otpauth_url"])

    done = client.post(
        "/api/auth/login/totp",
        json={
            "password_token": body["password_token"],
            "code": pyotp.TOTP(secret).now(),
        },
    )
    assert done.status_code == 200, done.text
    return done.json(), secret


def _login(client, secret: str, username: str = "zhangsan"):
    first = client.post(
        "/api/auth/login", json={"username": username, "password": PASSWORD}
    )
    body = first.json()
    assert body["next"] == "totp", body
    return client.post(
        "/api/auth/login/totp",
        json={
            "password_token": body["password_token"],
            "code": pyotp.TOTP(secret).now(),
        },
    )


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ----------------------------------------------------------------------
# AUTH_MODE=off
# ----------------------------------------------------------------------
def test_off_mode_returns_virtual_admin(off_client) -> None:
    me = off_client.get("/api/auth/me", headers={"X-User-Id": "alice"}).json()["user"]
    assert me["user_id"] == "alice"
    assert me["role"] == "admin"

    # 文档接口不需要 Bearer，与 v2.0 完全一致
    assert off_client.get("/api/documents").status_code == 200


# ----------------------------------------------------------------------
# AUTH_MODE=ldap
# ----------------------------------------------------------------------
def test_missing_bearer_is_401(api_client) -> None:
    response = api_client.get("/api/documents")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_REQUIRED"
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_wrong_password_returns_401_with_denied(api_client) -> None:
    response = api_client.post(
        "/api/auth/login", json={"username": "zhangsan", "password": "nope"}
    )

    assert response.status_code == 401
    body = response.json()["error"]
    assert body["code"] == "AUTH_BAD_CREDENTIALS"
    assert body["next"] == "denied"


def test_first_login_requires_enrollment(api_client) -> None:
    response = api_client.post(
        "/api/auth/login", json={"username": "zhangsan", "password": PASSWORD}
    )
    body = response.json()

    assert response.status_code == 200
    assert body["next"] == "enroll"
    assert body["otpauth_url"].startswith("otpauth://totp/")
    assert body["password_token"].startswith("tkt_")
    assert body["expires_in"] == 300


def test_full_login_flow_issues_token_and_me(api_client) -> None:
    done, secret = _enroll(api_client)

    assert done["next"] == "done"
    assert done["user"]["username"] == "zhangsan"
    assert done["user"]["role"] == "employee"
    assert done["user"]["totp_enabled"] is True
    assert len(done["recovery_codes"]) == 10

    me = api_client.get("/api/auth/me", headers=_bearer(done["access_token"]))
    assert me.status_code == 200
    assert me.json()["user"]["user_id"] == done["user"]["user_id"]
    assert me.json()["user"]["department"] == "hr"


def test_totp_code_cannot_be_replayed(api_client) -> None:
    """同一个 30 秒窗口的码用两次：第二次必须 401 AUTH_TOTP_REPLAY。

    注意不能用“注册时那个码”来测：注册到第二次登录之间可能已经跨窗口，
    那样测的是“下一个窗口的码能不能用”，不是重放。
    """
    _, secret = _enroll(api_client)
    code = pyotp.TOTP(secret).now()

    first = api_client.post(
        "/api/auth/login", json={"username": "zhangsan", "password": PASSWORD}
    ).json()
    assert api_client.post(
        "/api/auth/login/totp",
        json={"password_token": first["password_token"], "code": code},
    ).status_code == 200

    second = api_client.post(
        "/api/auth/login", json={"username": "zhangsan", "password": PASSWORD}
    ).json()
    replay = api_client.post(
        "/api/auth/login/totp",
        json={"password_token": second["password_token"], "code": code},
    )

    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "AUTH_TOTP_REPLAY"


def test_wrong_totp_locks_account_after_max_fails(api_client) -> None:
    """TOTP_MAX_FAILS=3：第 3 次错误直接 429。"""
    _enroll(api_client)

    statuses: list[int] = []
    for _ in range(3):
        first = api_client.post(
            "/api/auth/login", json={"username": "zhangsan", "password": PASSWORD}
        ).json()
        response = api_client.post(
            "/api/auth/login/totp",
            json={"password_token": first["password_token"], "code": "000000"},
        )
        statuses.append(response.status_code)

    assert statuses[:2] == [401, 401]
    assert statuses[2] == 429
    assert response.json()["error"]["code"] == "AUTH_LOCKED"
    assert response.json()["error"]["retry_after"] > 0


def test_employee_cannot_delete_document(api_client) -> None:
    done, _ = _enroll(api_client, "zhangsan")

    response = api_client.delete(
        "/api/documents/doc_whatever", headers=_bearer(done["access_token"])
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "AUTH_FORBIDDEN"


def test_editor_can_delete_document(api_client) -> None:
    done, _ = _enroll(api_client, "lisi")
    assert done["user"]["role"] == "editor"
    headers = _bearer(done["access_token"])

    created = api_client.post(
        "/api/documents",
        files={"file": ("制度.md", b"# t\n\nline2", "text/markdown")},
        headers=headers,
    )
    assert created.status_code == 202
    doc_id = created.json()["doc_id"]

    deleted = api_client.delete(f"/api/documents/{doc_id}", headers=headers)
    assert deleted.status_code == 202
    assert deleted.json()["status"] == "deleted"


def test_admin_role_passes_any_guard(api_client) -> None:
    done, _ = _enroll(api_client, "wangwu")
    assert done["user"]["role"] == "admin"

    response = api_client.delete(
        "/api/documents/doc_missing", headers=_bearer(done["access_token"])
    )
    # 角色过了，才轮到“文档不存在”
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "DOC_NOT_FOUND"


def test_logout_revokes_token(api_client) -> None:
    done, _ = _enroll(api_client)
    headers = _bearer(done["access_token"])

    assert api_client.post("/api/auth/logout", headers=headers).status_code == 200
    after = api_client.get("/api/auth/me", headers=headers)

    assert after.status_code == 401
    assert after.json()["error"]["code"] == "AUTH_TOKEN_EXPIRED"


def test_password_token_is_single_use(api_client) -> None:
    first = api_client.post(
        "/api/auth/login", json={"username": "zhangsan", "password": PASSWORD}
    ).json()
    secret = _secret_from_uri(first["otpauth_url"])
    payload = {
        "password_token": first["password_token"],
        "code": pyotp.TOTP(secret).now(),
    }

    assert api_client.post("/api/auth/login/totp", json=payload).status_code == 200
    second = api_client.post("/api/auth/login/totp", json=payload)

    assert second.status_code == 401
    assert second.json()["error"]["code"] == "AUTH_REQUIRED"
