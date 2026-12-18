"""异步入库任务与幂等控制。

服务只返回 202 + job_id，调用方轮询 ``GET /ingest/jobs/{id}``。
任务状态机复用第二阶段 task stage 的口径：

    queued → parsing → chunking → embedding → indexing → ready
                                                 ↘ failed

幂等键 = sha256(doc_id + kb_id + version + 原文 sha256)。重复提交同一份
内容会返回原来的 job_id，不再重复写向量。失败的 job 默认也按幂等键返回；
若调用方明确传 ``"retry": true``，则重新排队并换一个新的 job_id。
"""

from __future__ import annotations

import hashlib
import logging
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ingestion.pipeline import IngestionError, ingest_document

from .config import Settings
from .index import IndexUnavailable, RetrievalIndex
from .ingest_runner import cleanup_work_dir, run_ingest
from .schemas import IngestRequest
from .sources import PreparedSource

logger = logging.getLogger(__name__)

STAGE_PROGRESS = {
    "queued": 0,
    "parsing": 10,
    "chunking": 40,
    "embedding": 65,
    "indexing": 90,
    "ready": 100,
    "failed": 0,
}

_PIPELINE_TO_API_STAGE = {
    "parsing": "parsing",
    "chunking": "chunking",
    "embedding": "embedding",
    "indexing": "indexing",
    "ready": "ready",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _error_code(message: str | None) -> str:
    if not message:
        return "INGEST_FAILED"
    match = re.search(r"\[([A-Z][A-Z0-9_]+)\]", message)
    if match:
        return match.group(1)
    return "INGEST_FAILED"


def _fingerprint(req: IngestRequest, sha256: str) -> str:
    raw = f"{req.doc_id}\n{req.kb_id}\n{req.version}\n{sha256}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


@dataclass
class JobRecord:
    job_id: str
    doc_id: str
    kb_id: str
    department: str
    version: int
    sha256: str
    filename: str
    source_path: str
    mime: str = ""
    status: str = "queued"
    stage: str = "queued"
    progress: int = 0
    attempts: int = 0
    chunk_count: int = 0
    embedded_count: int = 0
    upserted_count: int = 0
    embedding_model: str = ""
    collection: str = ""
    error: dict[str, str] | None = None
    warning: str | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)
    started_at: str | None = None
    finished_at: str | None = None
    elapsed_ms: int = 0

    def to_public(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "doc_id": self.doc_id,
            "kb_id": self.kb_id,
            "department": self.department,
            "version": self.version,
            "sha256": self.sha256,
            "filename": self.filename,
            "source_path": self.source_path,
            "mime": self.mime,
            "status": self.status,
            "stage": self.stage,
            "progress": self.progress,
            "attempts": self.attempts,
            "chunk_count": self.chunk_count,
            "embedded_count": self.embedded_count,
            "upserted_count": self.upserted_count,
            "embedding_model": self.embedding_model,
            "collection": self.collection,
            "error": dict(self.error) if self.error else None,
            "warning": self.warning,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "elapsed_ms": self.elapsed_ms,
        }


