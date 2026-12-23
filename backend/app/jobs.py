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

from . import db_factory as db
from .config import get_platform_settings, get_upload_settings
from .ingest import IngestError, ingest_document
from .object_store import get_storage, original_key

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 2
_executor: ThreadPoolExecutor | None = None
_started = False
_stop = threading.Event()
_lock = threading.Lock()
_scheduled: set[str] = set()


def _relative_source_path(path: Path) -> str:
    """引用里展示的仓库相对路径（与 v2 source_path 字段同口径）。"""
    try:
        from .config import REPO_ROOT

        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except (OSError, ValueError):
        return str(path)


def _remote_ingest_payload(
    document: dict, path: Path, object_key: str | None = None
) -> dict:
    """构造 /ingest 载荷：S3 对象优先 object_key；否则用共享路径。"""
    import os

    doc_id = str(document["doc_id"])
    version = int(document.get("version") or 1)
    storage_backend = get_platform_settings().storage_backend
    object_key = (
        object_key
        or document.get("storage_key")
        or document.get("object_key")
    )
    if not object_key and (os.getenv("RETRIEVAL_UPLOAD_SOURCE") or "").lower() == "object":
        object_key = f"{doc_id}/{version}/{path.name}"
    use_object = bool(object_key) and (
        storage_backend == "s3"
        or (os.getenv("RETRIEVAL_UPLOAD_SOURCE") or "").lower() == "object"
    )
    filename = str(document.get("doc_name") or path.name)
    display_path = (
        f"data/uploads/{object_key}" if use_object else _relative_source_path(path)
    )

    payload: dict = {
        "doc_id": doc_id,
        "kb_id": str(document.get("kb_id") or "default"),
        "department": str(document.get("department") or "public"),
        "version": version,
        "filename": filename,
        "mime": str(document.get("mime") or ""),
        "source_path": display_path,
    }
    if use_object:
        payload["object_key"] = str(object_key)
    else:
        # /ingest 的 path/source_path 二选一；用相对仓库根的共享路径。
        payload.pop("source_path")
        payload["path"] = display_path
    return payload


def _run_remote_job(
    job_id: str, doc_id: str, document: dict, path: Path, job: dict, object_key: str | None = None
) -> str:
    """尝试把入库交给 rag-retrieval。返回 success / failed / unavailable。"""
    from .retrieval_client import (
        RetrievalServiceError,
        client_from_settings,
        remote_enabled,
        wait_for_ingest,
    )

    if not remote_enabled():
        return "unavailable"
    attempt = int(job.get("attempts") or 0) + 1
    db.update_document(doc_id, status="processing", error_code=None, error_message=None)
    db.update_job(
        job_id,
        status="processing",
        stage="queued",
        progress=5,
        attempts=attempt,
        error_code=None,
        error_message=None,
    )
    try:
        client = client_from_settings()
        submitted = client.submit_ingest(
            _remote_ingest_payload(document, path, object_key)
        )
        remote_id = str(submitted.get("job_id") or "")
        if not remote_id:
            raise RetrievalServiceError(
                "检索服务 /ingest 未返回 job_id", code="RETRIEVAL_BAD_RESPONSE"
            )

        def on_progress(remote_job: dict) -> None:
            if remote_job.get("status") in {"succeeded", "failed"}:
                return
            db.update_job(
                job_id,
                status="processing",
                stage=str(remote_job.get("stage") or "parsing"),
                progress=int(remote_job.get("progress") or 0),
                attempts=attempt,
                error_code=None,
                error_message=None,
            )
            db.update_document(doc_id, status="processing")

        final = wait_for_ingest(remote_id, progress_cb=on_progress, client=client)
    except RetrievalServiceError as exc:
        logger.warning("远端入库不可用，回退本地入库 job_id=%s：%s", job_id, exc)
        return "unavailable"
    except Exception:  # noqa: BLE001
        logger.exception("远端入库调用异常 job_id=%s", job_id)
        return "unavailable"

    if final.get("status") == "failed":
        error = final.get("error") or {}
        code = str(error.get("code") or "INGEST_FAILED")
        message = str(error.get("message") or "检索服务入库失败")
        _fail(job_id, doc_id, code, message)
        return "failed"

    db.update_document(
        doc_id,
        status="ready",
        chunk_count=int(final.get("chunk_count") or 0),
        embedding_model=str(final.get("embedding_model") or ""),
        error_code=None,
        error_message=None,
    )
    db.update_job(
        job_id,
        status="ready",
        stage="ready",
        progress=100,
        attempts=attempt,
        error_code=None,
        error_message=None,
    )
    logger.info(
        "远端入库成功 job_id=%s remote_job_id=%s chunks=%s",
        job_id,
        final.get("job_id"),
        final.get("chunk_count"),
    )
    return "success"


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
    document = db.get_document(doc_id)
    kb_id = str((document or {}).get("kb_id") or "default")
    try:
        # 原文件在对象存储里（local 后端就是 data/uploads/{doc_id}/）。
        get_storage().delete_prefix(doc_id)
        chunks = settings.data_dir / "chunks" / f"{doc_id}.json"
        if chunks.exists():
            chunks.unlink()
    except OSError as exc:
        _fail(job["job_id"], doc_id, "DELETE_FAILED", f"清理文件失败：{exc}")
        return

    # 3.4：远端检索启用时调用检索服务 delete_by_doc；失败只标任务失败，
    # 文档元数据已经软删，用户视角保持已删除。
    try:
        from .retrieval_client import (
            RetrievalServiceError,
            client_from_settings,
            remote_enabled,
        )

        if remote_enabled():
            try:
                client_from_settings().delete_by_doc(doc_id, kb_id)
            except RetrievalServiceError as exc:
                logger.warning("检索服务删除向量失败 doc_id=%s：%s", doc_id, exc)
                db.update_job(
                    job["job_id"],
                    status="failed",
                    stage="failed",
                    progress=0,
                    error_code="VECTOR_DELETE_FAILED",
                    error_message=exc.message,
                )
                if document is not None:
                    db.update_document(
                        doc_id,
                        error_code="VECTOR_DELETE_FAILED",
                        error_message=exc.message,
                    )
                return
    except Exception:  # noqa: BLE001 - 配置异常/本地模式；本地向量清理继续
        logger.exception("调用检索服务删除向量异常 doc_id=%s", doc_id)

    # 本地/回退路径：The vector record is part of the document; remove it with the files.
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

    key = original_key(doc_id)
    if key is None:
        _fail(job_id, doc_id, "DOC_NOT_FOUND", "原文文件不存在，无法入库")
        return

    # S3 后端会先把对象下载到临时文件；local 后端直接返回真实路径。
    path, is_temp = get_storage().materialize(key)
    try:
        # 第三阶段：显式开启远端检索时才走；默认 RETRIEVAL_BACKEND=local 全走旧路径。
        from .retrieval_client import remote_enabled

        if remote_enabled():
            outcome = _run_remote_job(job_id, doc_id, document, path, job, object_key=key)
            if outcome in {"success", "failed"}:
                return
            logger.warning("job_id=%s 远端入库不可用，改用本地 fallback", job_id)
            job = db.get_job(job_id) or job
        _run_ingest(job_id, doc_id, document, path, int(job["attempts"]))
    finally:
        if is_temp:
            path.unlink(missing_ok=True)


def _run_ingest(
    job_id: str, doc_id: str, document: dict, path: Path, attempts: int
) -> None:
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
