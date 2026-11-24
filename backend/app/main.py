"""HTTP 层（v1.1）：只负责收 JSON、校验、拼 SSE 帧、感知断连、发心跳。

不包含任何模型逻辑；模型调用一律经过 agent_bridge → llm。

v1.1 关键点：
- 事件名对齐接口规范：start / token / citation / done / error（不再叫 meta / answer_chunk / sources）
- start 必须第一帧，带 message_id / session_id / contract_version
- citation 只有 refs 非空时才发，载荷是 {"refs": [...]}
- error 事件统一带 fatal；开流后异常只能走 error 事件
- 空闲超过 15s 发 SSE 注释心跳帧（with_heartbeat）
- 新增 GET /health；参数错误 400 + EMPTY_QUESTION / QUESTION_TOO_LONG / INVALID_PARAMS
"""

from __future__ import annotations

import asyncio
import logging
import sys
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

# 控制台代码页不是 UTF-8（例如 cp950 / cp437）时，下面 _print_banner 打印中文
# 会抛 UnicodeEncodeError 直接让应用起不来。这里先兜住，不改变正常终端的行为。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):  # pragma: no cover - 极端环境
            pass

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from . import __version__
from .agent_bridge import run_qa
from .config import (
    check_dependency_versions,
    check_python_version,
    describe_effective_config,
    get_settings,
)
from .platform.db import document_counts, init_db
from .errors import ErrorCode, LLMError, register_exception_handlers
from .platform.routers.documents import router as documents_router
from .platform.routers.jobs import router as jobs_router
from .platform.routers.preferences import router as preferences_router
from .platform.routers.sessions import router as sessions_router
from .llm import aclose_client, init_client
from .schemas import CONTRACT_VERSION, ChatRequest, ChatResponse, CitationRef
from .sse import HEARTBEAT_INTERVAL_SEC, sse_event, with_heartbeat

logger = logging.getLogger(__name__)

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    # 关键：不加这个，经过 Nginx 时前端会「等半天后一次性冒出全部内容」
    "X-Accel-Buffering": "no",
}


def _new_message_id() -> str:
    return f"m-{uuid.uuid4().hex[:8]}"


def _print_banner(settings) -> None:
    print("=" * 56)
    print(f" RAG Chat API v{__version__} 启动自检（契约 v{CONTRACT_VERSION}）")
    for key, value in describe_effective_config(settings).items():
        print(f"  {key:<14}{value}")
    if settings.is_mock:
        print("  提示          未检测到可用密钥，已进入 Mock 模式")
        print("                接口协议与真实模式完全一致，可直接联调前端")
    else:
        print("  提示          已启用真实模型调用")
    print("=" * 56)


@asynccontextmanager
async def lifespan(app: FastAPI):
    check_python_version()
    check_dependency_versions()

    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )
    _print_banner(settings)

    init_db()
    await init_client()
    try:
        yield
    finally:
        await aclose_client()


