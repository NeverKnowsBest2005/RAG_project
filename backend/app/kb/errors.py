"""入库模块的错误码与异常。

为什么要单独一套：
`backend/app/errors.py` 的 ErrorCode 是**问答链路**的契约错误码（接口规范 §7），
上传接口是 v2 新增的 HTTP 接口，错误语义不同（415/413/409/503），
混进 SSE 错误码表会让成员六的契约测试对不上号。

对外仍然复用同构错误体：``{"error": {"code": "...", "message": "..."}}``，
前端只需要一套解析逻辑。
"""

from __future__ import annotations

from enum import Enum


class KBCode(str, Enum):
    """上传/管理接口的错误码。前端按 code 分支，不解析 message。"""

    KB_INVALID_PARAMS = "KB_INVALID_PARAMS"
    KB_EMPTY_FILE = "KB_EMPTY_FILE"
    KB_UNSUPPORTED_TYPE = "KB_UNSUPPORTED_TYPE"
    KB_FILE_TOO_LARGE = "KB_FILE_TOO_LARGE"
    KB_DOCUMENT_NOT_FOUND = "KB_DOCUMENT_NOT_FOUND"
    KB_DOCUMENT_EXISTS = "KB_DOCUMENT_EXISTS"
    KB_SOURCE_MISSING = "KB_SOURCE_MISSING"
    KB_INDEX_UNAVAILABLE = "KB_INDEX_UNAVAILABLE"
    KB_PARSE_FAILED = "KB_PARSE_FAILED"
    KB_EMBEDDING_FAILED = "KB_EMBEDDING_FAILED"
    KB_VECTOR_WRITE_FAILED = "KB_VECTOR_WRITE_FAILED"


#: 错误码 → HTTP 状态码
HTTP_STATUS: dict[KBCode, int] = {
    KBCode.KB_INVALID_PARAMS: 400,
    KBCode.KB_EMPTY_FILE: 400,
    KBCode.KB_UNSUPPORTED_TYPE: 415,
    KBCode.KB_FILE_TOO_LARGE: 413,
    KBCode.KB_DOCUMENT_NOT_FOUND: 404,
    KBCode.KB_DOCUMENT_EXISTS: 409,
    KBCode.KB_SOURCE_MISSING: 409,
    KBCode.KB_INDEX_UNAVAILABLE: 503,
    KBCode.KB_PARSE_FAILED: 422,
    KBCode.KB_EMBEDDING_FAILED: 502,
    KBCode.KB_VECTOR_WRITE_FAILED: 500,
}


class KBError(Exception):
    """带错误码的入库异常。

    message 会直接进 HTTP 响应，**不许**包含堆栈、绝对路径、API Key。
    """

    def __init__(self, code: KBCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    @property
    def status_code(self) -> int:
        return HTTP_STATUS.get(self.code, 500)

    def to_payload(self) -> dict[str, object]:
        return {"error": {"code": self.code.value, "message": self.message}}

    def to_record(self) -> dict[str, str]:
        """写进 manifest 的失败原因（只留 code/message，不留 traceback）。"""
        return {"code": self.code.value, "message": self.message}


def error_body(code: KBCode | str, message: str) -> dict[str, object]:
    value = code.value if isinstance(code, KBCode) else str(code)
    return {"error": {"code": value, "message": message}}
