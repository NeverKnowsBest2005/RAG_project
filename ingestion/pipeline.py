"""Ingestion pipeline: parse → chunk → embed → upsert (M4-05)."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from ingestion.chunker_v2 import chunk_document
from ingestion.embedding import (
    EmbeddingCache,
    EmbeddingProvider,
    content_hash,
    get_embedding_provider,
)
from ingestion.parsers import ParseError, ParsedDocument, parse_document
from retrieval.vector_store import collection_name, get_vector_store

Progress = Callable[[str, int], None]
REPO_ROOT = Path(__file__).resolve().parents[1]


class IngestionError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False, warnings: list[str] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.warnings = warnings or []


@dataclass
class IngestResult:
    chunk_count: int
    embedding_model: str
    chunks_path: str
    vector_count: int = 0
    collection: str = ""
    warnings: list[str] = field(default_factory=list)
    fallback: bool = False
    fallback_reason: str = ""
    page_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def __getitem__(self, key: str) -> Any:
        return self.to_dict()[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.to_dict().get(key, default)


def _relative(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


def _report(progress: Progress | None, stage: str, percent: int) -> None:
    if progress:
        progress(stage, percent)


def _write_chunks(path: Path, chunks: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.part")
    tmp.write_text(json.dumps(chunks, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def ingest_document(
    *,
    doc_id: str,
    doc_name: str,
    path: Path,
    version: int = 1,
    source_path: str | None = None,
    data_dir: Path | None = None,
    kb_id: str = "default",
    mime: str = "",
    progress: Progress | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    vector_backend: str | None = None,
    department: str = "public",
) -> IngestResult:
    """Run the complete ingestion pipeline; never leaves a ready document half-indexed."""
    target = Path(path)
    data = Path(data_dir or os.getenv("APP_DATA_DIR") or "data")
    source = source_path or _relative(target)
    chunks_path = data / "chunks" / f"{doc_id}.json"
    warnings: list[str] = []
    vector_store = None
    collection = ""
    provider = embedding_provider

    try:
        _report(progress, "parsing", 10)
        try:
            parsed: ParsedDocument = parse_document(target)
        except ParseError as exc:
            raise IngestionError(exc.code, exc.message, retryable=exc.retryable) from exc
        warnings.extend(parsed.warnings)
        if not parsed.text.strip():
            message = "扫描 PDF 没有文本层，需要 OCR" if "OCR_REQUIRED" in parsed.warnings else "文档没有可提取的文本"
            raise IngestionError("EMPTY_CONTENT", message, warnings=warnings)

        _report(progress, "chunking", 40)
        chunks = chunk_document(
            parsed,
            doc_id=doc_id,
            doc_name=doc_name,
            version=version,
            source_path=source,
        )
        if not chunks:
            raise IngestionError("EMPTY_CONTENT", "文档切分后没有有效片段", warnings=warnings)

        _report(progress, "embedding", 65)
        provider = provider or get_embedding_provider()
        cache = EmbeddingCache(data / "embedding_cache.json")
        hashes = [chunk["content_sha256"] for chunk in chunks]
        cached = cache.get_many([f"{provider.fingerprint}:{value}" for value in hashes])
        missing = [
            chunk for chunk in chunks
            if f"{provider.fingerprint}:{chunk['content_sha256']}" not in cached
        ]
        if missing:
            vectors = provider.embed_texts([chunk["text"] for chunk in missing])
            if len(vectors) != len(missing):
                raise IngestionError("EMBEDDING_FAILED", "Embedding 返回数量与片段数量不一致", retryable=True)
            for chunk, vector in zip(missing, vectors):
                cached[f"{provider.fingerprint}:{chunk['content_sha256']}"] = vector
            cache.put_many(cached)

        collection = collection_name("kb", provider.fingerprint)
        vector_store = get_vector_store(
            data_dir=data,
            collection=collection,
            dimension=provider.dimension,
            backend=vector_backend,
        )
        records = []
        for chunk in chunks:
            metadata = {
                "doc_id": doc_id,
                "doc_name": doc_name,
                "kb_id": kb_id,
                "department": department,
                "version": int(version),
                "chunk_index": int(chunk["chunk_index"]),
                "source_path": source,
                "start_line": chunk.get("start_line"),
                "end_line": chunk.get("end_line"),
                "page_no": chunk.get("page_no"),
                "mime": mime,
                "locator": json.dumps(chunk.get("locator") or {}, ensure_ascii=False),
                "content_sha256": chunk["content_sha256"],
            }
            records.append(
                {
                    "chunk_id": chunk["chunk_id"],
                    "embedding": cached[f"{provider.fingerprint}:{chunk['content_sha256']}"],
                    "document": chunk["text"],
                    "metadata": metadata,
                }
            )

        _report(progress, "indexing", 90)
        # Remove old vectors for the same document so a re-index is idempotent.
        vector_store.delete_document(doc_id)
        vector_store.upsert(records)
        _write_chunks(chunks_path, chunks)
        _report(progress, "ready", 100)
        return IngestResult(
            chunk_count=len(chunks),
            embedding_model=provider.fingerprint,
            chunks_path=_relative(chunks_path),
            vector_count=len(records),
            collection=collection,
            warnings=sorted(set(warnings)),
            fallback=bool(getattr(vector_store, "fallback_reason", "")),
            fallback_reason=str(getattr(vector_store, "fallback_reason", "")),
            page_count=parsed.page_count,
        )
    except IngestionError:
        if vector_store is not None:
            try:
                vector_store.delete_document(doc_id)
            except Exception:  # noqa: BLE001
                pass
        raise
    except Exception as exc:  # noqa: BLE001 - normalize to a business error
        if vector_store is not None:
            try:
                vector_store.delete_document(doc_id)
            except Exception:  # noqa: BLE001
                pass
        raise IngestionError("INGEST_FAILED", f"入库失败：{type(exc).__name__}", retryable=True) from exc
    finally:
        # Chroma keeps native handles open; close per ingest so Windows can
        # remove temporary data directories and tests stay isolated.
        if vector_store is not None:
            try:
                vector_store.close()
            except Exception:  # noqa: BLE001
                pass


__all__ = ["IngestResult", "IngestionError", "ingest_document"]
