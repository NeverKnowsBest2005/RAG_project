from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

from ingestion.pipeline import IngestionError

from retrieval_service import jobs as jobs_module
from retrieval_service.config import get_settings
from retrieval_service.jobs import JobManager
from retrieval_service.schemas import IngestRequest
from retrieval_service.sources import PreparedSource


class _FakeIndex:
    def __init__(self):
        self.refreshed = 0

    def refresh(self):
        self.refreshed += 1


class _Result:
    def __init__(self):
        self.chunk_count = 2
        self.vector_count = 2
        self.embedding_model = "hash-256"
        self.collection = "kb-hash-256"
        self.fallback_reason = ""


def _settings(tmp_path: Path):
    base = get_settings()
    return replace(
        base,
        work_dir=tmp_path / "work",
        embedding_cache_path=tmp_path / "work" / "embedding.sqlite",
        max_ingest_workers=1,
        source_root=tmp_path,
        allowed_roots=(tmp_path,),
    )


def _prepared(tmp_path: Path, name: str = "doc.md") -> PreparedSource:
    path = tmp_path / name
    path.write_text("# 年假\n五天", encoding="utf-8")
    return PreparedSource(path=path, display_path=name, sha256="a" * 64, filename=name)


def _wait(manager: JobManager, job_id: str, timeout: float = 3.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = manager.get(job_id)
        assert job is not None
        if job["status"] in {"succeeded", "failed"}:
            return job
        time.sleep(0.01)
    raise AssertionError("job did not finish in time")


def test_ingest_job_success_and_idempotent_duplicate(tmp_path: Path, monkeypatch):
    settings = _settings(tmp_path)
    index = _FakeIndex()
    manager = JobManager(settings, index)
    seen = {}

    def fake_ingest(**kwargs):
        seen.update(kwargs)
        kwargs["progress"]("parsing", 10)
        kwargs["progress"]("chunking", 40)
        kwargs["progress"]("embedding", 65)
        kwargs["progress"]("indexing", 90)
        kwargs["progress"]("ready", 100)
        return _Result()

    monkeypatch.setattr(jobs_module, "ingest_document", fake_ingest)
    req = IngestRequest(doc_id="D1", kb_id="kb1", source_path="doc.md", department="hr")
    first, created = manager.submit(req, _prepared(tmp_path))
    assert created is True and first["stage"] == "queued"
    job = _wait(manager, first["job_id"])
    assert job["status"] == "succeeded"
    assert job["stage"] == "ready" and job["progress"] == 100
    assert job["chunk_count"] == 2 and job["embedding_model"] == "hash-256"
    assert job["collection"] == "kb-hash-256"
    assert index.refreshed == 1
    assert seen["department"] == "hr"
    assert seen["kb_id"] == "kb1" and seen["version"] == 1
    assert seen["vector_backend"] == "chroma"

    # 同一 doc_id + version + sha256：不再执行，返回相同 job_id。
    second, created_again = manager.submit(req, _prepared(tmp_path))
    assert created_again is False
    assert second["job_id"] == first["job_id"]
    assert index.refreshed == 1
    # 删除文档后必须清掉幂等键，否则同内容重建会命中旧 succeeded job 而没写向量。
    assert manager.forget_document("D1") == 1
    again, created_after_delete = manager.submit(req, _prepared(tmp_path))
    assert created_after_delete is True and again["job_id"] != first["job_id"]
    _wait(manager, again["job_id"])
    manager.close()


def test_ingest_failure_exposes_error_and_allows_explicit_retry(tmp_path: Path, monkeypatch):
    settings = _settings(tmp_path)
    manager = JobManager(settings, _FakeIndex())

    def fake_ingest(**kwargs):
        raise IngestionError("EMPTY_CONTENT", "文档没有可提取的文本", retryable=False)

    monkeypatch.setattr(jobs_module, "ingest_document", fake_ingest)
    req = IngestRequest(doc_id="D2", source_path="doc.md")
    first, _ = manager.submit(req, _prepared(tmp_path))
    failed = _wait(manager, first["job_id"])
    assert failed["status"] == "failed" and failed["stage"] == "failed"
    assert failed["error"]["code"] == "EMPTY_CONTENT"

    # 默认重提同一个文件，仍返回同一个失败 job；retry=true 才重新排队且换新 job_id。
    same, created_same = manager.submit(req, _prepared(tmp_path))
    assert created_same is False and same["job_id"] == first["job_id"]
    retry_req = IngestRequest(doc_id="D2", source_path="doc.md", retry=True)
    another, created_new = manager.submit(retry_req, _prepared(tmp_path))
    assert created_new is True and another["job_id"] != first["job_id"]
    _wait(manager, another["job_id"])
    manager.close()
