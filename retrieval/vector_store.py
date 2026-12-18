"""Vector store adapters: Chroma when available, durable JSON fallback (M4-04)."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path
from typing import Any

_SAFE = re.compile(r"[^a-zA-Z0-9._-]+")


def collection_name(prefix: str, fingerprint: str) -> str:
    raw = f"{prefix}-{fingerprint}".lower()
    safe = _SAFE.sub("-", raw).strip("-")[:60]
    if not safe or not safe[0].isalnum():
        safe = f"kb-{safe}"[:60]
    return safe


def _cosine(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return dot / norm if norm else 0.0


def _filter_match(metadata: dict[str, Any], filters: dict[str, Any] | None) -> bool:
    if not filters:
        return True
    for key, expected in filters.items():
        if key not in metadata:
            return False
        actual = metadata[key]
        if isinstance(expected, (list, tuple, set)):
            if actual not in expected:
                return False
        elif actual != expected:
            return False
    return True


class BaseVectorStore:
    backend = "base"
    fallback_reason = ""

    def upsert(self, records: list[dict[str, Any]]) -> int: ...
    def delete_document(self, doc_id: str) -> int: ...
    def query(self, embedding: list[float], top_k: int = 10, filters: dict[str, Any] | None = None) -> list[dict[str, Any]]: ...
    def count(self) -> int: ...
    def health(self) -> dict[str, Any]: ...
    def close(self) -> None: ...

    def __enter__(self) -> "BaseVectorStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


class JsonVectorStore(BaseVectorStore):
    backend = "json"

    def __init__(self, path: Path, *, fallback_reason: str = "") -> None:
        self.path = Path(path)
        self.fallback_reason = fallback_reason
        self._records: dict[str, dict[str, Any]] = {}
        if self.path.exists():
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
                self._records = {str(key): value for key, value in payload.get("records", {}).items()}
            except (OSError, ValueError):
                self._records = {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"records": self._records}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def upsert(self, records: list[dict[str, Any]]) -> int:
        for record in records:
            chunk_id = str(record["chunk_id"])
            self._records[chunk_id] = {
                "chunk_id": chunk_id,
                "embedding": [float(value) for value in record["embedding"]],
                "document": str(record.get("document") or ""),
                "metadata": dict(record.get("metadata") or {}),
            }
        self._save()
        return len(records)

    def delete_document(self, doc_id: str) -> int:
        keys = [key for key, value in self._records.items() if value.get("metadata", {}).get("doc_id") == doc_id]
        for key in keys:
            del self._records[key]
        if keys:
            self._save()
        return len(keys)

    def query(self, embedding: list[float], top_k: int = 10, filters: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        scored: list[dict[str, Any]] = []
        for record in self._records.values():
            metadata = record.get("metadata") or {}
            if not _filter_match(metadata, filters):
                continue
            score = _cosine(embedding, record.get("embedding") or [])
            scored.append(
                {
                    "chunk_id": record["chunk_id"],
                    "score": round(max(0.0, min(1.0, score)), 6),
                    "document": record.get("document", ""),
                    "metadata": metadata,
                }
            )
        scored.sort(key=lambda item: item["score"], reverse=True)
        return scored[: max(0, int(top_k))]

    def count(self) -> int:
        return len(self._records)

    def health(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "ok": True,
            "path": str(self.path),
            "count": self.count(),
            "fallback_reason": self.fallback_reason,
        }

    def close(self) -> None:
        """JSON store owns no native handles; provided for a uniform lifecycle."""
        return None


class ChromaVectorStore(BaseVectorStore):
    backend = "chroma"

    def __init__(
        self,
        path: Path,
        collection: str,
        *,
        dimension: int,
        mode: str | None = None,
        host: str | None = None,
        port: int | None = None,
        ssl: bool | None = None,
    ) -> None:
        import chromadb  # type: ignore

        self.path = Path(path)
        self.collection_name = collection
        self.dimension = int(dimension)
        self.mode = (mode or os.getenv("CHROMA_MODE") or "persistent").strip().lower()
        if self.mode in {"http", "remote"}:
            self.mode = "server"
        if self.mode not in {"persistent", "server"}:
            raise ValueError(f"CHROMA_MODE 只支持 persistent / server，收到：{self.mode}")
        self.host = host or os.getenv("CHROMA_HOST") or "localhost"
        self.port = int(port or os.getenv("CHROMA_PORT") or 8000)
        if ssl is None:
            ssl = (os.getenv("CHROMA_SSL") or "").strip().lower() in {"1", "true", "yes", "on"}
        self.ssl = bool(ssl)
        if self.mode == "server":
            # 第三阶段：Chroma 以独立容器运行，客户端只通过 HTTP 查询/写入。
            self._client: Any = chromadb.HttpClient(host=self.host, port=self.port, ssl=self.ssl)
        else:
            self.path.mkdir(parents=True, exist_ok=True)
            self._client = chromadb.PersistentClient(path=str(self.path))
        try:
            self._collection: Any = self._client.get_or_create_collection(
                name=collection,
                metadata={"hnsw:space": "cosine"},
            )
        except Exception:
            self.close()
            raise

    def upsert(self, records: list[dict[str, Any]]) -> int:
        if not records:
            return 0
        # Chroma's native add/upsert batch limit is 5461; keep a conservative
        # cap so a large document cannot fail midway through indexing.
        batch_size = 4000
        for start in range(0, len(records), batch_size):
            batch = records[start : start + batch_size]
            self._collection.upsert(
                ids=[str(record["chunk_id"]) for record in batch],
                embeddings=[[float(value) for value in record["embedding"]] for record in batch],
                documents=[str(record.get("document") or "") for record in batch],
                metadatas=[
                    {key: value for key, value in (record.get("metadata") or {}).items() if value is not None}
                    for record in batch
                ],
            )
        return len(records)

    def delete_document(self, doc_id: str) -> int:
        existing = self._collection.get(where={"doc_id": doc_id}, include=[])
        ids = existing.get("ids", [])
        for start in range(0, len(ids), 1000):
            self._collection.delete(ids=ids[start : start + 1000])
        return len(ids)

    def query(self, embedding: list[float], top_k: int = 10, filters: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        where = None
        if filters:
            clauses = []
            for key, value in filters.items():
                if value is None:
                    continue
                # 检索服务契约使用 doc_ids；Chroma metadata 字段名为 doc_id。
                if key == "doc_ids":
                    key = "doc_id"
                if isinstance(value, (list, tuple, set)):
                    value = {"$in": list(value)}
                clauses.append({key: value})
            if len(clauses) == 1:
                where = clauses[0]
            elif clauses:
                where = {"$and": clauses}
        result = self._collection.query(
            query_embeddings=[embedding],
            n_results=max(1, int(top_k)),
            where=where,
            include=["documents", "metadatas", "distances"],
        )
        ids = (result.get("ids") or [[]])[0]
        documents = (result.get("documents") or [[]])[0]
        metadatas = (result.get("metadatas") or [[]])[0]
        distances = (result.get("distances") or [[]])[0]
        hits: list[dict[str, Any]] = []
        for index, chunk_id in enumerate(ids):
            distance = float(distances[index]) if index < len(distances) else 1.0
            hits.append(
                {
                    "chunk_id": chunk_id,
                    "score": round(max(0.0, min(1.0, 1.0 - distance)), 6),
                    "document": documents[index] if index < len(documents) else "",
                    "metadata": metadatas[index] if index < len(metadatas) else {},
                }
            )
        return hits

    def count(self) -> int:
        return int(self._collection.count())

    def list_chunks(self) -> list[dict[str, Any]]:
        """返回全部片段的平面结构，供 /search 的 BM25 部分在无本地 chunks 文件时使用。"""
        data = self._collection.get(include=["documents", "metadatas"])
        ids = data.get("ids") or []
        documents = data.get("documents") or []
        metadatas = data.get("metadatas") or []
        chunks: list[dict[str, Any]] = []
        for index, chunk_id in enumerate(ids):
            metadata = dict(metadatas[index] or {}) if index < len(metadatas) else {}
            locator = metadata.get("locator")
            if isinstance(locator, str):
                try:
                    metadata["locator"] = json.loads(locator)
                except ValueError:
                    pass
            chunk = dict(metadata)
            chunk["chunk_id"] = str(chunk_id)
            chunk["text"] = documents[index] if index < len(documents) else ""
            chunks.append(chunk)
        return chunks

    def health(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "ok": True,
            "path": str(self.path),
            "collection": self.collection_name,
            "count": self.count(),
            "mode": self.mode,
        }

    def close(self) -> None:
        """Release Chroma native files (important on Windows before temp cleanup)."""
        client = getattr(self, "_client", None)
        self._client = None
        self._collection = None
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001 - close must never mask a result
                pass


def get_vector_store(
    *,
    data_dir: Path,
    collection: str,
    dimension: int,
    backend: str | None = None,
) -> BaseVectorStore:
    selected = (backend or os.getenv("VECTOR_STORE") or "auto").lower()
    chroma_mode = (os.getenv("CHROMA_MODE") or "persistent").lower()
    if chroma_mode in {"http", "remote"}:
        chroma_mode = "server"
    chroma_kwargs = {
        "mode": chroma_mode,
        "host": os.getenv("CHROMA_HOST") or "localhost",
        "port": int(os.getenv("CHROMA_PORT") or 8000),
        "ssl": (os.getenv("CHROMA_SSL") or "").lower() in {"1", "true", "yes", "on"},
    }
    if selected in {"chroma", "auto"}:
        try:
            return ChromaVectorStore(data_dir / "chroma", collection, dimension=dimension, **chroma_kwargs)
        except Exception as exc:  # noqa: BLE001 - optional dependency or native failure
            # 服务端模式不能悄悄退回 JSON：检索服务需要把 Chroma 不可用报告为
            # degraded，而不是对用户假装“向量检索正常”。
            if chroma_mode == "server":
                raise
            if selected == "chroma":
                return JsonVectorStore(data_dir / "vectors" / f"{collection}.json", fallback_reason=f"chroma unavailable: {type(exc).__name__}")
            return JsonVectorStore(data_dir / "vectors" / f"{collection}.json", fallback_reason=f"chroma unavailable: {type(exc).__name__}")
    if selected in {"json", "local"}:
        return JsonVectorStore(data_dir / "vectors" / f"{collection}.json")
    return JsonVectorStore(data_dir / "vectors" / f"{collection}.json", fallback_reason=f"unknown backend: {selected}")


__all__ = ["BaseVectorStore", "ChromaVectorStore", "JsonVectorStore", "collection_name", "get_vector_store"]
