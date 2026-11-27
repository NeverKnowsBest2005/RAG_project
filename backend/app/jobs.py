"""进程内任务队列（M2-03）。

范围：
- 上传/重建索引入队，后台线程按 parsing → chunking → embedding → indexing → ready 推进；
- 删除任务走 deleting 阶段，异步清理原文件/chunk 文件；
- 启动时把 processing 任务恢复为 queued，并重新排队；
- 失败最多尝试 2 次；不可重试错误直接 failed，并在 job/document 上写错误码。

生产环境可替换为 Celery/RQ；本实现保持单进程、零新增依赖，符合当前课程项目边界。
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import db
from .config import get_upload_settings
from .ingest import IngestError, ingest_document

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 2
_executor: ThreadPoolExecutor | None = None
_started = False
_stop = threading.Event()
_lock = threading.Lock()
_scheduled: set[str] = set()


def _document_path(doc_id: str) -> Path | None:
    matches = list(get_upload_settings().upload_dir.glob(f"{doc_id}/original.*"))
    return matches[0] if matches else None


def _set_document_error(doc_id: str, code: str, message: str, *, status: str) -> None:
    db.update_document(
        doc_id,
        status=status,
        error_code=code,
        error_message=message,
    )


def _fail(job_id: str, doc_id: str, code: str, message: str) -> None:
    _set_document_error(doc_id, code, message, status="failed")
    db.update_job(
        job_id,
        status="failed",
        stage="failed",
        progress=0,
        error_code=code,
        error_message=message,
    )


def _run_delete(job: dict) -> None:
    doc_id = str(job["doc_id"])
    settings = get_upload_settings()
    doc_dir = settings.upload_dir / doc_id
    try:
        if doc_dir.exists():
            for path in doc_dir.glob("*"):
                if path.is_file():
                    path.unlink()
            try:
                doc_dir.rmdir()
            except OSError:
                pass
        chunks = settings.data_dir / "chunks" / f"{doc_id}.json"
        if chunks.exists():
            chunks.unlink()
        # The vector record is part of the document; remove it with the files.
        try:
            from ingestion.embedding import get_embedding_provider
            from retrieval.vector_store import collection_name, get_vector_store

            provider = get_embedding_provider()
            store = get_vector_store(
                data_dir=settings.data_dir,
                collection=collection_name("kb", provider.fingerprint),
                dimension=provider.dimension,
            )
            try:
                store.delete_document(doc_id)
            finally:
                store.close()
        except Exception:  # noqa: BLE001 - vector cleanup must not block deletion
            logger.exception("清理文档向量失败 doc_id=%s", doc_id)
    except OSError as exc:
        _fail(job["job_id"], doc_id, "DELETE_FAILED", f"清理文件失败：{exc}")
        return
    db.update_job(
        job["job_id"],
        status="ready",
        stage="deleted",
        progress=100,
        error_code=None,
        error_message=None,
    )


def _run_job(job_id: str) -> None:
    db.init_db()
    job = db.get_job(job_id)
    if job is None or job["status"] in {"ready", "failed", "deleted"}:
        return
    if _stop.is_set():
        return

    if job["stage"] == "deleting":
        _run_delete(job)
        return

    doc_id = str(job["doc_id"])
    document = db.get_document(doc_id)
    if document is None or document["deleted_at"]:
        _fail(job_id, doc_id, "DOC_NOT_FOUND", "文档不存在或已删除")
        return

    path = _document_path(doc_id)
    if path is None:
        _fail(job_id, doc_id, "DOC_NOT_FOUND", "原文文件不存在，无法入库")
        return

    attempts = int(job["attempts"])
    last_error: IngestError | None = None
    while attempts < MAX_ATTEMPTS and not _stop.is_set():
        attempts += 1
        db.update_document(
            doc_id,
            status="processing",
            error_code=None,
            error_message=None,
        )
        db.update_job(
            job_id,
            status="processing",
            stage="parsing",
            progress=5,
            attempts=attempts,
            error_code=None,
            error_message=None,
        )

        def report(stage: str, progress: int) -> None:
            db.update_job(job_id, stage=stage, progress=progress)
            db.update_document(doc_id, status="processing")

        try:
            result = ingest_document(document, path, report)
        except IngestError as exc:
            last_error = exc
            if not exc.retryable:
                _fail(job_id, doc_id, exc.code, exc.message)
                return
            if attempts >= MAX_ATTEMPTS:
                _fail(job_id, doc_id, exc.code, exc.message)
                return
            db.update_document(
                doc_id,
                status="queued",
                error_code=exc.code,
                error_message=exc.message,
            )
            db.update_job(
                job_id,
                status="queued",
                stage="queued",
                progress=0,
                error_code=exc.code,
                error_message=exc.message,
            )
            continue
        except Exception as exc:  # 未预期异常不允许把任务永远卡在 processing
            logger.exception("入库任务异常 job_id=%s", job_id)
            last_error = IngestError(
                "INGEST_INTERNAL_ERROR",
                f"入库内部错误：{type(exc).__name__}",
                retryable=True,
            )
            if attempts >= MAX_ATTEMPTS:
                _fail(job_id, doc_id, last_error.code, last_error.message)
                return
            db.update_job(
                job_id,
                status="queued",
                stage="queued",
                progress=0,
                error_code=last_error.code,
                error_message=last_error.message,
            )
            continue

        db.update_document(
            doc_id,
            status="ready",
            chunk_count=int(result["chunk_count"]),
            embedding_model=str(result.get("embedding_model") or ""),
            error_code=None,
            error_message=None,
        )
        db.update_job(
            job_id,
            status="ready",
            stage="ready",
            progress=100,
            error_code=None,
            error_message=None,
        )
        return

    if _stop.is_set():
        # 进程正在退出：把任务留在 queued，下次启动 recover 后继续。
        db.update_job(job_id, status="queued", stage="queued", progress=0)
        return

    code = last_error.code if last_error else "INGEST_INTERNAL_ERROR"
    message = last_error.message if last_error else "入库失败"
    _fail(job_id, doc_id, code, message)


def _run_safe(job_id: str) -> None:
    try:
        _run_job(job_id)
    except Exception:
        logger.exception("任务线程未捕获异常 job_id=%s", job_id)
        job = db.get_job(job_id)
        if job is not None and job["status"] not in {"ready", "deleted"}:
            _fail(job_id, str(job["doc_id"]), "INGEST_INTERNAL_ERROR", "任务线程异常")
    finally:
        with _lock:
            _scheduled.discard(job_id)


def start_worker() -> None:
    """启动后台执行器；重复调用安全。"""
    global _executor, _started
    with _lock:
        if _started:
            return
        _stop.clear()
        _executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ingest")
        _started = True

    db.init_db()
    recovered = db.recover_interrupted_jobs()
    for job_id in db.queued_job_ids():
        enqueue_job(job_id)
    if recovered:
        logger.warning("启动时恢复了 %d 个中断的入库任务", recovered)


def stop_worker() -> None:
    """停止接收新任务；已提交任务由线程池收尾。"""
    global _executor, _started
    with _lock:
        _stop.set()
        executor = _executor
        _executor = None
        _started = False
    if executor is not None:
        executor.shutdown(wait=False, cancel_futures=True)


def enqueue_job(job_id: str) -> bool:
    """提交一个任务；重复提交会被去重。工作线程未启动时先启动。"""
    global _started
    if not _started:
        start_worker()
    with _lock:
        executor = _executor
        if executor is None or job_id in _scheduled:
            return False
        _scheduled.add(job_id)
    executor.submit(_run_safe, job_id)
    return True
