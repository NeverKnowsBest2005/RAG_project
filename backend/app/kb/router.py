"""知识库上传/管理 HTTP 接口（v2 · 成员二）。

接口清单
--------
| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/kb/documents` | 上传文档（multipart），默认异步入库，202 |
| GET | `/api/kb/documents` | 文档列表 + 状态，支持按状态过滤、分页 |
| GET | `/api/kb/documents/{doc_id}` | 单篇状态（前端轮询这个） |
| DELETE | `/api/kb/documents/{doc_id}` | 删除文档及其向量 |
| POST | `/api/kb/documents/{doc_id}/reindex` | 用已存原文重建索引 |
| GET | `/api/kb/stats` | 集合/向量化/文档计数，联调排障用 |

三个刻意的设计
--------------
1. **上传默认异步**：解析 + embedding 可能要几秒，同步等待会让前端上传转圈到超时。
   返回 202 + `doc_id`，前端轮询 `GET /api/kb/documents/{doc_id}` 看状态。
   调试和自动化测试可以加 `?sync=true` 走同步。
2. **错误体与问答接口同构**：`{"error": {"code", "message"}}`，前端一套解析逻辑。
3. **不需要新开进程**：路由挂在现有 FastAPI app 上（见 `main.py` 两行改动）。
"""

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

#: 读上传流时的分片大小
_READ_CHUNK = 1024 * 1024


async def _read_limited(file: UploadFile, limit_bytes: int) -> bytes:
    """边读边计数，超限立刻中断 —— 不把 100MB 全读进内存再判断。"""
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
    """后台任务：跑在 Starlette 的线程池里，不阻塞事件循环。"""
    try:
        _pipeline().ingest(doc_id, data=data)
    except Exception:  # noqa: BLE001 - 后台任务抛异常没人接，必须自己记录
        logger.exception("后台入库任务失败 doc_id=%s", doc_id)


@router.post(
    "/documents",
    status_code=202,
    response_model=UploadResponse,
    summary="上传文档并触发入库（默认异步）",
)
async def upload_document(
    background: BackgroundTasks,
    file: UploadFile = File(..., description="待入库文档：.md/.txt（.pdf/.docx 需装可选依赖）"),
    overwrite: bool = Query(False, description="同名且已入库时是否覆盖"),
    sync: bool = Query(False, description="true 时同步完成入库，便于测试/调试"),
) -> UploadResponse:
    cfg = _pipeline().cfg
    data = await _read_limited(file, cfg.max_file_bytes)
    if not data:
        raise KBError(KBCode.KB_EMPTY_FILE, "文件内容为空")

    pipeline = _pipeline()
    response, record, pending = await run_in_threadpool(
        lambda: pipeline.upload(
            filename=file.filename,
            data=data,
            overwrite=overwrite,
            sync=sync,
        )
    )
    if pending is not None:
        background.add_task(_run_background_ingest, record.doc_id, pending)
    return response


@router.get(
    "/documents",
    response_model=DocumentListResponse,
    summary="文档列表与入库状态",
)
async def list_documents(
    status: Literal["pending", "indexing", "ready", "failed"] | None = Query(
        default=None, description="按状态过滤"
    ),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> DocumentListResponse:
    pipeline = _pipeline()
    items, total, counts = await run_in_threadpool(
        lambda: pipeline.store.list(
            status=DocStatus(status) if status else None,
            limit=limit,
            offset=offset,
        )
    )
    return DocumentListResponse(items=items, total=total, limit=limit, offset=offset, counts=counts)


@router.get("/stats", response_model=KBStatsResponse, summary="知识库统计（联调排障）")
async def stats() -> KBStatsResponse:
    return await run_in_threadpool(_pipeline().stats)


@router.get(
    "/documents/{doc_id}",
    response_model=DocumentRecord,
    summary="单篇文档的入库状态",
)
async def get_document(doc_id: str) -> DocumentRecord:
    record = await run_in_threadpool(_pipeline().store.get, doc_id)
    if record is None:
        raise KBError(KBCode.KB_DOCUMENT_NOT_FOUND, "文档不存在或已被删除")
    return record


@router.delete(
    "/documents/{doc_id}",
    response_model=DeleteResponse,
    summary="删除文档及其向量索引",
)
async def delete_document(
    doc_id: str,
    purge_file: bool = Query(True, description="是否同时删除已保存的原文"),
) -> DeleteResponse:
    return await run_in_threadpool(lambda: _pipeline().delete(doc_id, purge_file=purge_file))


@router.post(
    "/documents/{doc_id}/reindex",
    status_code=202,
    response_model=ReindexResponse,
    summary="用已保存的原文重建索引",
)
async def reindex_document(
    doc_id: str,
    background: BackgroundTasks,
    sync: bool = Query(False, description="true 时同步重建"),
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
    """把 KBError 统一转成 `{"error": {"code","message"}}`。"""

    @app.exception_handler(KBError)
    async def handle_kb_error(request: Request, exc: KBError) -> JSONResponse:  # noqa: ARG001
        logger.info("知识库接口错误 %s：%s", exc.code.value, exc.message)
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