class JobManager:
    def __init__(self, settings: Settings, index: RetrievalIndex) -> None:
        self.settings = settings
        self.index = index
        self._lock = threading.RLock()
        self._jobs: dict[str, JobRecord] = {}
        self._keys: dict[str, str] = {}
        self._pending_sources: dict[str, PreparedSource] = {}
        self._executor = ThreadPoolExecutor(
            max_workers=settings.max_ingest_workers, thread_name_prefix="retrieval-ingest"
        )
        self._closed = False

    # ------------------------------------------------------------------ 查询
    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.to_public() if job is not None else None

    def get_record(self, job_id: str) -> JobRecord | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [item.to_public() for item in self._jobs.values()]

    def forget_document(self, doc_id: str) -> int:
        """文档被删除后，清掉它的幂等键，允许同内容重新提交并真正重建索引。"""
        removed = 0
        with self._lock:
            stale = [
                key for key, job_id in self._keys.items()
                if (self._jobs.get(job_id) is not None and self._jobs[job_id].doc_id == doc_id)
            ]
            for key in stale:
                self._keys.pop(key, None)
                removed += 1
        return removed

    # ------------------------------------------------------------------ 提交
    def submit(self, req: IngestRequest, source: PreparedSource) -> tuple[dict[str, Any], bool]:
        """提交任务；返回 (job, created)。created=False 表示命中幂等键。"""
        fingerprint = _fingerprint(req, source.sha256)
        with self._lock:
            if self._closed:
                raise RuntimeError("服务正在关闭，不能接受新任务")
            existing_id = self._keys.get(fingerprint)
            if existing_id:
                existing = self._jobs.get(existing_id)
                if existing is not None and not (req.retry and existing.status == "failed"):
                    return existing.to_public(), False

            job_id = f"job_{uuid.uuid4().hex[:12]}"
            while job_id in self._jobs:
                job_id = f"job_{uuid.uuid4().hex[:12]}"
            record = JobRecord(
                job_id=job_id,
                doc_id=req.doc_id,
                kb_id=req.kb_id,
                department=req.department,
                version=req.version,
                sha256=source.sha256,
                filename=source.filename,
                source_path=source.display_path,
                mime=req.mime or "",
            )
            self._jobs[job_id] = record
            self._keys[fingerprint] = job_id
            self._pending_sources[job_id] = source
            self._executor.submit(self._run, job_id)
            return record.to_public(), True

    # ------------------------------------------------------------------ 执行
    def _update(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            for key, value in fields.items():
                setattr(job, key, value)
            job.updated_at = utc_now()

    def _on_progress(self, job_id: str, pipeline_stage: str, percent: int) -> None:
        stage = _PIPELINE_TO_API_STAGE.get(pipeline_stage, pipeline_stage)
        fields: dict[str, Any] = {"stage": stage, "progress": int(percent)}
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            for key, value in fields.items():
                setattr(job, key, value)
            job.updated_at = utc_now()

    def _run(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            source = self._pending_sources.pop(job_id, None)
        if job is None or source is None:
            return
        started = time.perf_counter()
        job_work = None
        self._update(
            job_id,
            status="running",
            stage="parsing",
            progress=5,
            attempts=1,
            started_at=utc_now(),
            error=None,
            warning=None,
        )
        try:
            # 第二阶段的 ingestion.pipeline 会把 chunks/embedding cache 写到
            # data_dir。检索服务只把这里当作一次性临时目录，成功后删除。
            job_work = self.settings.work_dir / "jobs" / job_id
            job_work.mkdir(parents=True, exist_ok=True)
            result = run_ingest(
                self.settings,
                doc_id=job.doc_id,
                doc_name=job.filename,
                path=source.path,
                version=job.version,
                source_path=job.source_path,
                kb_id=job.kb_id,
                mime=job.mime,
                data_dir=job_work,
                department=job.department,
                progress=lambda stage, percent: self._on_progress(job_id, stage, percent),
                ingest_fn=ingest_document,
            )

            self._update(
                job_id,
                status="succeeded",
                stage="ready",
                progress=100,
                chunk_count=result.chunk_count,
                embedded_count=result.vector_count,
                upserted_count=result.vector_count,
                embedding_model=result.embedding_model,
                collection=result.collection,
                warning=result.fallback_reason or None,
                error=None,
                finished_at=utc_now(),
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            )
            try:
                self.index.refresh()
            except IndexUnavailable as exc:
                # 向量已经写入，不能把成功的入库改写为失败；把降级状态记到 job.warning
                # 与 /health，由编排层决定是否重试搜索侧刷新。
                self._update(job_id, warning=f"向量已写入，但刷新 BM25 快照失败：{exc.message}")
                logger.warning("job %s 刷新索引失败：%s", job_id, exc.message)
        except IngestionError as exc:
            self._update(
                job_id,
                status="failed",
                stage="failed",
                progress=0,
                error={"code": str(exc.code), "message": str(exc)},
                finished_at=utc_now(),
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            )
        except Exception as exc:  # noqa: BLE001 - 任务线程不能静默死掉
            message = f"{type(exc).__name__}: {exc}"
            logger.exception("入库任务失败 job_id=%s", job_id)
            self._update(
                job_id,
                status="failed",
                stage="failed",
                progress=0,
                error={"code": _error_code(str(exc)), "message": message},
                finished_at=utc_now(),
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            )
        finally:
            source.cleanup()
            cleanup_work_dir(job_work)

    def close(self) -> None:
        with self._lock:
            self._closed = True
        self._executor.shutdown(wait=False, cancel_futures=True)
        # 关闭时把尚未执行的临时目录清理掉，避免 /tmp 残留。
        with self._lock:
            pending = list(self._pending_sources.values())
            self._pending_sources.clear()
        for source in pending:
            shutil.rmtree(source.temp_dir, ignore_errors=True) if source.temp_dir else None
