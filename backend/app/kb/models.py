from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class DocStatus(str, Enum):
    PENDING = "pending"
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"


class DocumentError(BaseModel):
    code: str
    message: str


class DocumentRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    doc_id: str
    doc_name: str
    file_type: str
    size_bytes: int = Field(ge=0)
    sha256: str
    status: DocStatus = DocStatus.PENDING
    chunk_count: int = Field(default=0, ge=0)
    error: DocumentError | None = None
    source_path: str
    collection: str = ""
    embedding_provider: str = ""
    embedding_model: str = ""
    embedding_dim: int = 0
    elapsed_ms: int = 0
    version: int = Field(default=1, ge=1)
    created_at: str = ""
    updated_at: str = ""


class UploadResponse(BaseModel):
    doc_id: str
    doc_name: str
    status: DocStatus
    duplicate: bool = False
    chunk_count: int = 0
    source_path: str = ""
    message: str = ""


class DocumentListResponse(BaseModel):
    items: list[DocumentRecord] = Field(default_factory=list)
    total: int = 0
    limit: int = 50
    offset: int = 0
    counts: dict[str, int] = Field(default_factory=dict)


class DeleteResponse(BaseModel):
    doc_id: str
    doc_name: str
    deleted_chunks: int = 0
    deleted_file: bool = False


class EmbeddingInfo(BaseModel):
    provider: str
    model: str
    dim: int
    remote: bool


class KBStatsResponse(BaseModel):
    collection: str
    embedding: EmbeddingInfo
    documents: dict[str, int] = Field(default_factory=dict)
    chunks_in_store: int = 0
    data_dir: str = ""
    vector_store: Literal["chroma", "unavailable"] = "chroma"


class ReindexResponse(BaseModel):
    doc_id: str
    status: DocStatus
    message: str = ""