app = FastAPI(
    title="RAG Chat API",
    version=__version__,
    description="企业知识库问答后端：POST /api/chat（JSON 入参，SSE 流式出参）+ GET /health",
    lifespan=lifespan,
    # 文档与 schema 端点仍关闭；/health 是契约要求的唯一额外 GET 接口
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

_settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_settings.cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
register_exception_handlers(app)
app.include_router(documents_router)
app.include_router(jobs_router)
app.include_router(sessions_router)
app.include_router(preferences_router)


def _kb_loaded() -> bool:
    """知识库是否已加载。

    成员四的检索模块接入前：
    - Mock 模式有内置示例知识，视为已加载（前端联调不受影响）；
    - 真实模式没有索引，如实返回 False。
    """
    return bool(get_settings().is_mock)


def _llm_reachable() -> bool:
    """模型是否可用：Mock 模式恒为 True；真实模式要求密钥与接口地址都配置了。"""
    settings = get_settings()
    if settings.is_mock:
        return True
    return bool(settings.has_key and settings.endpoint)


@app.get("/health", summary="健康检查（契约 v1.1 §12）")
async def health() -> dict:
    settings = get_settings()

    database = "ok"
    documents = {"total": 0, "ready": 0, "processing": 0, "failed": 0}
    try:
        init_db()
        documents = document_counts()
    except Exception:  # noqa: BLE001
        logger.exception("健康检查读取数据库失败")
        database = "error"

    return {
        "status": "ok" if database == "ok" else "degraded",
        "contract_version": CONTRACT_VERSION,
        "kb_loaded": _kb_loaded(),
        "llm_reachable": _llm_reachable(),
        "mode": settings.mode,
        "database": database,
        "vector_store": "disabled",
        "mcp": "disabled",
        "documents": documents,
    }


async def _collect_response(req: ChatRequest, message_id: str, session_id: str) -> ChatResponse:
    """非流式（可选调试接口）：聚合整段答案后一次性返回。"""
    parts: list[str] = []
    refs: list[CitationRef] = []

    async for event in run_qa(req.question, req.history, req.top_k):
        if (
            event.kind == "chunk"
            and event.chunk is not None
            and event.chunk.kind == "content"
        ):
            parts.append(event.chunk.delta)
        elif event.kind == "citation":
            refs = event.refs

    return ChatResponse(
        answer="".join(parts),
        refs=refs,
        message_id=message_id,
        session_id=session_id,
    )


async def _stream_events(
    request: Request,
    req: ChatRequest,
    session_id: str,
    message_id: str,
) -> AsyncIterator[str]:
    """把编排层事件编码为 v1.1 SSE 帧。"""
    yield sse_event(
        "start",
        {
            "message_id": message_id,
            "session_id": session_id,
            "contract_version": CONTRACT_VERSION,
        },
    )

    try:
        async for event in run_qa(req.question, req.history, req.top_k):
            if await request.is_disconnected():
                logger.info("客户端已断开，提前终止生成 session_id=%s", session_id)
                return

            if event.kind == "chunk" and event.chunk is not None:
                if event.chunk.kind == "content":
                    yield sse_event("token", {"delta": event.chunk.delta})
                # 模型层的 tool_call 增量是流式碎片，不对外暴露；
                # 已解析好的工具调用走下面的 kind="tool_call" 统一事件。

            elif event.kind == "tool_call":
                # v1.2：前端据此显示「正在检索知识库…」
                yield sse_event("tool_call", event.tool or {})

            elif event.kind == "tool_result":
                yield sse_event("tool_result", event.tool or {})

            elif event.kind == "error":
                # 非致命错误（工具失败、达到调用上限等）：发出去但流继续
                yield sse_event("error", event.tool or {})

            elif event.kind == "citation":
                # 契约 §4.2：没有引用就不要发 citation，refs 必须非空
                if event.refs:
                    yield sse_event(
                        "citation",
                        {"refs": [ref.model_dump() for ref in event.refs]},
                    )

            elif event.kind == "done":
                finish_reason = (
                    event.chunk.finish_reason if event.chunk is not None else "stop"
                )
                yield sse_event("done", {"finish_reason": finish_reason or "stop"})

    except LLMError as exc:
        logger.warning("模型调用失败 code=%s message=%s", exc.code.value, exc.message)
        yield sse_event("error", exc.to_payload())
    except asyncio.CancelledError:
        logger.info("请求被取消 session_id=%s", session_id)
        raise
    except Exception:  # 兜底：不能让连接静默挂死
        logger.exception("流式输出过程中出现未预期异常 session_id=%s", session_id)
        yield sse_event(
            "error",
            {
                "code": ErrorCode.STREAM_ABORTED.value,
                "message": "服务内部错误，请稍后重试",
                "fatal": True,
            },
        )


@app.post("/api/chat", summary="问答接口（SSE 流式；stream=false 为调试接口）")
async def chat(req: ChatRequest, request: Request):
    session_id = req.effective_session_id or str(uuid.uuid4())
    message_id = _new_message_id()

    if not req.stream:
        return await _collect_response(req, message_id, session_id)

    return StreamingResponse(
        with_heartbeat(
            _stream_events(request, req, session_id, message_id),
            interval=HEARTBEAT_INTERVAL_SEC,
        ),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


if __name__ == "__main__":
    check_python_version()
    import uvicorn

    _cfg = get_settings()
    # 传 app 对象而不是 "app.main:app" 字符串：从仓库根目录 `python -m backend.app.main`
    # 启动时顶层模块名是 backend.app.main，字符串导入会找不到 `app`。
    uvicorn.run(app, host=_cfg.host, port=_cfg.port, reload=False)
