"""错误码与统一异常处理（v2.0）。

约定（接口规范 §6）：
- 写出第一帧之前发现的错误 → HTTP 4xx/5xx + 统一 JSON 错误体 ``{"error": {"code","message"}}``；
- 已经开始流式输出后的错误 → 只能下发 ``event: error``（payload 带 fatal），因为 HTTP 状态码改不了了。

v2.0 在 v1.1 基础上补充文档、任务、会话错误码；这些码只用于 HTTP 层，
不进入 ``FATAL_CODES``，避免被 SSE 误判为致命错误。
"""

from __future__ import annotations

from enum import Enum

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class ErrorCode(str, Enum):
    # ---- 开流前：HTTP 400 + JSON body ----
    EMPTY_QUESTION = "EMPTY_QUESTION"
    QUESTION_TOO_LONG = "QUESTION_TOO_LONG"
    INVALID_PARAMS = "INVALID_PARAMS"

    # ---- 平台 API：HTTP 4xx/5xx + JSON body（v2.0）----
    DOC_NOT_FOUND = "DOC_NOT_FOUND"
    DOC_NOT_READY = "DOC_NOT_READY"
    JOB_NOT_FOUND = "JOB_NOT_FOUND"
    SESSION_NOT_FOUND = "SESSION_NOT_FOUND"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    UNSUPPORTED_FILE_TYPE = "UNSUPPORTED_FILE_TYPE"
    MIME_MISMATCH = "MIME_MISMATCH"
    INGEST_UNAVAILABLE = "INGEST_UNAVAILABLE"
    CONTENT_UNAVAILABLE = "CONTENT_UNAVAILABLE"

    # ---- 开流后：SSE error 事件 ----
    LLM_AUTH_ERROR = "LLM_AUTH_ERROR"
    LLM_RATE_LIMIT = "LLM_RATE_LIMIT"
    LLM_TIMEOUT = "LLM_TIMEOUT"
    LLM_UPSTREAM_ERROR = "LLM_UPSTREAM_ERROR"
    TOOL_ARG_INVALID = "TOOL_ARG_INVALID"
    UNKNOWN_TOOL = "UNKNOWN_TOOL"
    MAX_TOOL_ITERATIONS = "MAX_TOOL_ITERATIONS"
    RETRIEVAL_ERROR = "RETRIEVAL_ERROR"
    STREAM_ABORTED = "STREAM_ABORTED"

    #: 仅用于开流前的兜底 500；不允许出现在 SSE 事件里（不在契约错误码表内）
    INTERNAL_ERROR = "INTERNAL_ERROR"


#: 致命错误：发完这条 error 就不会再有 token/done
FATAL_CODES: frozenset[ErrorCode] = frozenset(
    {
        ErrorCode.LLM_AUTH_ERROR,
        ErrorCode.LLM_RATE_LIMIT,
        ErrorCode.LLM_TIMEOUT,
        ErrorCode.LLM_UPSTREAM_ERROR,
        ErrorCode.STREAM_ABORTED,
        ErrorCode.INTERNAL_ERROR,
    }
)

#: 开流前错误（只允许用 HTTP 状态码 + JSON 表达）
PRE_STREAM_CODES: frozenset[ErrorCode] = frozenset(
    {
        ErrorCode.EMPTY_QUESTION,
        ErrorCode.QUESTION_TOO_LONG,
        ErrorCode.INVALID_PARAMS,
    }
)


class LLMError(Exception):
    """模型调用相关异常，携带可被前端识别的错误码与 fatal 标记。"""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        upstream_status: int | None = None,
        fatal: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.upstream_status = upstream_status
        self.fatal = code in FATAL_CODES if fatal is None else fatal

    def to_payload(self) -> dict[str, object]:
        return {"code": self.code.value, "message": self.message, "fatal": self.fatal}


def error_body(code: ErrorCode | str, message: str) -> dict[str, object]:
    """开流前的统一 JSON 错误体：{"error": {"code", "message"}}。"""
    code_value = code.value if isinstance(code, ErrorCode) else str(code)
    return {"error": {"code": code_value, "message": message}}


