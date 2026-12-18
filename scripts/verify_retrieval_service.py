"""成员三 / 检索服务验收自检（只读，除不存在的 doc 外不做任何修改）。"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any

import httpx

FIELDS = {
    "chunk_id", "doc_id", "doc_name", "chunk_index", "score", "source_path",
    "start_line", "end_line", "page_no", "locator", "text",
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="rag-retrieval 接口验收")
    parser.add_argument("--service-url", default=os.getenv("RETRIEVAL_SERVICE_URL", "http://localhost:8100"))
    parser.add_argument("--token", default=os.getenv("RETRIEVAL_SERVICE_TOKEN", ""))
    parser.add_argument("--kb-id", default="default")
    parser.add_argument("--query", default="年假有多少天")
    parser.add_argument("--out", default="docs/member3/service_acceptance.json")
    args = parser.parse_args(argv)
    if not args.token:
        print("缺少 --token 或 RETRIEVAL_SERVICE_TOKEN", file=sys.stderr)
        return 2

    base = args.service_url.rstrip("/")
    h = {"X-Retrieval-Token": args.token}
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: Any) -> bool:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}：{detail}")
        return bool(ok)

    with httpx.Client(timeout=15.0) as client:
        started = time.perf_counter()
        health_res = client.get(f"{base}/health")
        health = health_res.json()
        add("GET /health 无 token 可访问（200）", health_res.status_code == 200, health_res.status_code)
        add("health.status == ok", health.get("status") == "ok", health.get("status"))
        add("health.contract_version == 3.0", health.get("contract_version") == "3.0", health.get("contract_version"))
        add("health.chroma 已填入镜像约定版本", health.get("chroma") == "1.5.9", health.get("chroma"))
        add("health.embedding == hash-256", health.get("embedding") == "hash-256", health.get("embedding"))

        no_token = client.post(f"{base}/search", json={"query": args.query})
        add("POST /search 缺 token → 401", no_token.status_code == 401, no_token.status_code)
        wrong = client.post(f"{base}/search", json={"query": args.query}, headers={"X-Retrieval-Token": "wrong"})
        add("POST /search 错 token → 401", wrong.status_code == 401, wrong.status_code)

        stats_res = client.get(f"{base}/stats", headers=h)
        stats = stats_res.json()
        add("GET /stats 向量数 > 0", stats_res.status_code == 200 and stats.get("vectors", 0) > 0,
            f"{stats.get('vectors')} vectors / {stats.get('documents')} docs")

        t0 = time.perf_counter()
        sr = client.post(
            f"{base}/search",
            json={
                "query": args.query,
                "top_k": 5,
                "kb_id": args.kb_id,
                "mode": "hybrid",
            },
            headers=h,
        )
        elapsed = (time.perf_counter() - t0) * 1000
        body = sr.json()
        add("POST /search → 200", sr.status_code == 200, sr.status_code)
        add("search 返回非空 hits", bool(body.get("hits")), body.get("total"))
        if body.get("hits"):
            hit = body["hits"][0]
            add("hit 字段集合符合 v3 契约", set(hit) == FIELDS, sorted(hit.keys()))
            add("首个 hit 有 chunk_id/doc_name/text", bool(hit.get("chunk_id") and hit.get("doc_name") and hit.get("text")),
                f"{hit.get('doc_id')} / {hit.get('doc_name')}")
        add("hybrid 未降级（degraded 为空）", not body.get("degraded"), body.get("degraded") or "无")
        add("search.took_ms 为整数且本次 < 300ms", int(body.get("took_ms", 9999)) < 300 and elapsed < 300,
            f"server={body.get('took_ms')}ms, client={elapsed:.1f}ms")

        missing = client.get(f"{base}/ingest/jobs/not-a-real-job", headers=h)
        add("未知 job → 404 + JOB_NOT_FOUND", missing.status_code == 404 and
            missing.json().get("error", {}).get("code") == "JOB_NOT_FOUND", missing.status_code)
        delete_again = client.post(
            f"{base}/delete_by_doc",
            json={"doc_id": "__m3_nonexistent_doc__", "kb_id": args.kb_id},
            headers=h,
        )
        add("delete_by_doc 幂等（不存在也 200）", delete_again.status_code == 200 and
            delete_again.json().get("deleted") == 0, delete_again.json())

    passed = sum(1 for item in checks if item["ok"])
    summary = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "service_url": base,
        "passed": passed,
        "total": len(checks),
        "all_passed": passed == len(checks),
        "checks": checks,
    }
    from pathlib import Path

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n{passed}/{len(checks)} PASS；结果写入 {out}")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
