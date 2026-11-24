from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, FastAPI, File, Query, Request, UploadFile
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .errors import KBCode, KBError
from .models import (
    DeleteResponse,
    DocStatus,
    DocumentListResponse,
    DocumentRecord,
    KBStatsResponse,
    ReindexResponse,
    UploadResponse,
)
from .pipeline import IngestPipeline

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/kb", tags=["knowledge-base"])
_READ_CHUNK = 1024 * 1024


async def _read_limited(file: UploadFile, limit_bytes: int) -> bytes:
    buffers: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(_READ_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > limit_bytes:
            raise KBError(KBCode.KB_FILE_TOO_LARGE, "文件超过大小上限")
        buffers.append(chunk)
    return b"".join(buffers)


def _pipeline() -> IngestPipeline:
    return IngestPipeline()


def _run_background_ingest(doc_id: str, data: bytes) -> None:
    try:
        _pipeline().ingest(doc_id, data=data)
    except Exception:  # noqa: BLE001
        logger.exception("后台入库任务失败 doc_id=%s", doc_id)


@router.post("/documents", status_code=202, response_model=UploadResponse)
async def upload_document(
    background: BackgroundTasks,
    file: UploadFile = File(...),
    overwrite: bool = Query(False),
    sync: bool = Query(False),
) -> UploadResponse:
    cfg = _pipeline().cfg
    data = await _read_limited(file, cfg.max_file_bytes)
    if not data:
        raise KBError(KBCode.KB_EMPTY_FILE, "文件内容为空")

    pipeline = _pipeline()
    response, record, pending = await run_in_threadpool(
        lambda: pipeline.upload(
            filename=file.filename, data=data, overwrite=overwrite, sync=sync
        )
    )
    if pending is not None:
        background.add_task(_run_background_ingest, record.doc_id, pending)
    return response


@router.get("/documents", response_model=DocumentListResponse)
async def list_documents(
    status: Literal["pending", "indexing", "ready", "failed"] | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> DocumentListResponse:
    pipeline = _pipeline()
    items, total, counts = await run_in_threadpool(
        lambda: pipeline.store.list(
            status=DocStatus(status) if status else None, limit=limit, offset=offset
        )
    )
    return DocumentListResponse(items=items, total=total, limit=limit, offset=offset, counts=counts)


@router.get("/stats", response_model=KBStatsResponse)
async def stats() -> KBStatsResponse:
    return await run_in_threadpool(_pipeline().stats)


@router.get("/documents/{doc_id}", response_model=DocumentRecord)
async def get_document(doc_id: str) -> DocumentRecord:
    record = await run_in_threadpool(_pipeline().store.get, doc_id)
    if record is None:
        raise KBError(KBCode.KB_DOCUMENT_NOT_FOUND, "文档不存在或已被删除")
    return record


@router.delete("/documents/{doc_id}", response_model=DeleteResponse)
async def delete_document(doc_id: str, purge_file: bool = Query(True)) -> DeleteResponse:
    return await run_in_threadpool(lambda: _pipeline().delete(doc_id, purge_file=purge_file))


@router.post("/documents/{doc_id}/reindex", status_code=202, response_model=ReindexResponse)
async def reindex_document(
    doc_id: str, background: BackgroundTasks, sync: bool = Query(False)
) -> ReindexResponse:
    pipeline = _pipeline()
    record, pending = await run_in_threadpool(lambda: pipeline.reindex(doc_id, sync=sync))
    if pending is not None:
        background.add_task(_run_background_ingest, record.doc_id, pending)
    return ReindexResponse(
        doc_id=record.doc_id,
        status=record.status,
        message="已提交重建" if pending is not None else "重建完成",
    )


def register_kb_error_handler(app: FastAPI) -> None:
    @app.exception_handler(KBError)
    async def handle_kb_error(request: Request, exc: KBError) -> JSONResponse:  # noqa: ARG001
        logger.info("知识库接口错误 %s", exc.code.value)
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
