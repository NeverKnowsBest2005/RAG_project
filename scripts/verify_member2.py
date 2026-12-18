"""成员二交付的一键验收脚本（容器模式）。

跑之前确保三个容器与后端容器都在：

    docker run -d --name rag-mysql -p 3310:3306 ...
    docker run -d --name rag-minio -p 9100:9000 ...
    docker run -d --name rag-ldap  -p 3890:389 ...
    docker run -d --name rag-backend-full -p 8002:8000 \
        --env-file deploy/env/backend.env rag-backend:3.0

（先把 deploy/env/backend.env.example 复制为 backend.env，替换 change-me 占位符，
并按容器全栈场景设置 DB_BACKEND=mysql / STORAGE_BACKEND=s3 / AUTH_MODE=ldap。）

然后：

    .venv/Scripts/python.exe scripts/verify_member2.py --base-url http://127.0.0.1:8002

输出是逐条 PASS/FAIL，最后给出退出码，可直接截图进实验报告。
"""

from __future__ import annotations

import argparse
import io
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pyotp

REPO_ROOT = Path(__file__).resolve().parents[1]

PASS = "PASS"
FAIL = "FAIL"
_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    _results.append((name, ok, detail))
    print(f"[{PASS if ok else FAIL}] {name}" + (f"  {detail}" if detail else ""))
    return ok


