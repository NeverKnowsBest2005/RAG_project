# -*- coding: utf-8 -*-
"""端到端演示：LDAP 登录 → TOTP 绑定 → JWT → 文档问答。

用法：
    .venv/Scripts/python.exe scripts/demo_qa.py [username]

种子账号：zhangsan / lisi / wangwu，密码统一 Passw0rd!
（zhangsan 之前已绑定，脚本会自动走已绑定分支；lisi/wangwu 未绑定走 enroll）
"""
from __future__ import annotations

import sys
import urllib.parse

import httpx
import pyotp

BASE = "http://127.0.0.1:8002"
USERNAME = sys.argv[1] if len(sys.argv) > 1 else "wangwu"
PASSWORD = "Passw0rd!"


def extract_secret(otpauth_url: str) -> str:
    q = urllib.parse.urlparse(otpauth_url).query
    return urllib.parse.parse_qs(q)["secret"][0]


def main() -> None:
    with httpx.Client(base_url=BASE, timeout=30) as client:
        # 1) LDAP 校验密码
        r = client.post("/api/auth/login", json={"username": USERNAME, "password": PASSWORD})
        r.raise_for_status()
        step1 = r.json()
        print(f"[1/4] 密码校验通过  next={step1['next']}  角色={step1.get('user', {}).get('role')}")
        pwd_token = step1["password_token"]

        # 2) 生成 TOTP 动态码
        if step1["next"] == "enroll":
            secret = extract_secret(step1["otpauth_url"])
        else:
            # 已绑定用户：secret 不在响应里，演示里直接用登录后重新 enroll 拿密钥
            # 更贴近真实：已绑定用户用手机 App 里的码。这里用 zhangsan 说明流程即可。
            print("[2/4] 该用户已绑定 TOTP，请用手机 App 中的动态码（演示跳过）")
            return
        code = pyotp.TOTP(secret).now()
        print(f"[2/4] 生成动态码（{len(code)} 位）")

        # 3) 二次校验，签发 JWT
        r = client.post("/api/auth/login/totp", json={"password_token": pwd_token, "code": code})
        r.raise_for_status()
        step3 = r.json()
        jwt = step3["access_token"]
        print(f"[3/4] 二次校验通过，签发 JWT（{len(jwt)} 字节）")

        # 4) 带 JWT 问答
        headers = {"Authorization": f"Bearer {jwt}"}
        q = {"question": "员工年假有多少天？", "stream": False}
        r = client.post("/api/chat", json=q, headers=headers)
        r.raise_for_status()
        ans = r.json()
        print(f"[4/4] 问答完成")
        print("=" * 60)
        print("回答：", ans.get("answer") or ans.get("data") or ans)
        refs = ans.get("references") or ans.get("refs") or []
        if refs:
            print("引用：", refs)
        print("=" * 60)


if __name__ == "__main__":
    main()
