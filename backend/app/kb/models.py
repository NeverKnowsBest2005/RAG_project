"""入库模块的数据模型（对外 JSON 结构）。

字段命名与契约保持一致：`snake_case`、ID 一律字符串、时间用 ISO-8601（UTC）。
`doc_status` 的四种状态就是成员一在页面上要展示的状态：

    pending  → 已接收，排队中
    indexing → 解析 / 切分 / 向量化 / 写库中
    ready    → 可被检索
    failed   → 失败，`error` 里给出原因；索引未被污染
"""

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
    """一篇文档的入库记录，同时作为列表/详情接口的返回体。"""

    model_config = ConfigDict(extra="ignore")

    doc_id: str = Field(..., description="文档稳定 ID（同一文件名恒定，重传不换 ID）")
    doc_name: str = Field(..., description="原始文件名（含扩展名，已做安全过滤）")
    file_type: str = Field(..., description="md / txt / pdf / docx")
    size_bytes: int = Field(..., ge=0)
    sha256: str = Field(..., description="文件内容摘要，用于识别重复上传")
    status: DocStatus = DocStatus.PENDING
    chunk_count: int = Field(default=0, ge=0)
    error: DocumentError | None = None
    source_path: str = Field(..., description="仓库存放路径（正斜杠），引用可追溯的锚点")
    collection: str = ""
    embedding_provider: str = ""
    embedding_model: str = ""
    embedding_dim: int = 0
    elapsed_ms: int = 0
    version: int = Field(default=1, ge=1, description="同名文档重传时自增")
    created_at: str = ""
    updated_at: str = ""

    def is_ready(self) -> bool:
        return self.status is DocStatus.READY


class UploadResponse(BaseModel):
    """POST /api/kb/documents 的返回体（202）。"""

    doc_id: str
    doc_name: str
    status: DocStatus
    duplicate: bool = Field(default=False, description="true 表示内容未变，直接复用已有索引")
    chunk_count: int = 0
    source_path: str = ""
    message: str = ""


class DocumentListResponse(BaseModel):
    items: list[DocumentRecord] = Field(default_factory=list)
    total: int = 0
    limit: int = 50
    offset: int = 0
    counts: dict[str, int] = Field(default_factory=dict, description="各状态文档数")


class DeleteResponse(BaseModel):
    doc_id: str
    doc_name: str
    deleted_chunks: int = 0
    deleted_file: bool = False


class EmbeddingInfo(BaseModel):
    provider: str
    model: str
    dim: int
    remote: bool = Field(..., description="false 表示走的是离线 hash 向量，只适合联调/演示")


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
