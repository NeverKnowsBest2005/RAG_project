"""验证 member3 S3-04：后端上传走 rag-retrieval，并在工具层消费返回 hits。

需要先启动检索服务，并用一个可被检索服务读取的共享目录：
  APP_DATA_DIR=$PWD/m3_runtime_test_data（此脚本自动设置）
  RETRIEVAL_BACKEND=http / URL / TOKEN

脚本用 TestClient 启动真实 backend（Mock LLM 即可），不要求 8000 端口空闲。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="后端 → 检索服务直连验收")
    parser.add_argument("--service-url", default=os.getenv("RETRIEVAL_SERVICE_URL", "http://localhost:8100"))
    parser.add_argument("--token", default=os.getenv("RETRIEVAL_SERVICE_TOKEN", ""))
    parser.add_argument("--data-dir", default="m3_runtime_test_data")
    parser.add_argument("--out", default="docs/member3/backend_switch_evidence.json")
    args = parser.parse_args(argv)
    if not args.token:
        print("缺少 --token 或 RETRIEVAL_SERVICE_TOKEN", file=sys.stderr)
        return 2

    data_dir = (ROOT / args.data_dir).resolve()
    if data_dir.exists():
        # 保留目录本身：它可能以 bind mount 形式挂在 retrieval 容器里；
        # 只清空内容，不替换目录 inode。
        for child in data_dir.iterdir():
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
    else:
        data_dir.mkdir(parents=True, exist_ok=True)
    os.environ["APP_DATA_DIR"] = str(data_dir)
    os.environ["RETRIEVAL_BACKEND"] = "http"
    os.environ["RETRIEVAL_SERVICE_URL"] = args.service_url.rstrip("/")
    os.environ["RETRIEVAL_SERVICE_TOKEN"] = args.token
    os.environ["FORCE_MOCK"] = "true"
    os.environ["MOCK_DELAY_MS"] = "0"

    from fastapi.testclient import TestClient

    from backend.app.config import get_settings, get_upload_settings
    from backend.app.main import app
    from tools.function_calling import execute_tool

    get_settings.cache_clear()
    get_upload_settings.cache_clear()
    content = (
        "# 差旅报销制度\n\n"
        "差旅住宿一线城市标准为每天 500 元，二线城市为每天 350 元。\n\n"
        "报销时须提交发票、审批单和行程单。\n"
    ).encode("utf-8")

    report: dict = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "service_url": args.service_url,
        "upload": None,
        "job": None,
        "document": None,
        "health": None,
        "tool_search": None,
    }
    with TestClient(app) as client:
        upload = client.post(
            "/api/documents",
            files={"file": ("差旅报销制度.md", content, "text/markdown")},
        )
        if upload.status_code != 202:
            print("上传失败：", upload.status_code, upload.text)
            return 1
        created = upload.json()
        doc_id = created["doc_id"]
        job_id = created["job"]["job_id"]
        report["upload"] = {"status_code": upload.status_code, "doc_id": doc_id, "job_id": job_id}
        print(f"POST /api/documents → 202 doc_id={doc_id} job_id={job_id}")

        deadline = time.monotonic() + 60
        job = None
        while time.monotonic() < deadline:
            job = client.get(f"/api/jobs/{job_id}").json()
            if job["status"] in {"ready", "failed"}:
                break
            time.sleep(0.1)
        if not job or job["status"] != "ready":
            print("入库未成功：", job)
            return 1
        report["job"] = job
        print(f"GET /api/jobs/{job_id} → status={job['status']} stage={job['stage']} progress={job['progress']}")

        doc = client.get(f"/api/documents/{doc_id}").json()
        report["document"] = {
            "status": doc["status"],
            "chunk_count": doc["chunk_count"],
            "embedding_model": doc["embedding_model"],
        }
        print(f"document → status={doc['status']} chunk_count={doc['chunk_count']} embedding_model={doc['embedding_model']}")
        assert doc["embedding_model"] == "hash-256", doc

        health = client.get("/health").json()
        report["health"] = {"status": health.get("status"), "retrieval": health.get("retrieval")}
        print(f"GET /health → status={health.get('status')} retrieval={health.get('retrieval')}")
        assert health.get("retrieval") == "ok", health

        result = execute_tool("kb_search", {"query": "差旅住宿一线城市标准是多少", "top_k": 3})
        report["tool_search"] = {
            "ok": result.get("ok"),
            "hit_count": result.get("data", {}).get("hit_count"),
            "degraded": result.get("data", {}).get("degraded"),
            "first_hit": (result.get("data", {}).get("hits") or [{}])[0],
        }
        hit = report["tool_search"]["first_hit"]
        print(f"kb_search → ok={result.get('ok')} hit_count={result.get('data', {}).get('hit_count')} "
              f"degraded={result.get('data', {}).get('degraded')}")
        print(f"first hit → doc_name={hit.get('doc_name')} chunk_id={hit.get('chunk_id')} "
              f"source_path={hit.get('source_path')}")
        if not result.get("ok") or not result.get("data", {}).get("hits"):
            print("工具检索失败：", json.dumps(result, ensure_ascii=False)[:1000])
            return 1

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"写入证据：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
