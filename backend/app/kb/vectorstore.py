from __future__ import annotations

import logging
import threading
from typing import Any

from .chunker import Chunk
from .config import KBConfig, ensure_dirs, get_kb_config
from .errors import KBCode, KBError

logger = logging.getLogger(__name__)

WRITE_BATCH = 128
_SCALARS = (str, int, float, bool)


def _clean_metadata(raw: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, value in raw.items():
        if value is None:
            continue
        cleaned[key] = value if isinstance(value, _SCALARS) else str(value)
    return cleaned


class ChromaStore:
    def __init__(self, cfg: KBConfig | None = None) -> None:
        self.cfg = ensure_dirs(cfg or get_kb_config())
        self._lock = threading.RLock()
        self._client: Any = None
        self._collection: Any = None

    def _ensure_collection(self) -> Any:
        with self._lock:
            if self._collection is not None:
                return self._collection

            try:
                import chromadb  # type: ignore[import-not-found]
                from chromadb.config import Settings as ChromaSettings  # type: ignore[import-not-found]
            except ImportError as exc:
                raise KBError(
                    KBCode.KB_INDEX_UNAVAILABLE,
                    "未安装 chromadb，请执行 pip install -r backend/requirements.txt",
                ) from exc

            try:
                self._client = chromadb.PersistentClient(
                    path=str(self.cfg.chroma_dir),
                    settings=ChromaSettings(anonymized_telemetry=False, allow_reset=False),
                )
                self._collection = self._get_or_create(self._client)
            except KBError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.exception("初始化 Chroma 失败")
                raise KBError(
                    KBCode.KB_INDEX_UNAVAILABLE,
                    "向量库初始化失败，请检查数据目录权限",
                ) from exc

            return self._collection

    def _get_or_create(self, client: Any) -> Any:
        try:
            return client.get_or_create_collection(
                name=self.cfg.collection, configuration={"hnsw": {"space": "cosine"}}
            )
        except TypeError:
            return client.get_or_create_collection(
                name=self.cfg.collection, metadata={"hnsw:space": "cosine"}
            )

    def upsert(self, chunks: list[Chunk], vectors: list[list[float]]) -> int:
        if len(chunks) != len(vectors):
            raise KBError(KBCode.KB_VECTOR_WRITE_FAILED, "片段数与向量数不一致，已中止写入")
        if not chunks:
            return 0

        collection = self._ensure_collection()
        with self._lock:
            for offset in range(0, len(chunks), WRITE_BATCH):
                batch = chunks[offset : offset + WRITE_BATCH]
                try:
                    collection.upsert(
                        ids=[chunk.chunk_id for chunk in batch],
                        embeddings=vectors[offset : offset + WRITE_BATCH],
                        documents=[chunk.text for chunk in batch],
                        metadatas=[_clean_metadata(chunk.metadata()) for chunk in batch],
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.exception("写入 Chroma 失败 offset=%d", offset)
                    raise KBError(
                        KBCode.KB_VECTOR_WRITE_FAILED, "向量写入失败，请查看后端日志"
                    ) from exc
        return len(chunks)

    def delete_doc(self, doc_id: str) -> int:
        try:
            collection = self._ensure_collection()
        except KBError:
            logger.warning("向量库不可用，跳过删除 doc_id=%s", doc_id)
            return 0

        with self._lock:
            try:
                existing = collection.get(where={"doc_id": doc_id}, include=[])
                count = len(list(existing.get("ids") or []))
                if count:
                    collection.delete(where={"doc_id": doc_id})
                return count
            except Exception:  # noqa: BLE001
                logger.exception("删除向量失败 doc_id=%s", doc_id)
                return 0

    def count(self, where: dict[str, Any] | None = None) -> int:
        try:
            collection = self._ensure_collection()
            if where is None:
                return int(collection.count())
            return len(collection.get(where=where, include=[]).get("ids") or [])
        except KBError:
            return -1
        except Exception:  # noqa: BLE001
            logger.exception("统计向量条数失败")
            return -1

    def ready(self) -> tuple[bool, str]:
        try:
            self._ensure_collection()
            return True, ""
        except KBError as exc:
            return False, exc.message
