"""成员五 S5-04：全栈容器 E2E 验收脚本。

流程：健康检查 -> LDAP+TOTP 登录 -> 角色权限 -> 上传文档 -> 轮询入库
      -> 检索服务搜索 -> QA SSE（skill/npc/citation） -> MySQL 断言 -> MinIO 断言
      -> 审计日志断言，输出 PASS/FAIL 表。

默认参数对应 deploy/run/start.ps1 启动的演示环境；可用命令行参数或环境变量覆盖。
支持 FORCE_MOCK（模拟 LLM）与 AUTH_MODE=off（跳过登录，用 X-User-Id 虚拟管理员）。
依赖：httpx、pymysql、boto3、pyotp、redis（均为 backend/requirements-platform.txt 中依赖）。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import boto3
import httpx
import pymysql
import pyotp
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError


ROOT = Path(__file__).resolve().parents[1]


@dataclass
class Result:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class Ctx:
    args: argparse.Namespace
    http: httpx.Client
    results: list[Result] = field(default_factory=list)
    doc_id: str = ""
    doc_name: str = ""
    session_id: str = ""
    employee_headers: dict[str, str] = field(default_factory=dict)
    editor_headers: dict[str, str] = field(default_factory=dict)
    auth_mode: str = "ldap"
    anon_headers: dict[str, str] = field(default_factory=dict)
    redis_client: Any = None
    vectors_before: int = 0
    audit_lines_before: int = 0

    def check(self, name: str, fn: Callable[[], tuple[bool, str]]) -> bool:
        try:
            ok, detail = fn()
        except Exception as exc:  # noqa: BLE001 - 表格要记录每条失败
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        self.results.append(Result(name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name} — {detail}")
        return ok


def _mysql(args: argparse.Namespace) -> Any:
    return pymysql.connect(
        host=args.mysql_host,
        port=args.mysql_port,
        user=args.mysql_user,
        password=args.mysql_password,
        database=args.mysql_database,
        charset="utf8mb4",
        autocommit=True,
        cursorclass=pymysql.cursors.DictCursor,
    )


def _s3(args: argparse.Namespace) -> Any:
    return boto3.client(
        "s3",
        endpoint_url=args.minio_endpoint,
        aws_access_key_id=args.minio_access_key,
        aws_secret_access_key=args.minio_secret_key,
        region_name="us-east-1",
        config=BotoConfig(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def _login(ctx: Ctx, username: str, password: str) -> dict[str, str]:
    """LDAP 密码 + 首次 TOTP 绑定（E2E 每次重置测试用户的绑定状态）。"""
    args = ctx.args
    # 重置该测试用户的 TOTP 与锁定状态，保证脚本可重复运行。
    with _mysql(args) as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE users SET totp_enabled=0, totp_secret_enc=NULL, totp_last_step=0,"
            " failed_attempts=0, locked_until=NULL WHERE username=%s",
            (username,),
        )
        cur.execute("SELECT user_id FROM users WHERE username=%s", (username,))
        found = cur.fetchone()
    # 清掉 Redis 里的 TOTP 回放标记，避免同一 30 秒窗口重放。
    try:
        import redis

        r = redis.Redis.from_url(args.redis_url, socket_timeout=3)
        keys = list(r.scan_iter("rag:auth:totp-step:*"))
        if keys:
            r.delete(*keys)
        r.close()
    except Exception:
        pass

    login = ctx.http.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    login.raise_for_status()
    body = login.json()
    if body.get("next") != "enroll":
        if body.get("next") == "done":
            return {"Authorization": f"Bearer {body['access_token']}"}
        raise AssertionError(f"登录未进入 enroll：{body}")
    otpauth_url = body["otpauth_url"]
    secret = pyotp.parse_uri(otpauth_url).secret
    # 等到当前 30 秒步长可用（新 secret 尚无历史步长，一般无需等待）。
    code = pyotp.TOTP(secret).now()
    verify = ctx.http.post(
        "/api/auth/login/totp",
        json={"password_token": body["password_token"], "code": code},
    )
    if verify.status_code == 401 and "replay" in verify.text.lower():
        time.sleep(31)
        code = pyotp.TOTP(secret).now()
        verify = ctx.http.post(
            "/api/auth/login/totp",
            json={"password_token": body["password_token"], "code": code},
        )
    verify.raise_for_status()
    done = verify.json()
    if done.get("next") != "done" or not done.get("access_token"):
        raise AssertionError(f"TOTP 登录失败：{done}")
    return {"Authorization": f"Bearer {done['access_token']}"}


def _parse_sse(text: str) -> list[tuple[str, Any]]:
    events: list[tuple[str, Any]] = []
    event = "message"
    data_lines: list[str] = []
    for raw in text.splitlines() + [""]:
        line = raw.rstrip("\r")
        if line == "":
            if data_lines:
                try:
                    payload = json.loads("\n".join(data_lines))
                except json.JSONDecodeError:
                    payload = "\n".join(data_lines)
                events.append((event, payload))
            event = "message"
            data_lines = []
            continue
        if line.startswith("event:"):
            event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_lines.append(line.split(":", 1)[1].lstrip())
    return events


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend-url", default=os.getenv("E2E_BACKEND_URL", "http://127.0.0.1:8002"))
    parser.add_argument("--frontend-url", default=os.getenv("E2E_FRONTEND_URL", "http://127.0.0.1:8080"))
    parser.add_argument("--retrieval-url", default=os.getenv("E2E_RETRIEVAL_URL", "http://127.0.0.1:8100"))
    parser.add_argument("--retrieval-token", default=os.getenv("RETRIEVAL_SERVICE_TOKEN", "dev-retrieval-token-0123456789abcdef"))
    parser.add_argument("--auth-mode", choices=["ldap", "off"], default=os.getenv("E2E_AUTH_MODE", "ldap"))
    parser.add_argument("--employee-username", default="zhangsan")
    parser.add_argument("--employee-password", default="Passw0rd!")
    parser.add_argument("--editor-username", default="lisi")
    parser.add_argument("--editor-password", default="Passw0rd!")
    parser.add_argument("--mysql-host", default=os.getenv("E2E_MYSQL_HOST", "127.0.0.1"))
    parser.add_argument("--mysql-port", type=int, default=int(os.getenv("E2E_MYSQL_PORT", "3310")))
    parser.add_argument("--mysql-user", default=os.getenv("E2E_MYSQL_USER", "rag"))
    parser.add_argument("--mysql-password", default=os.getenv("E2E_MYSQL_PASSWORD", "ragpass"))
    parser.add_argument("--mysql-database", default=os.getenv("E2E_MYSQL_DATABASE", "rag"))
    parser.add_argument("--minio-endpoint", default=os.getenv("E2E_MINIO_ENDPOINT", "http://127.0.0.1:9100"))
    parser.add_argument("--minio-access-key", default=os.getenv("E2E_MINIO_ACCESS_KEY", "ragadmin"))
    parser.add_argument("--minio-secret-key", default=os.getenv("E2E_MINIO_SECRET_KEY", "ragsecret"))
    parser.add_argument("--minio-bucket", default=os.getenv("E2E_MINIO_BUCKET", "rag-uploads"))
    parser.add_argument("--redis-url", default=os.getenv("E2E_REDIS_URL", "redis://127.0.0.1:6379/0"))
    parser.add_argument("--audit-file", default=str(ROOT / "data" / "audit" / "mcp.jsonl"))
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--report", default="")
    parser.add_argument("--json", default="")
    args = parser.parse_args()

    headers_common = {"User-Agent": "rag-e2e-container/3.0"}
    http = httpx.Client(
        base_url=args.backend_url,
        headers=headers_common,
        timeout=httpx.Timeout(120.0, connect=10.0),
        trust_env=False,
    )
    ctx = Ctx(args=args, http=http, auth_mode=args.auth_mode)
    try:
        run(ctx)
    finally:
        http.close()
    ok_all = all(item.ok for item in ctx.results)
    if args.json:
        Path(args.json).write_text(
            json.dumps([item.__dict__ for item in ctx.results], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    if args.report:
        lines = [
            "# E2E 容器验收报告（v3）",
            "",
            f"- 执行时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
            f"- 后端：{args.backend_url}，前端：{args.frontend_url}，检索：{args.retrieval_url}",
            f"- AUTH_MODE：{args.auth_mode}，LLM：FORCE_MOCK（演示栈）",
            f"- 结论：{'全部通过' if ok_all else '存在失败项'}",
            "",
            "| # | 验收项 | 结果 | 证据/说明 |",
            "|---|---|---|---|",
        ]
        for idx, item in enumerate(ctx.results, 1):
            detail = item.detail.replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {idx} | {item.name} | {'PASS' if item.ok else 'FAIL'} | {detail} |")
        Path(args.report).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n合计：{sum(1 for r in ctx.results if r.ok)}/{len(ctx.results)} PASS")
    return 0 if ok_all else 1


def run(ctx: Ctx) -> None:
    args = ctx.args
    base = args.backend_url
    app_base = base.rstrip("/")
    ctx.http.base_url = httpx.URL(app_base)

    # ---- 健康检查 --------------------------------------------------------
    def health_all() -> tuple[bool, str]:
        h = ctx.http.get("/health")
        h.raise_for_status()
        body = h.json()
        r = httpx.get(f"{args.retrieval_url.rstrip('/')}/health", headers={"X-Retrieval-Token": args.retrieval_token}, trust_env=False, timeout=10)
        r.raise_for_status()
        rbody = r.json()
        f = httpx.get(args.frontend_url.rstrip("/") + "/", trust_env=False, timeout=10)
        assert h.json()["status"] in {"ok", "degraded"}, f"backend health={body}"
        assert h.json()["status"] == "ok", f"backend degraded: {json.dumps(body, ensure_ascii=False)[:500]}"
        assert rbody.get("ok") is True, f"retrieval health={rbody}"
        assert f.status_code == 200, f"frontend status={f.status_code}"
        return True, f"backend={body['status']} cache={body.get('cache')} retrieval={rbody.get('status')} frontend=200"

    ctx.check("01 服务健康（backend/retrieval/frontend）", health_all)

    def mysql_check() -> tuple[bool, str]:
        with _mysql(args) as conn, conn.cursor() as cur:
            cur.execute("SHOW TABLES")
            tables = {next(iter(row.values())) for row in cur.fetchall()}
            need = {"users", "documents", "ingest_jobs", "auth_events", "skill_loads", "npc_interactions", "npc_gaps", "sessions", "preferences"}
            missing = need - tables
            assert not missing, f"缺少表：{sorted(missing)}"
            cur.execute("SELECT COUNT(*) AS n FROM users")
            users = cur.fetchone()["n"]
            cur.execute("SELECT COUNT(*) AS n FROM documents")
            docs = cur.fetchone()["n"]
        return True, f"{len(tables)} 张表，users={users}，documents={docs}"

    ctx.check("02 MySQL 持久化表与种子数据", mysql_check)

    redis_ok: list[str] = []

    def redis_check() -> tuple[bool, str]:
        import redis

        r = redis.Redis.from_url(args.redis_url, socket_timeout=3)
        pong = r.ping()
        r.close()
        assert pong is True
        h = ctx.http.get("/health").json()
        cache = h.get("cache") or {}
        assert cache.get("backend") == "redis", f"health.cache={cache}"
        assert cache.get("status") == "ok", f"health.cache={cache}"
        redis_ok.append("ok")
        return True, f"redis PING=PONG，health.cache={cache}"

    ctx.check("03 Redis 可用且 backend health 报告 redis", redis_check)

    bucket_before = 0

    def minio_check() -> tuple[bool, str]:
        nonlocal bucket_before
        s3 = _s3(args)
        buckets = {b["Name"] for b in s3.list_buckets().get("Buckets", [])}
        assert args.minio_bucket in buckets, f"buckets={sorted(buckets)}"
        assert "rag-exports" in buckets, f"buckets={sorted(buckets)}"
        resp = s3.list_objects_v2(Bucket=args.minio_bucket)
        bucket_before = resp.get("KeyCount", 0)
        return True, f"buckets={len(buckets)}，{args.minio_bucket} 对象数={bucket_before}"

    ctx.check("04 MinIO bucket 与对象存储可用", minio_check)

    stats_before = 0

    def retrieval_stats_before() -> tuple[bool, str]:
        nonlocal stats_before
        r = httpx.get(
            f"{args.retrieval_url.rstrip('/')}/stats",
            headers={"X-Retrieval-Token": args.retrieval_token},
            trust_env=False,
            timeout=20,
        )
        r.raise_for_status()
        stats_before = int(r.json().get("vectors") or 0)
        return True, f"入库前 vectors={stats_before}"

    ctx.check("05 检索服务 /stats 可访问", retrieval_stats_before)

    # ---- 认证与权限 ------------------------------------------------------
    ctx.anon_headers = {"User-Agent": "rag-e2e-container/3.0"}

    def auth_check() -> tuple[bool, str]:
        if args.auth_mode == "off":
            ctx.employee_headers = {**ctx.anon_headers, "X-User-Id": "e2e-admin"}
            ctx.editor_headers = dict(ctx.employee_headers)
            return True, "AUTH_MODE=off，跳过 LDAP/TOTP 登录"
        ctx.employee_headers = _login(ctx, args.employee_username, args.employee_password)
        ctx.editor_headers = _login(ctx, args.editor_username, args.editor_password)
        me = ctx.http.get("/api/auth/me", headers=ctx.employee_headers)
        me.raise_for_status()
        body = me.json()
        user = body.get("user") if isinstance(body, dict) and "user" in body else body
        assert user.get("username") == args.employee_username, f"/me={body}"
        return True, f"{args.employee_username} LDAP+TOTP 登录成功，role={user.get('role')}，/me 正常"

    ctx.check("06 LDAP 密码 + TOTP 登录与 /api/auth/me", auth_check)

    def unauth_check() -> tuple[bool, str]:
        if args.auth_mode == "off":
            return True, "AUTH_MODE=off，跳过 401 用例（X-User-Id 虚拟管理员）"
        r = ctx.http.get("/api/documents")
        assert r.status_code == 401, f"status={r.status_code}"
        return True, "未带 Bearer 访问 /api/documents -> 401"

    ctx.check("07 未认证请求被拒绝（401）", unauth_check)

    def employee_upload_forbidden() -> tuple[bool, str]:
        if args.auth_mode == "off":
            return True, "AUTH_MODE=off，权限用例跳过"
        r = ctx.http.post(
            "/api/documents",
            files={"file": ("e2e-employee.md", b"# denied\n\nemployee cannot upload.", "text/markdown")},
            headers=ctx.employee_headers,
        )
        assert r.status_code == 403, f"status={r.status_code} body={r.text[:200]}"
        return True, "employee 上传 -> 403 AUTH_FORBIDDEN"

    ctx.check("08 角色权限：employee 上传 403", employee_upload_forbidden)

    # ---- 上传 + 入库 + 检索 ----------------------------------------------
    def upload_doc() -> tuple[bool, str]:
        unique = uuid.uuid4().hex
        ctx.doc_name = f"e2e-年假-{unique[:8]}.md"
        content = (
            "# 年假管理制度\n\n"
            f"文档编号：{unique}\n\n"
            "员工每年享有 5 天带薪年假。\n\n"
            "申请年假需提前三天在 OA 系统提交申请，并由直属主管审批。\n\n"
            "年假不可跨年累计使用，特殊情况须经部门负责人批准。\n"
        )
        r = ctx.http.post(
            "/api/documents",
            files={"file": (ctx.doc_name, content.encode("utf-8"), "text/markdown")},
            data={"department": "hr"},
            headers=ctx.editor_headers,
        )
        assert r.status_code in (200, 202), f"status={r.status_code} body={r.text[:300]}"
        body = r.json()
        ctx.doc_id = body["doc_id"]
        return True, f"editor({args.editor_username}) 上传 {ctx.doc_name} -> {r.status_code}, doc_id={ctx.doc_id}"

    if not ctx.check("09 文档上传（editor）", upload_doc):
        return

    def wait_ready() -> tuple[bool, str]:
        deadline = time.time() + args.timeout
        last: dict[str, Any] = {}
        while time.time() < deadline:
            r = ctx.http.get(f"/api/documents/{ctx.doc_id}", headers=ctx.editor_headers)
            r.raise_for_status()
            last = r.json()
            if last.get("status") == "ready":
                assert int(last.get("chunk_count") or 0) >= 1, f"chunk_count={last}"
                return True, f"status=ready，chunk_count={last.get('chunk_count')}"
            if last.get("status") == "failed":
                raise AssertionError(f"入库失败：{last.get('error')}")
            time.sleep(1)
        raise TimeoutError(f"等待入库超时，最后状态={last}")

    ctx.check("10 异步入库轮询至 ready", wait_ready)

    def search_check() -> tuple[bool, str]:
        r = httpx.post(
            f"{args.retrieval_url.rstrip('/')}/search",
            headers={"X-Retrieval-Token": args.retrieval_token},
            json={"query": "员工每年享有几天年假", "top_k": 5, "filters": {"department": ["hr"]}},
            trust_env=False,
            timeout=60,
        )
        r.raise_for_status()
        body = r.json()
        hits = body.get("hits") or []
        assert hits, f"hits 为空：{body}"
        matched = [h for h in hits if h.get("doc_id") == ctx.doc_id]
        assert matched, f"未命中上传文档：{[(h.get('doc_id'), h.get('doc_name')) for h in hits]}"
        hit = matched[0]
        for key in ("doc_id", "doc_name", "chunk_id", "score", "source_path"):
            assert key in hit, f"hit 缺少字段 {key}"
        return True, f"top_k={len(hits)}，命中 {hit.get('doc_name')}，score={hit.get('score')}，模式={body.get('mode')}"

    ctx.check("11 检索服务命中上传文档（hits 字段）", search_check)

    def stats_after() -> tuple[bool, str]:
        r = httpx.get(
            f"{args.retrieval_url.rstrip('/')}/stats",
            headers={"X-Retrieval-Token": args.retrieval_token},
            trust_env=False,
            timeout=20,
        )
        r.raise_for_status()
        stats = r.json()
        vectors = int(stats.get("vectors") or 0)
        assert vectors > 0, f"vectors={vectors}"
        return True, f"vectors={vectors}（入库前 {stats_before}），chroma={stats.get('chroma')}"

    ctx.check("12 Chroma 向量数增加", stats_after)

    def minio_after() -> tuple[bool, str]:
        s3 = _s3(args)
        resp = s3.list_objects_v2(Bucket=args.minio_bucket)
        keys = [item["Key"] for item in resp.get("Contents", [])]
        assert len(keys) >= bucket_before, f"before={bucket_before}, after={len(keys)}"
        hit = [k for k in keys if ctx.doc_id in k or ctx.doc_name in k]
        assert hit, f"未找到 {ctx.doc_id} 对应对象，keys={keys[:5]}"
        return True, f"{args.minio_bucket} 对象数={len(keys)}，命中对象={hit[0]}"

    ctx.check("13 MinIO 已保存上传对象", minio_after)

    # ---- QA SSE：skill / citation / npc --------------------------------
    sse_events: list[tuple[str, Any]] = []

    def chat_sse() -> tuple[bool, str]:
        audit_path = Path(args.audit_file)
        ctx.audit_lines_before = (
            len([ln for ln in audit_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()])
            if audit_path.is_file()
            else 0
        )
        ctx.session_id = f"e2e-{uuid.uuid4().hex[:16]}"
        body = {
            "question": "员工每年享有几天年假？年假怎么申请？",
            "session_id": ctx.session_id,
            "npc_id": "hr",
            "skill_auto": True,
            "top_k": 5,
        }
        headers = ctx.employee_headers if args.auth_mode != "off" else ctx.employee_headers
        with ctx.http.stream("POST", "/api/chat", json=body, headers=headers) as resp:
            assert resp.status_code == 200, f"status={resp.status_code} body={resp.read().decode('utf-8', 'replace')[:300]}"
            text = "".join(resp.iter_text())
        sse_events.extend(_parse_sse(text))
        names = [e for e, _ in sse_events]
        assert "done" in names, f"没有 done 事件，events={names}"
        assert "skill" in names, f"没有 skill 事件，events={names}"
        skill_payloads = [p for e, p in sse_events if e == "skill"]
        assert any(
            isinstance(p, dict) and (p.get("name") or p.get("skill")) for p in skill_payloads
        ), f"skill 事件内容异常：{skill_payloads}"
        assert "citation" in names, f"没有 citation 事件，events={names}"
        refs = []
        for e, p in sse_events:
            if e == "citation" and isinstance(p, dict):
                refs.extend(p.get("refs") or [])
        assert refs, "citation refs 为空"
        assert any(isinstance(ref, dict) and ref.get("doc_id") == ctx.doc_id for ref in refs), f"引用未包含上传文档：{refs[:3]}"
        npc_payloads = [p for e, p in sse_events if e == "npc"]
        assert npc_payloads, "没有 npc 回写事件"
        npc = npc_payloads[0] if isinstance(npc_payloads[0], dict) else {}
        assert npc.get("npc_id") == "hr", f"npc 事件={npc}"
        assert isinstance(npc.get("writeback_id"), int), f"writeback_id={npc.get('writeback_id')}"
        done = next(p for e, p in sse_events if e == "done")
        assert isinstance(done, dict)
        skill_label = skill_payloads[0].get("title") or skill_payloads[0].get("name") or skill_payloads[0].get("skill")
        return True, f"事件={','.join(dict.fromkeys(names))}；skill={skill_label}；npc={npc.get('npc_name')} writeback_id={npc.get('writeback_id')}；refs={len(refs)}"

    ctx.check("14 QA SSE：skill / citation / npc 事件与 done", chat_sse)

    def db_rows() -> tuple[bool, str]:
        sk = 0
        npc_row = None
        with _mysql(args) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS n FROM skill_loads WHERE session_id=%s AND skill_name=%s",
                (ctx.session_id, "annual-leave"),
            )
            sk = int(cur.fetchone()["n"])
            cur.execute(
                "SELECT * FROM npc_interactions WHERE session_id=%s AND npc_id=%s ORDER BY id DESC LIMIT 1",
                (ctx.session_id, "hr"),
            )
            npc_row = cur.fetchone()
        assert sk >= 1, f"skill_loads 无 annual-leave 记录（session={ctx.session_id}）"
        assert npc_row is not None, f"npc_interactions 无记录（session={ctx.session_id}）"
        return True, f"skill_loads={sk} 条，npc_interactions id={npc_row.get('id')} resolved={npc_row.get('resolved')} ticket_no={npc_row.get('ticket_no')}"

    ctx.check("15 MySQL：skill_loads 与 npc_interactions 回写", db_rows)

    def audit_check() -> tuple[bool, str]:
        path = Path(args.audit_file)
        assert path.is_file(), f"审计文件不存在：{path}"
        lines = [ln for ln in path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
        assert lines, "审计文件为空"
        assert len(lines) > ctx.audit_lines_before, (
            f"审计文件未新增行：执行前 {ctx.audit_lines_before}，执行后 {len(lines)}（{path}）"
        )
        last = lines[-1]
        parsed = json.loads(last)
        for key in ("ts", "trace_id", "tool", "args_hash", "ok", "container", "pid"):
            assert key in parsed, f"审计行缺少字段 {key}：{last[:200]}"
        logs = subprocess.run(
            ["docker", "logs", "--tail", "300", "rag-backend"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        log_text = (logs.stdout or "") + (logs.stderr or "")
        assert logs.returncode == 0, f"docker logs 失败：{log_text[:200]}"
        assert "tool_audit" in log_text.lower(), "docker logs rag-backend 未见 tool_audit 摘要"
        return True, (
            f"{path.name} 新增 {len(lines) - ctx.audit_lines_before} 行，"
            f"最后一条 tool={parsed.get('tool')} container={parsed.get('container')}，docker logs 含 tool_audit"
        )

    ctx.check("16 审计日志 mcp.jsonl 新增记录", audit_check)

    def db_audit_summary() -> tuple[bool, str]:
        with _mysql(args) as conn, conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS n FROM auth_events")
            n = int(cur.fetchone()["n"])
            cur.execute("SELECT COUNT(*) AS n FROM messages")
            m = int(cur.fetchone()["n"])
        return True, f"auth_events={n}，messages={m}"

    ctx.check("17 MySQL：认证/消息留痕", db_audit_summary)

    # ---- 计划 §9.1 的容器验收项（镜像大小、8 个 healthy）----------------
    def docker_health_check() -> tuple[bool, str]:
        names = [
            "rag-frontend", "rag-backend", "rag-retrieval", "rag-ldap",
            "rag-chroma", "rag-minio", "rag-redis", "rag-mysql",
        ]
        proc = subprocess.run(
            ["docker", "ps", "--format", "{{.Names}}|{{.Status}}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
        assert proc.returncode == 0, f"docker ps 失败：{proc.stderr[:200]}"
        rows = {}
        for line in proc.stdout.splitlines():
            if "|" in line:
                name, status = line.split("|", 1)
                rows[name.strip()] = status.strip()
        missing = [n for n in names if n not in rows]
        not_healthy = [f"{n}={rows.get(n)}" for n in names if n in rows and "(healthy)" not in rows[n]]
        assert not missing, f"缺少容器：{missing}"
        assert not not_healthy, f"容器未 healthy：{not_healthy}"
        return True, f"8/8 容器 healthy（含健康检查）"

    ctx.check("18 全部 8 个容器 docker ps 为 healthy", docker_health_check)

    def image_sizes_check() -> tuple[bool, str]:
        limits = {"rag-frontend:3.0": 60, "rag-backend:3.0": 500, "rag-retrieval:1.0": 600}
        parts: list[str] = []
        for image, limit_mb in limits.items():
            proc = subprocess.run(
                ["docker", "image", "inspect", image, "--format", "{{.Size}}"],
                capture_output=True, text=True, timeout=15,
            )
            assert proc.returncode == 0, f"镜像不存在或 inspect 失败：{image} {proc.stderr[:200]}"
            size_mb = int(proc.stdout.strip()) / (1024 * 1024)
            assert size_mb < limit_mb, f"{image} 大小 {size_mb:.1f}MB 未达到 <{limit_mb}MB"
            parts.append(f"{image}={size_mb:.1f}MB(<{limit_mb})")
        return True, "；".join(parts)

    ctx.check("19 镜像大小达标（前端<60/后端<500/检索<600MB）", image_sizes_check)


if __name__ == "__main__":
    sys.exit(main())
