"""独立检索服务（FastAPI）——成员三 S3-01/S3-03/S3-04。

接口范围：

* ``GET  /health``                    —— 进程存活即 200，用 status 表达 Chroma 降级
* ``POST /search``                    —— 混合检索，字段兼容 v2 CitationRef
* ``POST /ingest``                    —— 202 异步入库；path 或 object_key
* ``GET  /ingest/jobs/{job_id}``      —— 任务状态
* ``GET  /stats``                     —— collection / 向量 / 文档计数
* ``POST /delete_by_doc``             —— 幂等删除某文档的全部向量

除 /health 外都需要 ``X-Retrieval-Token``。服务只读 Chroma 与只读原文，
不直接读写 MySQL。
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from . import CONTRACT_VERSION, __version__
from .config import Settings, get_settings
from .index import IndexUnavailable, RetrievalIndex
from .jobs import JobManager
from .schemas import DeleteByDocRequest, IngestRequest, SearchRequest
from .sources import PreparedSource, SourceError, materialize_source

logger = logging.getLogger("retrieval_service")


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def create_app(settings: Settings | None = None) -> FastAPI:
    """构造应用；显式传入 settings 以便单元测试完全隔离配置。"""
    cfg = settings or get_settings()
    index = RetrievalIndex(cfg)
    jobs = JobManager(cfg, index)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        logging.basicConfig(
            level=getattr(logging, cfg.log_level, logging.INFO),
            format="%(asctime)s %(levelname)s %(name)s %(message)s",
        )
        logger.info(
            "rag-retrieval %s 启动：contract=%s chroma_mode=%s host=%s:%s embedding=%s",
            __version__,
            CONTRACT_VERSION,
            cfg.chroma_mode,
            cfg.chroma_host,
            cfg.chroma_port,
            cfg.embedding_name,
        )
        if not cfg.service_token:
            logger.warning("RETRIEVAL_SERVICE_TOKEN 未配置：服务将启动，但除 /health 外的接口返回 503")
        # 不阻塞启动：Chroma 可能比检索服务晚几秒起来，第一次 /health 或 /search
        # 会按需建立连接；start.ps1 只等待 /health，不需要在 lifespan 中重试。
        yield
        jobs.close()

    application = FastAPI(
        title="RAG Retrieval Service",
        version=__version__,
        description="成员三交付：Chroma Server 化的独立混合检索服务",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    application.state.index = index
    application.state.jobs = jobs
    application.state.settings = cfg

    def require_token(
        x_retrieval_token: str | None = Header(default=None, alias="X-Retrieval-Token"),
    ) -> None:
        if not cfg.service_token:
            raise _error(
                503,
                "RETRIEVAL_TOKEN_NOT_CONFIGURED",
                "检索服务未配置 RETRIEVAL_SERVICE_TOKEN，拒绝所有受保护请求",
            )
        if not x_retrieval_token or not secrets.compare_digest(x_retrieval_token, cfg.service_token):
            raise _error(401, "RETRIEVAL_AUTH_REQUIRED", "缺少或错误的 X-Retrieval-Token")

    @application.exception_handler(HTTPException)
    async def _http_exception_handler(_: Request, exc: HTTPException) -> JSONResponse:
        detail = exc.detail
        if isinstance(detail, dict) and "code" in detail:
            error = detail
        else:
            error = {"code": f"HTTP_{exc.status_code}", "message": str(detail)}
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": error},
            headers=getattr(exc, "headers", None),
        )

    @application.get("/health", summary="健康检查（存活即 200）")
    async def health() -> dict[str, Any]:
        probe = await asyncio.to_thread(index.health)
        body: dict[str, Any] = {
            "status": "ok" if probe.get("ok") else "degraded",
            "ok": bool(probe.get("ok")),
            "contract_version": CONTRACT_VERSION,
            "service": "retrieval",
            "version": __version__,
            "chroma": probe.get("chroma", "unavailable"),
            "collections": probe.get("collections", 0),
            "embedding": probe.get("embedding", cfg.embedding_name),
            "chroma_mode": probe.get("chroma_mode", cfg.chroma_mode),
            "vectors": probe.get("vectors"),
        }
        if not probe.get("ok") and probe.get("error"):
            body["error"] = probe["error"]
        return body

    @application.post("/search", dependencies=[Depends(require_token)], summary="混合检索")
    async def search(req: SearchRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(index.search, req)
        except IndexUnavailable as exc:
            raise _error(503, exc.code, exc.message) from exc
        except Exception as exc:  # noqa: BLE001 - 对调用方始终返回结构化错误
            logger.exception("检索失败")
            raise _error(503, "SEARCH_FAILED", f"检索服务异常：{type(exc).__name__}: {exc}") from exc

    @application.post("/ingest", dependencies=[Depends(require_token)], status_code=202, summary="提交异步入库任务")
    async def ingest(req: IngestRequest) -> JSONResponse:
        source: PreparedSource | None = None
        try:
            source = await asyncio.to_thread(materialize_source, req, cfg)
            public_job, created = jobs.submit(req, source)
            if not created:
                source.cleanup()
            return JSONResponse(
                status_code=202,
                content={
                    "job_id": public_job["job_id"],
                    "stage": public_job["stage"],
                    "status": public_job["status"],
                    "deduplicated": not created,
                },
            )
        except SourceError as exc:
            if source is not None:
                source.cleanup()
            raise _error(exc.status_code, exc.code, exc.message) from exc
        except HTTPException:
            if source is not None:
                source.cleanup()
            raise
        except Exception as exc:  # noqa: BLE001
            if source is not None:
                source.cleanup()
            logger.exception("提交入库任务失败")
            raise _error(500, "INGEST_SUBMIT_FAILED", f"{type(exc).__name__}: {exc}") from exc

    @application.get(
        "/ingest/jobs/{job_id}",
        dependencies=[Depends(require_token)],
        summary="查询入库任务进度",
    )
    async def ingest_job(job_id: str) -> dict[str, Any]:
        job = jobs.get(job_id)
        if job is None:
            raise _error(404, "JOB_NOT_FOUND", f"入库任务不存在：{job_id}")
        return job

    @application.get("/stats", dependencies=[Depends(require_token)], summary="向量库统计")
    async def stats() -> dict[str, Any]:
        try:
            result = await asyncio.to_thread(index.stats)
        except Exception as exc:  # noqa: BLE001
            logger.exception("读取统计失败")
            raise _error(503, "STATS_UNAVAILABLE", f"{type(exc).__name__}: {exc}") from exc
        result["contract_version"] = CONTRACT_VERSION
        return result

    @application.post("/delete_by_doc", dependencies=[Depends(require_token)], summary="幂等删除文档向量")
    async def delete_by_doc(req: DeleteByDocRequest) -> dict[str, Any]:
        try:
            deleted = await asyncio.to_thread(index.delete_by_doc, req.doc_id)
            # 删除后允许同样内容的原文再次 /ingest；否则内存幂等键会让重传命中
            # 旧的 succeeded job，而实际向量已经在删除时没了。
            forgotten = jobs.forget_document(req.doc_id)
            return {"ok": True, "doc_id": req.doc_id, "deleted": deleted}
        except Exception as exc:  # noqa: BLE001
            logger.exception("删除文档向量失败")
            raise _error(503, "VECTOR_DELETE_FAILED", f"{type(exc).__name__}: {exc}") from exc

    return application


app = create_app()