def login(client: httpx.Client, username: str, password: str) -> tuple[str, dict]:
    """两步登录；未绑定用户自动走 enroll。返回 (token, user)。"""
    first = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    body = first.json()
    if body.get("next") == "enroll":
        secret = parse_qs(urlparse(body["otpauth_url"]).query)["secret"][0]
        check(
            f"首次登录返回 enroll（{username}）",
            bool(body.get("otpauth_url")),
            "otpauth URL 已下发",
        )
    else:
        raise SystemExit(
            f"{username} 已绑定动态码，本脚本只演示首次绑定；"
            "如需重跑，请清空 users 表的 totp_secret_enc/totp_enabled"
        )

    done = client.post(
        "/api/auth/login/totp",
        json={
            "password_token": body["password_token"],
            "code": pyotp.TOTP(secret).now(),
        },
    )
    payload = done.json()
    check(
        f"动态码校验并签发 JWT（{username}）",
        done.status_code == 200 and payload.get("next") == "done",
        f"role={payload.get('user', {}).get('role')}",
    )
    return payload["access_token"], payload.get("user", {})


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8002")
    parser.add_argument("--username", default="lisi")
    parser.add_argument("--password", default="Passw0rd!")
    parser.add_argument("--employee-username", default="zhangsan")
    args = parser.parse_args()

    with httpx.Client(base_url=args.base_url, timeout=30) as client:
        # 1. 健康检查分段
        health = client.get("/health").json()
        check(
            "GET /health 200 且健康",
            health.get("status") == "ok",
            health.get("status", ""),
        )
        for segment in ("db", "storage", "auth"):
            block = health.get(segment, {})
            if segment == "auth":
                ok = block.get("mode") == "ldap" and block.get("ldap") == "ok"
                detail = f"{block.get('mode')}/{block.get('ldap')}"
            else:
                ok = block.get("status") == "ok"
                detail = f"{block.get('backend')}/{block.get('status')}"
            check(f"/health.{segment} 可用", ok, detail)
        check(
            "/health 顶层版本升至 v3.0",
            health.get("contract_version") == "3.0"
            and health.get("min_client_version") == "2.1"
            and "documents" in health,
            f"{health.get('contract_version')}/{health.get('min_client_version')}",
        )

        # 2. 未带 token 必须 401
        unauthorized = client.get("/api/documents")
        check(
            "未带 Bearer 访问文档接口 → 401",
            unauthorized.status_code == 401
            and unauthorized.json()["error"]["code"] == "AUTH_REQUIRED",
            str(unauthorized.status_code),
        )

        # 3. 两步登录
        token, user = login(client, args.username, args.password)
        headers = {"Authorization": f"Bearer {token}"}

        me = client.get("/api/auth/me", headers=headers)
        check(
            "GET /api/auth/me 返回同构 user",
            me.status_code == 200 and me.json()["user"]["username"] == args.username,
            me.json().get("user", {}).get("role", ""),
        )

        # 4. 上传 → 入库 → 读原文（走 MinIO）
        content = "# 差旅制度\n\n住宿标准：一线城市 600 元/晚。\n".encode()
        created = client.post(
            "/api/documents",
            files={"file": ("差旅制度.md", content, "text/markdown")},
            headers=headers,
        )
        check(
            "上传文档 → 202",
            created.status_code == 202,
            created.json().get("doc_id", ""),
        )
        doc_id = created.json()["doc_id"]

        deadline = time.time() + 20
        status = ""
        while time.time() < deadline:
            detail = client.get(f"/api/documents/{doc_id}", headers=headers).json()
            status = detail.get("status", "")
            if status in {"ready", "failed"}:
                break
            time.sleep(0.2)
        check(
            "后台入库完成（解析→分块→向量化）",
            status == "ready",
            f"chunk_count={detail.get('chunk_count')}",
        )

        text = client.get(f"/api/documents/{doc_id}/content", headers=headers).json()
        check("读取原文（backend 代理）", "住宿标准" in text.get("text", ""))

        # 5. 越权：employee 不能上传/删除
        employee_token, _employee = login(
            client, args.employee_username, args.password
        )
        employee_headers = {"Authorization": f"Bearer {employee_token}"}
        forbidden_upload = client.post(
            "/api/documents",
            files={"file": ("越权.md", b"# x\n", "text/markdown")},
            headers=employee_headers,
        )
        check(
            "employee 上传文档 → 403",
            forbidden_upload.status_code == 403
            and forbidden_upload.json()["error"]["code"] == "AUTH_FORBIDDEN",
            str(forbidden_upload.status_code),
        )
        forbidden = client.delete(
            f"/api/documents/{doc_id}", headers=employee_headers
        )
        check(
            "employee 删除文档 → 403",
            forbidden.status_code == 403
            and forbidden.json()["error"]["code"] == "AUTH_FORBIDDEN",
            str(forbidden.status_code),
        )

    # 6. 存储与数据库落点（可选，需要本机有 boto3/pymysql）
    try:
        import boto3
        import pymysql

        s3 = boto3.client(
            "s3",
            endpoint_url="http://127.0.0.1:9100",
            aws_access_key_id="ragadmin",
            aws_secret_access_key="ragsecret",
            region_name="us-east-1",
        )
        keys = [
            item["Key"]
            for item in s3.list_objects_v2(Bucket="rag-documents", Prefix=doc_id).get(
                "Contents", []
            )
        ]
        check("原文件落在 MinIO bucket", keys == [f"{doc_id}/original.md"], str(keys))
    except Exception as exc:  # noqa: BLE001
        check("原文件落在 MinIO bucket", False, f"{type(exc).__name__}: {exc}")

    try:
        conn = pymysql.connect(
            host="127.0.0.1",
            port=3310,
            user="rag",
            password="ragpass",
            database="rag",
            cursorclass=pymysql.cursors.DictCursor,
        )
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM documents")
            docs = cur.fetchone()["c"]
            cur.execute("SELECT COUNT(*) AS c FROM auth_events")
            events = cur.fetchone()["c"]
        conn.close()
        check("元数据落在 MySQL", docs >= 1, f"documents={docs}")
        check("认证事件写入审计表", events >= 1, f"auth_events={events}")
    except Exception as exc:  # noqa: BLE001
        check("元数据落在 MySQL", False, f"{type(exc).__name__}: {exc}")

    failed = [item for item in _results if not item[1]]
    print(f"\n共 {len(_results)} 项，通过 {len(_results) - len(failed)} 项，失败 {len(failed)} 项")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
