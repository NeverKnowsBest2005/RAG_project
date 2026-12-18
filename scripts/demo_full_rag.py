# -*- coding: utf-8 -*-
"""完整 RAG 链路演示：已绑定用户登录 → 上传文档 → 入库 → 检索问答。

覆盖：LDAP 认证、TOTP（解密已绑定 secret 模拟手机 App 码）、JWT、MinIO 落盘、
MySQL 元数据、后台分块向量化、检索增强问答。

用法：
    .venv/Scripts/python.exe scripts/demo_full_rag.py
"""
from __future__ import annotations

import base64
import hashlib
import time
import urllib.parse

import httpx
import pymysql
import pyotp
from cryptography.fernet import Fernet

BASE = "http://127.0.0.1:8002"
USERNAME = "wangwu"          # 已绑定 TOTP 的 admin
PASSWORD = "Passw0rd!"

# 与容器环境一致（本地 demo 密钥）
TOTP_ENC_KEY = "change-me-totp-encryption-key"

MYSQL = dict(host="127.0.0.1", port=3310, user="rag", password="ragpass", database="rag")


def fernet() -> Fernet:
    digest = hashlib.sha256(TOTP_ENC_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def decrypt_secret(username: str) -> str:
    conn = pymysql.connect(**MYSQL, cursorclass=pymysql.cursors.DictCursor)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT totp_secret_enc FROM users WHERE username=%s", (username,)
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return fernet().decrypt(row["totp_secret_enc"].encode()).decode()


def main() -> None:
    with httpx.Client(base_url=BASE, timeout=60) as client:
        # 1) LDAP 密码校验（已绑定用户 → next=totp）
        r = client.post("/api/auth/login", json={"username": USERNAME, "password": PASSWORD})
        r.raise_for_status()
        step1 = r.json()
        print(f"[1/5] LDAP 密码校验通过  next={step1['next']}  user={USERNAME}")

        # 2) 解密已绑定 secret，模拟手机 App 生成动态码
        secret = decrypt_secret(USERNAME)
        code = pyotp.TOTP(secret).now()
        print(f"[2/5] 生成 TOTP 动态码（模拟手机 App）")

        # 3) 二次校验 → JWT
        r = client.post(
            "/api/auth/login/totp",
            json={"password_token": step1["password_token"], "code": code},
        )
        r.raise_for_status()
        jwt = r.json()["access_token"]
        print(f"[3/5] 二次校验通过，签发 JWT")
        headers = {"Authorization": f"Bearer {jwt}"}

        # 4) 上传真实制度文档 → 入库
        doc = (
            "# 员工年假与考勤制度\n\n"
            "## 年假\n"
            "员工入职满一年，每年享有 10 天带薪年假；工作满五年，年假增至 15 天。\n\n"
            "## 加班调休\n"
            "法定节假日加班，按 3 倍工资或同等时长调休补偿。\n"
        ).encode()
        r = client.post(
            "/api/documents",
            files={"file": ("员工年假与考勤制度.md", doc, "text/markdown")},
            headers=headers,
        )
        r.raise_for_status()
        doc_id = r.json()["doc_id"]
        print(f"[4/5] 文档上传成功  doc_id={doc_id}，等待后台入库…")

        deadline = time.time() + 30
        while time.time() < deadline:
            detail = client.get(f"/api/documents/{doc_id}", headers=headers).json()
            if detail.get("status") in {"ready", "failed"}:
                break
            time.sleep(0.3)
        print(f"      入库完成  status={detail.get('status')}  chunks={detail.get('chunk_count')}")

        # 5) 检索问答（两个问题对比）
        questions = [
            "员工年假有多少天？",        # 语义化问法 → hash 检索得分低，被 min_score 拒答
            "入职满一年带薪年假有几天？",  # 贴近原文问法 → 命中并带引用
        ]
        for i, question in enumerate(questions, 1):
            q = {"question": question, "stream": False}
            r = client.post("/api/chat", json=q, headers=headers)
            r.raise_for_status()
            ans = r.json()
            print(f"[5/5-{i}] 检索问答完成")
            print("=" * 64)
            print("问题：", question)
            print("回答：", ans.get("answer"))
            refs = ans.get("references") or ans.get("refs") or []
            if refs:
                print(f"引用（{len(refs)} 条）：")
                for ref in refs[:3]:
                    print("  -", (ref.get("text") or ref.get("content") or str(ref))[:80])
            print("=" * 64)


if __name__ == "__main__":
    main()
