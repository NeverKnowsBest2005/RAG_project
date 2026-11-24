"""Chroma 持久化向量库适配器（写入侧）。

分工边界（与成员三约定）
------------------------
* **本文件（成员二）**：负责建集合、写入/覆盖/删除某篇文档的全部向量；
* **成员三**：负责检索（similarity search）、过滤、`hits` 结构；
* 双方共用同一份 collection 名、metadata 字段和 `chunk_id` 规则，
  约定写在 `docs/给成员三-入库数据与Chroma约定.md`。

存储位置
--------
`data/kb/chroma/`（`KB_DATA_DIR` 可改），已进 `.gitignore`。
**不要把向量库提交到仓库**：体积大、且不同机器构建出的向量不可复用。
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Iterable

from .chunker import Chunk
from .config import KBConfig, ensure_dirs, get_kb_config
from .errors import KBCode, KBError

logger = logging.getLogger(__name__)

#: 单次写入条数。Chroma 内部有 batch 上限，128 是稳妥值
WRITE_BATCH = 128

#: metadata 只允许标量；None / list / dict 都会被 Chroma 拒绝
_SCALARS = (str, int, float, bool)


def _clean_metadata(raw: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, value in raw.items():
        if value is None:
            continue
        if isinstance(value, _SCALARS):
            cleaned[key] = value
        else:
            cleaned[key] = str(value)
    return cleaned


class ChromaStore:
    """持久化集合的写入/删除封装。所有方法都是阻塞的，调用方负责放到线程里。"""

    def __init__(self, cfg: KBConfig | None = None) -> None:
        self.cfg = ensure_dirs(cfg or get_kb_config())
        self._lock = threading.RLock()
        self._client: Any = None
        self._collection: Any = None
        self._import_error: str = ""

    # ------------------------------------------------------------- 初始化
    def _ensure_collection(self) -> Any:
        with self._lock:
            if self._collection is not None:
                return self._collection

            try:
                import chromadb  # type: ignore[import-not-found]
                from chromadb.config import Settings as ChromaSettings  # type: ignore[import-not-found]
            except ImportError as exc:
                self._import_error = str(exc)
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
            except Exception as exc:  # noqa: BLE001 - 磁盘/版本/权限都可能炸
                logger.exception("初始化 Chroma 失败")
                raise KBError(
                    KBCode.KB_INDEX_UNAVAILABLE,
                    "向量库初始化失败，请检查数据目录权限或删除 data/kb/chroma 后重试",
                ) from exc

            logger.info(
                "Chroma 就绪：collection=%s path=%s", self.cfg.collection, self.cfg.chroma_dir
            )
            return self._collection

    def _get_or_create(self, client: Any) -> Any:
        """兼容 chromadb 0.5 / 1.x 的 cosine 配置写法。"""
        try:
            return client.get_or_create_collection(
                name=self.cfg.collection,
                configuration={"hnsw": {"space": "cosine"}},
            )
        except TypeError:
            return client.get_or_create_collection(
                name=self.cfg.collection,
                metadata={"hnsw:space": "cosine"},
            )

    # --------------------------------------------------------------- 写入
    def upsert(self, chunks: list[Chunk], vectors: list[list[float]]) -> int:
        """写入/覆盖片段。`chunk_id` 相同即覆盖，因此重建索引是幂等的。"""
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
                    logger.exception("写入 Chroma 失败（offset=%d）", offset)
                    raise KBError(
                        KBCode.KB_VECTOR_WRITE_FAILED,
                        "向量写入失败，请查看后端日志",
                    ) from exc
        return len(chunks)

    # --------------------------------------------------------------- 删除
    def delete_doc(self, doc_id: str) -> int:
        """删除某篇文档的全部片段，返回删除条数。索引不可用时**不抛**，返回 0。"""
        try:
            collection = self._ensure_collection()
        except KBError:
            logger.warning("向量库不可用，跳过删除 doc_id=%s", doc_id)
            return 0

        with self._lock:
            try:
                existing = collection.get(where={"doc_id": doc_id}, include=[])
                ids: Iterable[str] = existing.get("ids") or []
                count = len(list(ids))
                if count:
                    collection.delete(where={"doc_id": doc_id})
                return count
            except Exception:  # noqa: BLE001
                logger.exception("删除向量失败 doc_id=%s", doc_id)
                return 0

    # --------------------------------------------------------------- 统计
    def count(self, where: dict[str, Any] | None = None) -> int:
        try:
            collection = self._ensure_collection()
            if where is None:
                return int(collection.count())
            found = collection.get(where=where, include=[])
            return len(found.get("ids") or [])
        except KBError:
            return -1
        except Exception:  # noqa: BLE001
            logger.exception("统计向量条数失败")
            return -1

    def ready(self) -> tuple[bool, str]:
        """健康检查用：能建集合就算就绪。"""
        try:
            self._ensure_collection()
            return True, ""
        except KBError as exc:
            return False, exc.message
        except Exception as exc:  # noqa: BLE001
            return False, f"{type(exc).__name__}"
