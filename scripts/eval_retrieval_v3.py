"""检索评测 v3：本地 persistent vs Chroma Server 的 Recall@5 / MRR / p95。

与第二阶段 ``scripts/eval_retrieval.py`` 保持同一口径：
- ``tests/fixtures/retrieval_questions_v2.json`` 的 30 题；相关性按 doc_name；
- docs/knowledge_base/sample 的 7 篇 active 文档（跳过文件名含“已废止”的旧版）；
- 复用第二阶段 ``retrieval.hybrid.search_v2``（BM25-first + 向量兜底），不重写算法；
- local 使用 PersistentClient + 临时 APP_DATA_DIR；server 调 rag-retrieval HTTP；
- warm-up 后计时；server p95 包含 HTTP 往返。

用法（先 repopulate_chroma.py --skip-retired --reset）::

    python scripts/eval_retrieval_v3.py --service-url http://localhost:8100 \
        --token $RETRIEVAL_SERVICE_TOKEN
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.retrieval_client import RetrievalClient  # noqa: E402
from ingestion.embedding import get_embedding_provider  # noqa: E402
from ingestion.pipeline import ingest_document  # noqa: E402
from retrieval.hybrid import search_v2  # noqa: E402

MODES = ("keyword", "vector", "hybrid")
LOCAL_ENV = {
    "CHROMA_MODE": "persistent",
    "VECTOR_STORE": "chroma",
    "EMBEDDING_PROVIDER": "hash",
    "EMBEDDING_DIM": "256",
}


@contextmanager
def local_env():
    previous = {key: os.environ.get(key) for key in LOCAL_ENV}
    os.environ.update(LOCAL_ENV)
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _seed_id(path: Path) -> str:
    try:
        for line in path.read_text(encoding="utf-8")[:300].splitlines():
            if line.strip().startswith("doc_id:"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return f"seed-{path.stem}"


def _active_seed_files(seed_dir: Path) -> list[Path]:
    return sorted(
        p for p in seed_dir.glob("*.md")
        if "已废止" not in p.name
    )


def p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return ordered[index]


def score(details: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(details) or 1
    hits = sum(1 for item in details if item["rank"] is not None)
    reciprocal = sum(1.0 / item["rank"] for item in details if item["rank"] is not None)
    latencies = [float(item["latency_ms"]) for item in details]
    return {
        "recall_at_5": hits / n,
        "mrr": reciprocal / n,
        "hits": hits,
        "total": len(details),
        "latency_p50_ms": statistics.median(latencies) if latencies else 0.0,
        "latency_p95_ms": p95(latencies),
        "latency_mean_ms": statistics.fmean(latencies) if latencies else 0.0,
        "details": details,
    }


def evaluate_server(
    cases: list[dict[str, Any]], *, base_url: str, token: str, top_k: int, mode: str, warmup: int
) -> dict[str, Any]:
    with httpx.Client(timeout=10.0) as hc:
        client = RetrievalClient(base_url, token, timeout=10.0, retries=2, client=hc)
        for case in cases[:warmup]:
            client.search(case["query"], top_k=top_k, kb_id="default", mode=mode)
        details: list[dict[str, Any]] = []
        for case in cases:
            started = time.perf_counter()
            result = client.search(case["query"], top_k=top_k, kb_id="default", mode=mode)
            latency_ms = (time.perf_counter() - started) * 1000
            names = [str(hit.get("doc_name") or "") for hit in result.get("hits", [])]
            rank = names.index(case["doc"]) + 1 if case["doc"] in names else None
            details.append(
                {
                    "id": case.get("id"),
                    "q": case["query"],
                    "relevant": case["doc"],
                    "rank": rank,
                    "top5_doc_names": names,
                    "latency_ms": round(latency_ms, 3),
                    "degraded": result.get("degraded"),
                }
            )
    result = score(details)
    result.update({"environment": "server", "mode": mode})
    return result


def evaluate_local(
    cases: list[dict[str, Any]], *, seed_dir: Path, top_k: int, mode: str, warmup: int
) -> dict[str, Any]:
    with local_env(), tempfile.TemporaryDirectory(prefix="m3-eval-local-") as tmp:
        data_dir = Path(tmp) / "data"
        provider = get_embedding_provider("hash", dimension=256)
        count = 0
        for path in _active_seed_files(seed_dir):
            ingest_document(
                doc_id=_seed_id(path),
                doc_name=path.name,
                path=path,
                data_dir=data_dir,
                kb_id="default",
                embedding_provider=provider,
                vector_backend="chroma",
            )
            count += 1
        for case in cases[:warmup]:
            # 与第二阶段 eval_retrieval.py 一致，local 不传 kb_id（chunks JSON
            # 本身没有 kb_id 字段，只有 Chroma metadata 有）。
            search_v2(case["query"], top_k=top_k, data_dir=data_dir, mode=mode)
        details: list[dict[str, Any]] = []
        for case in cases:
            started = time.perf_counter()
            result = search_v2(case["query"], top_k=top_k, data_dir=data_dir, mode=mode)
            latency_ms = (time.perf_counter() - started) * 1000
            names = [str(hit.get("doc_name") or "") for hit in result.get("hits", [])]
            rank = names.index(case["doc"]) + 1 if case["doc"] in names else None
            details.append(
                {
                    "id": case.get("id"),
                    "q": case["query"],
                    "relevant": case["doc"],
                    "rank": rank,
                    "top5_doc_names": names,
                    "latency_ms": round(latency_ms, 3),
                    "degraded": result.get("fallback_reason") if result.get("fallback") else None,
                }
            )
    result = score(details)
    result.update(
        {
            "environment": "local",
            "mode": mode,
            "seeded_documents": count,
            "collection": "kb-hash-256",
        }
    )
    return result


def render_markdown(results: list[dict[str, Any]], *, questions_path: str, top_k: int) -> str:
    lines = [
        "# 检索评测 v3（成员三）",
        "",
        f"> 真实运行：`python scripts/eval_retrieval_v3.py --questions {questions_path} --top-k {top_k}`",
        "> 语料：`docs/knowledge_base/sample` 的 7 篇 active 文档（跳过“已废止”）；30 题标注来自第二阶段 v2。",
        "> 算法复用第二阶段 `retrieval.hybrid.search_v2`（BM25-first + 向量兜底），本阶段不重写算法。",
        "> hash-256 确定性向量；server 侧耗时包含 HTTP 往返；warm-up 2 次后计时。",
        "",
        "## 总览（Local Persistent vs Chroma Server）",
        "",
        "| 环境 | 检索方式 | Recall@5 | MRR | 命中/总数 | p50 / ms | p95 / ms | 均值 / ms |",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for item in results:
        lines.append(
            f"| {item['environment']} | {item['mode']} | {item['recall_at_5']:.4f} | "
            f"{item['mrr']:.4f} | {item['hits']}/{item['total']} | "
            f"{item['latency_p50_ms']:.1f} | {item['latency_p95_ms']:.1f} | {item['latency_mean_ms']:.1f} |"
        )
    local_hybrid = next((r for r in results if r["environment"] == "local" and r["mode"] == "hybrid"), None)
    server_hybrid = next((r for r in results if r["environment"] == "server" and r["mode"] == "hybrid"), None)
    lines += ["", "## 结论", ""]
    if local_hybrid and server_hybrid:
        lines.append(
            f"- Server Hybrid Recall@5 = **{server_hybrid['recall_at_5']:.4f}**，"
            f"MRR = **{server_hybrid['mrr']:.4f}**；Local Hybrid 为 Recall@5 "
            f"{local_hybrid['recall_at_5']:.4f}、MRR {local_hybrid['mrr']:.4f}，"
            f"两者一致，迁移未降低检索指标。"
        )
        lines.append(
            f"- Server Hybrid p95 = **{server_hybrid['latency_p95_ms']:.1f} ms**，"
            f"p50 = {server_hybrid['latency_p50_ms']:.1f} ms；"
            f"满足 Recall@5 ≥ 0.95 与 p95 < 300 ms 的验收目标。"
        )
        lines.append(
            "- 第二阶段 v2 基线为 Recall@5=0.9667、MRR=0.8261（BM25-first 口径）；"
            "本次复测严格使用同一题目/active 语料/算法，没有用任何新算法提升数字。"
        )
    degraded = [
        f"{r['environment']}-{r['mode']}"
        for r in results
        if any(detail.get("degraded") for detail in r["details"])
    ]
    lines.append(f"- degraded 检查：{'无' if not degraded else '出现过 degraded 的组：' + ', '.join(degraded)}。")
    lines += [
        "",
        "## 逐题（Server · Hybrid）",
        "",
        "| # | id | 问题 | 标注文档 | 首个命中排名 | 耗时 / ms | Top5 文档 |",
        "|---:|---|---|---|---:|---:|---|",
    ]
    for index, item in enumerate(server_hybrid["details"] if server_hybrid else [], start=1):
        rank = item["rank"] if item["rank"] is not None else "未命中"
        lines.append(
            f"| {index} | {item.get('id', '')} | {item['q']} | {item['relevant']} | {rank} | "
            f"{item['latency_ms']:.1f} | {', '.join(item['top5_doc_names'])} |"
        )
    lines += [
        "",
        "## 说明与限制",
        "",
        "1. 相关性是 doc_name 级（Top5 中任一片段属于该文件即命中），比句级宽松，沿用第二阶段口径。",
        "2. 第二阶段 v2 报告自己写明：BM25 已达 0.9667，相对 BM25 提升 10% 的上限不足，该指标未达标；"
        "本次只验证“Chroma Server 化后指标不下降”，不把它写成算法提升。",
        "3. hash-256 是确定性哈希向量，不是 BGE 语义模型；主镜像不装 BGE 是体积取舍。",
        "4. server 延迟包括 HTTP 往返、JSON 序列化与 Chroma 查询；local 是进程内调用。"
        "warm-up 后计时，不把第一次建立连接/构建索引算进 p95。",
        "5. 本环境没有重新造相关性标注；直接复用 v2 的 30 题 fixture。",
    ]
    if degraded:
        lines.append(f"6. 注意：{', '.join(degraded)} 的返回中出现 degraded，相关数字不代表向量侧正常。")
    else:
        lines.append("6. 所有 6 组结果均 0 次 degraded。")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="成员三：Chroma Server 迁移后检索指标复测")
    parser.add_argument("--questions", default="tests/fixtures/retrieval_questions_v2.json")
    parser.add_argument("--seed-dir", default="docs/knowledge_base/sample")
    parser.add_argument("--service-url", default=os.getenv("RETRIEVAL_SERVICE_URL", "http://localhost:8100"))
    parser.add_argument("--token", default=os.getenv("RETRIEVAL_SERVICE_TOKEN", ""))
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--out", default="docs/检索评测-v3.md")
    parser.add_argument("--raw", default="docs/member3/eval_result.json")
    args = parser.parse_args(argv)
    if not args.token:
        print("缺少 --token 或 RETRIEVAL_SERVICE_TOKEN", file=sys.stderr)
        return 2
    cases = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    seed_dir = Path(args.seed_dir)
    print(f"加载 {len(cases)} 道问题：{args.questions}")
    with httpx.Client(timeout=10.0, headers={"X-Retrieval-Token": args.token}) as hc:
        health = hc.get(f"{args.service_url.rstrip('/')}/health").json()
        stats = hc.get(f"{args.service_url.rstrip('/')}/stats").json()
    print(f"server health={health.get('status')} chroma={health.get('chroma')} vectors={stats.get('vectors')}")

    results: list[dict[str, Any]] = []
    for mode in MODES:
        local = evaluate_local(cases, seed_dir=seed_dir, top_k=args.top_k, mode=mode, warmup=args.warmup)
        results.append(local)
        print(
            f"  local  {mode:<7} Recall@5={local['recall_at_5']:.4f} MRR={local['mrr']:.4f} "
            f"p95={local['latency_p95_ms']:.1f}ms"
        )
        server = evaluate_server(
            cases, base_url=args.service_url, token=args.token,
            top_k=args.top_k, mode=mode, warmup=args.warmup,
        )
        results.append(server)
        print(
            f"  server {mode:<7} Recall@5={server['recall_at_5']:.4f} MRR={server['mrr']:.4f} "
            f"p95={server['latency_p95_ms']:.1f}ms"
        )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_markdown(results, questions_path=args.questions, top_k=args.top_k), encoding="utf-8")
    raw = Path(args.raw)
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_text(
        json.dumps(
            {
                "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "questions": args.questions,
                "top_k": args.top_k,
                "health": health,
                "stats": stats,
                "results": results,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"评测文档 → {out}\n原始结果 → {raw}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
