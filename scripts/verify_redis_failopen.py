"""S5-06：验证 Redis 会话黑名单与停 Redis 时的 fail-open。

流程：
1. Redis 在线：LDAP+TOTP 登录 wangwu -> logout -> 旧 JWT 401，Redis 中存在 jti 黑名单键；
2. 停止 rag-redis：/health 的 cache/整体状态变为 degraded；
3. Redis 离线时重新登录 wangwu 成功（fail-open），logout 后旧 JWT 仍 401；
4. finally 启动 rag-redis 并等待 /health 恢复 ok。

依赖：httpx、pyotp、pymysql、redis、docker CLI；默认演示栈参数。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from argparse import Namespace
from pathlib import Path

import httpx
import jwt

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_container import Ctx, _login  # noqa: E402

BACKEND = "http://127.0.0.1:8002"


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


def _health() -> dict:
    with httpx.Client(base_url=BACKEND, trust_env=False, timeout=15) as http:
        r = http.get("/health")
        r.raise_for_status()
        return r.json()


def _wait_health(predicate, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    last: dict = {}
    while time.time() < deadline:
        try:
            last = _health()
            if predicate(last):
                return last
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1)
    return last


def main() -> int:
    global BACKEND
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend-url", default=BACKEND)
    parser.add_argument("--redis-container", default="rag-redis")
    args = parser.parse_args()
    BACKEND = args.backend_url.rstrip("/")
    results: list[tuple[str, bool, str]] = []

    def report(name: str, ok: bool, detail: str) -> bool:
        results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name} — {detail}")
        return ok

    http = httpx.Client(
        base_url=BACKEND,
        headers={"User-Agent": "rag-redis-failopen-verify/3.0"},
        trust_env=False,
        timeout=30,
    )
    login_args = Namespace(
        mysql_host="127.0.0.1",
        mysql_port=3310,
        mysql_user="rag",
        mysql_password="ragpass",
        mysql_database="rag",
        redis_url="redis://127.0.0.1:6379/0",
    )
    ctx = Ctx(args=login_args, http=http)
    redis_stopped = False
    try:
        h = _health()
        cache = h.get("cache") or {}
        report(
            "01 Redis 在线且 /health 正常",
            h.get("status") == "ok" and cache.get("backend") == "redis" and cache.get("status") == "ok",
            f"status={h.get('status')} cache={cache}",
        )

        headers = _login(ctx, "wangwu", "Passw0rd!")
        me = http.get("/api/auth/me", headers=headers)
        token = headers["Authorization"].split(" ", 1)[1]
        jti = str(jwt.decode(token, options={"verify_signature": False}).get("jti"))
        out = http.post("/api/auth/logout", headers=headers)
        after = http.get("/api/auth/me", headers=headers)
        exists = _run(["docker", "exec", args.redis_container, "redis-cli", "exists", f"rag:auth:revoked:{jti}"])
        report(
            "02 会话黑名单：logout 后旧 JWT 被拒且写入 Redis",
            me.status_code == 200
            and out.status_code == 200
            and after.status_code == 401
            and exists.returncode == 0
            and exists.stdout.strip() == "1",
            f"me={me.status_code} logout={out.status_code} after={after.status_code} redis.exists={exists.stdout.strip()}",
        )

        stop = _run(["docker", "stop", args.redis_container])
        redis_stopped = stop.returncode == 0
        h = _wait_health(lambda b: (b.get("cache") or {}).get("status") == "degraded")
        cache = h.get("cache") or {}
        report(
            "03 停 Redis 后 /health 标记 degraded",
            h.get("status") == "degraded" and cache.get("status") == "degraded" and cache.get("backend") == "redis",
            f"status={h.get('status')} cache={cache}",
        )

        headers2 = _login(ctx, "wangwu", "Passw0rd!")
        me2 = http.get("/api/auth/me", headers=headers2)
        out2 = http.post("/api/auth/logout", headers=headers2)
        after2 = http.get("/api/auth/me", headers=headers2)
        report(
            "04 Redis 离线时登录/登出 fail-open（进程内兜底）",
            me2.status_code == 200 and out2.status_code == 200 and after2.status_code == 401,
            f"login /me={me2.status_code} logout={out2.status_code} after={after2.status_code}",
        )
    finally:
        http.close()
        if redis_stopped:
            _run(["docker", "start", args.redis_container])
        h = _wait_health(
            lambda b: b.get("status") == "ok" and (b.get("cache") or {}).get("status") == "ok",
            timeout=40,
        )
        cache = h.get("cache") or {}
        print(
            f"[{'PASS' if h.get('status') == 'ok' and cache.get('status') == 'ok' else 'FAIL'}] "
            f"05 Redis 重启后 /health 恢复 — status={h.get('status')} cache={cache}"
        )
        results.append(
            ("05 Redis 重启后 /health 恢复", h.get("status") == "ok" and cache.get("status") == "ok", f"cache={cache}")
        )

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n合计：{passed}/{len(results)} PASS")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