def from_upstream_status(status: int) -> ErrorCode:
    """把上游 HTTP 状态码收敛成有限枚举，前端按 code 分支即可。"""
    if status in (401, 403):
        return ErrorCode.LLM_AUTH_ERROR
    if status == 429:
        return ErrorCode.LLM_RATE_LIMIT
    if status in (408, 504):
        return ErrorCode.LLM_TIMEOUT
    return ErrorCode.LLM_UPSTREAM_ERROR


def to_http_status(code: ErrorCode) -> int:
    """开流前错误 → HTTP 状态码（契约 §7）。"""
    return {
        ErrorCode.EMPTY_QUESTION: 400,
        ErrorCode.QUESTION_TOO_LONG: 400,
        ErrorCode.INVALID_PARAMS: 400,
        ErrorCode.DOC_NOT_FOUND: 404,
        ErrorCode.DOC_NOT_READY: 409,
        ErrorCode.JOB_NOT_FOUND: 404,
        ErrorCode.SESSION_NOT_FOUND: 404,
        ErrorCode.FILE_TOO_LARGE: 413,
        ErrorCode.UNSUPPORTED_FILE_TYPE: 415,
        ErrorCode.MIME_MISMATCH: 415,
        ErrorCode.INGEST_UNAVAILABLE: 503,
        ErrorCode.CONTENT_UNAVAILABLE: 409,
        ErrorCode.LLM_AUTH_ERROR: 502,
        ErrorCode.LLM_RATE_LIMIT: 429,
        ErrorCode.LLM_TIMEOUT: 504,
        ErrorCode.LLM_UPSTREAM_ERROR: 502,
        ErrorCode.INTERNAL_ERROR: 500,
    }.get(code, 500)


def classify_validation_error(exc: RequestValidationError) -> tuple[ErrorCode, str]:
    """把 pydantic 的校验错误收敛成契约里的 3 个开流前错误码。

    - question 缺失 / 空白（value_error）/ 空串 → EMPTY_QUESTION
    - question 超过 2000 字符 → QUESTION_TOO_LONG
    - 其余（字段类型错、未知非法结构、top_k 越界等）→ INVALID_PARAMS
    """
    for item in exc.errors():
        loc = item.get("loc") or ()
        field = str(loc[-1]) if loc else ""
        error_type = str(item.get("type", ""))
        if field == "question":
            if error_type == "string_too_long":
                return ErrorCode.QUESTION_TOO_LONG, "question 长度不能超过 2000 字符"
            if error_type in {"missing", "string_too_short", "value_error"}:
                return ErrorCode.EMPTY_QUESTION, "question 不能为空"
    return ErrorCode.INVALID_PARAMS, "请求参数不合法"


def _validation_detail(exc: RequestValidationError) -> list[dict[str, str]]:
    detail: list[dict[str, str]] = []
    for item in exc.errors():
        location = ".".join(str(part) for part in item.get("loc", ()))
        detail.append(
            {
                "loc": location,
                "msg": str(item.get("msg", "")),
                "type": str(item.get("type", "")),
            }
        )
    return detail


def register_exception_handlers(app: FastAPI) -> None:
    """注册统一异常处理器，保证前端永远拿到同构的错误体。"""

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        code, message = classify_validation_error(exc)
        return JSONResponse(
            status_code=400,
            content={
                "error": {
                    "code": code.value,
                    "message": message,
                    "detail": _validation_detail(exc),
                }
            },
        )

    @app.exception_handler(LLMError)
    async def handle_llm_error(request: Request, exc: LLMError) -> JSONResponse:
        # 只有「开流前」才会走到这里（例如非流式调试接口里模型直接失败）
        return JSONResponse(
            status_code=to_http_status(exc.code),
            content=error_body(exc.code, exc.message),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content=error_body(ErrorCode.INTERNAL_ERROR, "服务内部错误，请稍后重试"),
        )
