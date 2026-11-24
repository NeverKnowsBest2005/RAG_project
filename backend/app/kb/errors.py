from __future__ import annotations

from enum import Enum


class KBCode(str, Enum):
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
        return {"code": self.code.value, "message": self.message}
