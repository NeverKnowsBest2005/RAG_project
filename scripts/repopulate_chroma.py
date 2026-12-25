"""从原文重建 Chroma Server 向量索引（成员三 S3-02 / §8.3）。

不直接搬 ``data/chroma`` 目录，而是逐篇调用检索服务的 ``POST /ingest``：
原文 → 解析 → 分块 → hash-256 向量化 → upsert。这样重建后的 metadata、
chunk_id、locator 都与新版本一致，也避免 Chroma 目录格式/版本不兼容。

用法（服务与 Chroma Server 已启动）::

    python scripts/repopulate_chroma.py --service-url http://localhost:8100 \
        --token $RETRIEVAL_SERVICE_TOKEN --source docs/knowledge_base/sample \
        --kb-id sample_kb --reset
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import httpx

DOC_ID_RE = re.compile(r"^doc_id:\s*(\S+)\s*$", re.MULTILINE)
SUPPORTED = {".md", ".markdown", ".txt", ".html", ".htm", ".docx", ".pdf"}


def doc_id_of(path: Path) -> str:
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:2000]
    except OSError:
        head = ""
    match = DOC_ID_RE.search(head)
    return match.group(1) if match else path.stem


def doc_department(path: Path, default: str) -> str:
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:2000]
    except OSError:
        return default
    match = re.search(r"^department:\s*(\S+)\s*$", head, re.MULTILINE)
    return match.group(1).strip("'\"") if match else default


def _request(client: httpx.Client, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
    response = client.request(method, url, **kwargs)
    if response.status_code >= 400:
        raise RuntimeError(f"{method} {url} → HTTP {response.status_code}: {response.text[:500]}")
    return response.json()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从 knowledge_base 原文重建 rag-retrieval 的 Chroma 索引")
    parser.add_argument("--service-url", default=os.getenv("RETRIEVAL_SERVICE_URL", "http://localhost:8100"))
    parser.add_argument("--token", default=os.getenv("RETRIEVAL_SERVICE_TOKEN", ""))
    parser.add_argument("--source", default="docs/knowledge_base/sample")
    parser.add_argument("--kb-id", default="sample_kb")
    parser.add_argument("--department", default="public", help="原文 front matter 没有 department 时的缺省值")
    parser.add_argument("--reset", action="store_true", help="先按 /stats 的 doc_id 逐篇删除已有向量（幂等重建）")
    parser.add_argument(
        "--skip-retired",
        action="store_true",
        help="跳过文件名含“已废止”的文档；与第二阶段 eval_retrieval.py 的 7 篇 active 语料口径对齐",
    )
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--poll-interval", type=float, default=0.2)
    parser.add_argument("--out", default="docs/member3/reindex_evidence.json")
    args = parser.parse_args(argv)
    if not args.token:
        print("缺少 --token 或 RETRIEVAL_SERVICE_TOKEN", file=sys.stderr)
        return 2

    source = Path(args.source)
    if not source.is_dir():
        print(f"源目录不存在：{source}", file=sys.stderr)
        return 2
    files = sorted(
        p
        for p in source.rglob("*")
        if p.suffix.lower() in SUPPORTED
        and p.is_file()
        and not (args.skip_retired and "已废止" in p.name)
    )
    if not files:
        print(f"{source} 下没有可索引文件", file=sys.stderr)
        return 2

    base = args.service_url.rstrip("/")
    headers = {"X-Retrieval-Token": args.token}
    started = time.perf_counter()
    records: list[dict[str, Any]] = []

    with httpx.Client(timeout=args.timeout, headers=headers) as client:
        health = _request(client, "GET", f"{base}/health")
        print(f"检索服务：{health.get('status')} chroma={health.get('chroma')} embedding={health.get('embedding')}")

        if args.reset:
            stats = _request(client, "GET", f"{base}/stats")
            for item in stats.get("by_doc", []):
                _request(
                    client,
                    "POST",
                    f"{base}/delete_by_doc",
                    json={"doc_id": item["doc_id"], "kb_id": args.kb_id},
                )
            print(f"[reset] 已删除 {len(stats.get('by_doc', []))} 个文档的向量")

        try:
            display_base = Path.cwd().resolve()
            for path in files:
                doc_id = doc_id_of(path)
                try:
                    source_path = path.resolve().relative_to(display_base).as_posix()
                except ValueError:
                    source_path = path.as_posix()
                payload = {
                    "doc_id": doc_id,
                    "kb_id": args.kb_id,
                    "department": doc_department(path, args.department),
                    "version": 1,
                    "source_path": source_path,
                }
                submitted = _request(client, "POST", f"{base}/ingest", json=payload)
                job_id = submitted["job_id"]
                deadline = time.monotonic() + args.timeout
                job: dict[str, Any] = submitted
                while True:
                    job = _request(client, "GET", f"{base}/ingest/jobs/{job_id}")
                    if job.get("status") in {"succeeded", "failed"}:
                        break
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"等待 job {job_id} 超时：{job.get('stage')}")
                    time.sleep(args.poll_interval)
                ok = job.get("status") == "succeeded"
                print(
                    f"  {'OK ' if ok else 'FAIL'} {doc_id:<12} {path.name:<34} "
                    f"chunks={job.get('chunk_count', 0):<3} {job.get('elapsed_ms', 0)}ms"
                    + ("" if ok else f"  error={job.get('error')}")
                )
                records.append(
                    {
                        "doc_id": doc_id,
                        "file": path.name,
                        "source_path": source_path,
                        "ok": ok,
                        "job_id": job_id,
                        "chunk_count": job.get("chunk_count", 0),
                        "upserted_count": job.get("upserted_count", 0),
                        "elapsed_ms": job.get("elapsed_ms", 0),
                        "error": job.get("error"),
                    }
                )
        finally:
            pass

        stats = _request(client, "GET", f"{base}/stats")
        elapsed = int((time.perf_counter() - started) * 1000)
        succeeded = sum(1 for item in records if item["ok"])
        summary = {
            "generated_by": "scripts/repopulate_chroma.py",
            "method": "re-ingest from source (NOT copy data/chroma directory)",
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "service_url": base,
            "kb_id": args.kb_id,
            "source": str(source),
            "ok_documents": succeeded,
            "total_documents": len(records),
            "total_chunks": sum(int(item["chunk_count"]) for item in records if item["ok"]),
            "elapsed_ms": elapsed,
            "health": health,
            "stats": stats,
            "files": records,
        }
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(
            f"\n汇总：文档 {succeeded}/{len(records)}，向量 {stats.get('vectors')}，"
            f"collection={stats.get('collection')}，耗时 {elapsed}ms"
        )
        print(f"证据已写入 {out}")
        return 0 if succeeded == len(records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
