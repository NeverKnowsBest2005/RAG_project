"""检索服务对外请求模型（契约 v3.0 §7.7 / §5.3）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class SearchFilters(BaseModel):
    model_config = ConfigDict(extra="ignore")

    department: list[str] | None = None
    doc_ids: list[str] | None = None

    @field_validator("department", mode="before")
    @classmethod
    def _department_as_list(cls, value):
        if isinstance(value, str):
            return [value]
        return value


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    query: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=50)
    mode: Literal["hybrid", "vector", "keyword", "bm25"] = "hybrid"
    kb_id: str = Field(default="default", min_length=1, max_length=64)
    filters: SearchFilters = Field(default_factory=SearchFilters)

    @field_validator("query")
    @classmethod
    def _strip_query(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("query 不能为空白")
        return value


class IngestRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    doc_id: str = Field(..., min_length=1, max_length=128)
    kb_id: str = Field(default="default", min_length=1, max_length=64)
    department: str = Field(default="public", min_length=1, max_length=32)
    version: int = Field(default=1, ge=1)
    source_path: str | None = Field(default=None, max_length=1000)
    path: str | None = Field(default=None, max_length=1000)
    object_key: str | None = Field(default=None, max_length=1000)
    filename: str | None = Field(default=None, max_length=255)
    mime: str | None = Field(default=None, max_length=128)
    sha256: str | None = Field(default=None, min_length=64, max_length=64)
    retry: bool = False

    @field_validator("doc_id", "department")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("字段不能为空白")
        return value

    @model_validator(mode="after")
    def _one_source(self) -> "IngestRequest":
        if self.object_key:
            # object_key 是实际来源；此时 source_path 仅作为引用里的展示路径。
            if self.path:
                raise ValueError("object_key 与 path 不能同时提供")
            return self
        sources = [self.path, self.source_path]
        if sum(1 for item in sources if item) != 1:
            raise ValueError("必须提供 object_key，或 path / source_path 二选一")
        return self

    @property
    def path_value(self) -> str | None:
        return None if self.object_key else (self.path or self.source_path)


class DeleteByDocRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    doc_id: str = Field(..., min_length=1, max_length=128)
    kb_id: str = Field(default="default", min_length=1, max_length=64)

    @field_validator("doc_id")
    @classmethod
    def _strip_doc_id(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("doc_id 不能为空白")
        return value
