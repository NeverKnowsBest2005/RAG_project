"""需要真实 Chroma 1.5.9 服务的集成测试。

默认跳过；启动 Chroma 后设置：
  CHROMA_TEST_HOST=127.0.0.1 CHROMA_TEST_PORT=18010
"""

from __future__ import annotations

import os
import time
import uuid
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from retrieval_service.app import create_app
from retrieval_service.config import get_settings

pytestmark = pytest.mark.skipif(
    not os.getenv("CHROMA_TEST_HOST"),
    reason="需要设置 CHROMA_TEST_HOST/CHROMA_TEST_PORT 指向 Chroma 1.5.9 服务",
)

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def api(tmp_path, monkeypatch):
    host = os.environ["CHROMA_TEST_HOST"]
    port = os.environ.get("CHROMA_TEST_PORT", "8000")
    # search_v2 / get_vector_store / get_embedding_provider 读进程环境变量。
    monkeypatch.setenv("CHROMA_MODE", "server")
    monkeypatch.setenv("CHROMA_HOST", host)
    monkeypatch.setenv("CHROMA_PORT", port)
    monkeypatch.setenv("CHROMA_SSL", "false")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "hash")
    monkeypatch.setenv("EMBEDDING_DIM", "256")
    monkeypatch.setenv("VECTOR_STORE", "chroma")
    get_settings.cache_clear()
    base = get_settings()
    settings = replace(
        base,
        chroma_mode="server",
        chroma_host=host,
        chroma_port=int(port),
        chroma_server_version="1.5.9",
        service_token="integration-token",
        source_root=ROOT,
        allowed_roots=(ROOT, tmp_path),
        work_dir=tmp_path / "work",
        embedding_cache_path=tmp_path / "cache.sqlite",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        try:
            yield client, settings
        finally:
            # 测试只留一个固定 doc_id；失败也要删掉，别影响后续评测数据。
            try:
                app.state.index.delete_by_doc("M3-IT-001")
            except Exception:
                pass


def _wait_job(api, job_id: str) -> dict:
    headers = {"X-Retrieval-Token": "integration-token"}
    for _ in range(400):
        response = api.get(f"/ingest/jobs/{job_id}", headers=headers)
        assert response.status_code == 200
        job = response.json()
        if job["status"] in {"succeeded", "failed"}:
            return job
        time.sleep(0.02)
    raise AssertionError("job timeout")


def test_health_auth_and_full_ingest_search_delete_flow(api):
    client, _ = api
    headers = {"X-Retrieval-Token": "integration-token"}
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["chroma"] == "1.5.9"
    assert client.post("/search", json={"query": "年假"}).status_code == 401
    assert client.post("/search", json={"query": "年假"}, headers={"X-Retrieval-Token": "wrong"}).status_code == 401

    before = client.get("/stats", headers=headers).json()
    payload = {
        "doc_id": "M3-IT-001",
        "kb_id": "m3_it",
        "department": "hr",
        "source_path": "knowledge_base/sample/01-员工手册-2024版.md",
        "version": 1,
    }
    response = client.post("/ingest", json=payload, headers=headers)
    assert response.status_code == 202
    first = response.json()
    assert first["stage"] == "queued"
    job = _wait_job(client, first["job_id"])
    assert job["status"] == "succeeded", job
    assert job["chunk_count"] > 0
    assert job["embedding_model"] == "hash-256"

    # 同一内容再次提交：返回同一个 job_id（幂等）
    dup = client.post("/ingest", json=payload, headers=headers)
    assert dup.status_code == 202
    assert dup.json()["job_id"] == first["job_id"]
    assert dup.json()["deduplicated"] is True

    stats = client.get("/stats", headers=headers).json()
    assert stats["vectors"] == before["vectors"] + job["chunk_count"]
    assert stats["collection"] == "kb-hash-256"
    result = client.post(
        "/search",
        json={
            "query": "年假有多少天",
            "top_k": 3,
            "mode": "hybrid",
            "kb_id": "m3_it",
            "filters": {"department": ["hr"], "doc_ids": ["M3-IT-001"]},
        },
        headers=headers,
    )
    assert result.status_code == 200
    payload_result = result.json()
    assert 1 <= payload_result["total"] <= 3
    assert len(payload_result["hits"]) == payload_result["total"]
    hit = payload_result["hits"][0]
    assert set(hit) == {
        "chunk_id", "doc_id", "doc_name", "chunk_index", "score", "source_path",
        "start_line", "end_line", "page_no", "locator", "text",
    }
    assert hit["doc_id"] == "M3-IT-001"
    assert hit["doc_name"] == "01-员工手册-2024版.md"
    assert hit["source_path"].endswith("01-员工手册-2024版.md")
    assert "degraded" not in payload_result

    filtered = client.post(
        "/search",
        json={"query": "年假", "kb_id": "m3_it", "filters": {"department": ["finance"]}},
        headers=headers,
    ).json()
    assert filtered["total"] == 0

    deleted = client.post("/delete_by_doc", json={"doc_id": "M3-IT-001", "kb_id": "m3_it"}, headers=headers)
    assert deleted.status_code == 200 and deleted.json()["deleted"] > 0
    assert client.get("/stats", headers=headers).json()["vectors"] == before["vectors"]
    # 删除后同内容可以再次入库（旧的内存幂等键不能把重建请求挡掉）。
    again = client.post("/ingest", json=payload, headers=headers)
    assert again.status_code == 202 and again.json()["job_id"] != first["job_id"]
    assert _wait_job(client, again.json()["job_id"])["status"] == "succeeded"
    assert client.get("/stats", headers=headers).json()["vectors"] == before["vectors"] + job["chunk_count"]


def test_source_path_outside_allowed_roots_is_rejected(api, tmp_path):
    client, _ = api
    outside = tmp_path.parent / f"outside-{uuid.uuid4().hex}.md"
    outside.write_text("secret", encoding="utf-8")
    try:
        response = client.post(
            "/ingest",
            json={"doc_id": "M3-OUTSIDE", "source_path": str(outside)},
            headers={"X-Retrieval-Token": "integration-token"},
        )
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "SOURCE_OUTSIDE_ALLOWED_ROOTS"
    finally:
        outside.unlink(missing_ok=True)
