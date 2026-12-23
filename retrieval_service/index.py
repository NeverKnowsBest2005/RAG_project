"""检索服务对第二阶段 ``search_v2`` / Chroma vector_store 的协调层。

算法沿用第二阶段（不重写）：``retrieval.hybrid.search_v2`` 的 BM25-first / 向量兜底，
``HashEmbeddingProvider(dim=256)``，collection 名沿用 ``collection_name("kb", fingerprint)``。

和第二阶段唯一的区别：词汇索引的 chunks 来源是 Chroma Server 中的片段（通过
``ChromaVectorStore.list_chunks()``），而不是本地 ``data/chunks/*.json``。容器里没有
第二阶段的 data 目录，服务重启后也应仅凭 Chroma 卷即可恢复 BM25 语料。
"""

from __future__ import annotations

import importlib.metadata
import json
import logging
import re
import threading
import time
from collections import Counter
from typing import Any

from ingestion.embedding import get_embedding_provider
from retrieval.hybrid import search_v2
from retrieval.vector_store import ChromaVectorStore, collection_name

from .config import Settings
from .schemas import SearchRequest

logger = logging.getLogger(__name__)


class IndexUnavailable(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _installed_chroma_version() -> str:
    for package in ("chromadb-client", "chromadb"):
        try:
            return importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            continue
    return "unknown"


def _normalise_version(version: str | None) -> str:
    return str(version or "").strip().split("+", 1)[0]


def _major_version(version: str | None) -> str:
    """取主版本号：计划只要求 Chroma Server 与 client 大版本一致。"""
    match = re.match(r"\s*v?(\d+)", str(version or ""))
    return match.group(1) if match else _normalise_version(version)


def _json_maybe(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return None
    return value


def _locator(raw: dict[str, Any]) -> dict[str, Any] | None:
    locator = _json_maybe(raw.get("locator"))
    if isinstance(locator, dict) and locator.get("type"):
        return locator
    if raw.get("page_no") is not None:
        return {
            "type": "page",
            "page_no": raw.get("page_no"),
            "start_line": raw.get("start_line"),
            "end_line": raw.get("end_line"),
        }
    if raw.get("start_line") is not None:
        return {"type": "line", "start_line": raw.get("start_line"), "end_line": raw.get("end_line")}
    return None


def public_hit(raw: dict[str, Any]) -> dict[str, Any]:
    """从 ``search_v2`` 命中 / Chroma 片段 → 契约 §7.7 的 hits[] 字段。"""
    score = float(raw.get("score") or 0.0)
    score = max(0.0, min(1.0, score))
    chunk_index = raw.get("chunk_index", raw.get("index", 0))
    try:
        chunk_index = int(chunk_index)
    except (TypeError, ValueError):
        chunk_index = 0
    return {
        "chunk_id": str(raw.get("chunk_id") or ""),
        "doc_id": str(raw.get("doc_id") or ""),
        "doc_name": str(raw.get("doc_name") or ""),
        "chunk_index": chunk_index,
        "score": score,
        "source_path": str(raw.get("source_path") or raw.get("doc_name") or ""),
        "start_line": raw.get("start_line"),
        "end_line": raw.get("end_line"),
        "page_no": raw.get("page_no"),
        "locator": _locator(raw),
        "text": str(raw.get("text") or ""),
    }


class RetrievalIndex:
    """线程安全门面；每次 search 通过 search_v2 使用 Chroma Server。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.RLock()
        self._chunks: list[dict[str, Any]] | None = None
        self._last_error: str | None = None
        self._last_error_code: str | None = None
        self._chroma_version: str | None = None
        self._collections = 0

    # ------------------------------------------------------------------ 装配
    def _provider(self):
        return get_embedding_provider(
            self.settings.embedding_provider, dimension=self.settings.embedding_dim
        )

    def _data_dir(self):
        return self.settings.work_dir / "data"

    def _collection(self) -> str:
        return collection_name("kb", self._provider().fingerprint)

    def new_store(self) -> ChromaVectorStore:
        return ChromaVectorStore(
            self._data_dir() / "chroma",
            self._collection(),
            dimension=self.settings.embedding_dim,
            mode=self.settings.chroma_mode,
            host=self.settings.chroma_host,
            port=self.settings.chroma_port,
            ssl=self.settings.chroma_ssl,
        )

    def _server_version(self) -> str:
        """向真实 Chroma Server 查询其 HTTP API 版本。

        官方镜像的 ``/api/v2/version`` 与 ``HttpClient.get_version()`` 返回的是
        API 版本（Chroma 1.x 为 ``1.0.0``），并不是 pip/镜像包版本；这里用它做
        连通性与主版本兼容检查，展示用的 server 包版本取部署标签
        ``CHROMA_SERVER_VERSION``（默认与镜像 tag 对齐）。
        """
        store = self.new_store()
        try:
            client = store._client
            getter = getattr(client, "get_version", None)
            if not callable(getter):
                raise IndexUnavailable(
                    "CHROMA_VERSION_UNAVAILABLE",
                    "当前 Chroma client 不支持 get_version，无法核对服务端版本",
                )
            version = getter()
            if not version:
                raise IndexUnavailable(
                    "CHROMA_VERSION_UNAVAILABLE", "Chroma Server 未返回版本号"
                )
            return str(version)
        except IndexUnavailable:
            raise
        except Exception as exc:  # 连接失败/协议错误等
            raise IndexUnavailable(
                "INDEX_UNAVAILABLE", f"无法查询 Chroma Server 版本：{type(exc).__name__}: {exc}"
            ) from exc
        finally:
            store.close()

    def _check_version(self) -> str:
        client_version = _installed_chroma_version()
        if self.settings.chroma_mode in {"server", "http", "remote"}:
            api_version = self._server_version()
            if _major_version(api_version) != _major_version(client_version):
                raise IndexUnavailable(
                    "CHROMA_VERSION_MISMATCH",
                    f"Chroma 客户端 {client_version} 与服务端 API {api_version} 主版本不一致，拒绝使用",
                )
            server_version = self.settings.chroma_server_version
        else:
            # 进程内 persistent 模式没有独立 server，版本就是客户端版本。
            server_version = client_version
        self._chroma_version = server_version
        if _major_version(server_version) != _major_version(client_version):
            raise IndexUnavailable(
                "CHROMA_VERSION_MISMATCH",
                f"Chroma 客户端 {client_version} 与服务端 {server_version} 主版本不一致，拒绝使用",
            )
        return server_version

    def _refresh_locked(self) -> None:
        self._check_version()
        store = self.new_store()
        try:
            chunks = store.list_chunks()
            try:
                collections = len(store._client.list_collections())
            except Exception:
                collections = 0
        finally:
            store.close()
        self._chunks = chunks
        self._collections = collections
        self._last_error = None
        self._last_error_code = None

    def refresh(self) -> None:
        """入库/删除后从 Chroma 重新拉取全部片段，重建 BM25 语料。"""
        with self._lock:
            try:
                self._refresh_locked()
            except IndexUnavailable:
                raise
            except Exception as exc:  # Chroma 不可达
                self._last_error = f"{type(exc).__name__}: {exc}"
                self._last_error_code = "INDEX_UNAVAILABLE"
                raise IndexUnavailable("INDEX_UNAVAILABLE", self._last_error) from exc

    # ------------------------------------------------------------------ 检索
    def search(self, req: SearchRequest) -> dict[str, Any]:
        started = time.perf_counter()
        with self._lock:
            if self._chunks is None:
                self._refresh_locked()
            chunks = list(self._chunks or [])
        filters: dict[str, Any] = {}
        if req.filters.department:
            filters["department"] = sorted({item for item in req.filters.department if item})
        if req.filters.doc_ids:
            filters["doc_ids"] = sorted({item for item in req.filters.doc_ids if item})
        mode = "keyword" if req.mode == "bm25" else req.mode
        result = search_v2(
            req.query,
            req.top_k,
            data_dir=self._data_dir(),
            kb_id=req.kb_id,
            filters=filters or None,
            mode=mode,
            chunks_override=chunks,
        )
        hits = [public_hit(item) for item in result.get("hits", [])]
        response: dict[str, Any] = {
            "hits": hits,
            "total": len(hits),
            "mode": result.get("mode") or mode,
            "took_ms": int((time.perf_counter() - started) * 1000),
        }
        if result.get("fallback"):
            response["degraded"] = str(result.get("fallback_reason") or "vector unavailable; BM25 only")
        return response

    # ------------------------------------------------------------------ 维护
    def delete_by_doc(self, doc_id: str) -> int:
        store = self.new_store()
        try:
            deleted = store.delete_document(doc_id)
        finally:
            store.close()
        # 删除 0 条也要刷新，保证幂等语义。
        try:
            self.refresh()
        except Exception as exc:
            logger.warning("delete_by_doc 后刷新索引失败：%s", exc)
        return int(deleted)

    def stats(self) -> dict[str, Any]:
        store = self.new_store()
        try:
            vectors = store.count()
        finally:
            store.close()
        if self._chunks is None:
            # 进程刚启动时还没有过 /search：从 Chroma 补齐 by_doc 统计和
            # BM25 语料缓存，而不是把空缓存当作“没有文档”。
            try:
                self.refresh()
            except Exception as exc:  # noqa: BLE001
                logger.warning("stats 刷新 chunks 缓存失败：%s", exc)
        with self._lock:
            chunks = list(self._chunks or [])
        counter = Counter(str(item.get("doc_id") or "") for item in chunks)
        return {
            "status": "ok",
            "collection": self._collection(),
            "vectors": vectors,
            "documents": len([key for key in counter if key]),
            "embedding": self.settings.embedding_name,
            "dim": self.settings.embedding_dim,
            "chroma": self._chroma_version or self.settings.chroma_server_version,
            "by_doc": [
                {"doc_id": doc_id, "chunks": counter[doc_id]}
                for doc_id in sorted(counter)
                if doc_id
            ],
        }

    def health(self) -> dict[str, Any]:
        """Chroma 连接 + 客户端/部署版本核对；异常只标 degraded，不让进程挂。"""
        base = {
            "embedding": self.settings.embedding_name,
            "chroma_mode": self.settings.chroma_mode,
            "collections": self._collections,
            "vectors": None,
        }
        try:
            version = self._check_version()
            store = self.new_store()
            try:
                count = store.count()
                try:
                    collections = len(store._client.list_collections())
                except Exception:
                    collections = self._collections
            finally:
                store.close()
            self._collections = collections
            return {
                "ok": True,
                "status": "ok",
                **base,
                "chroma": version,
                "collections": collections,
                "vectors": count,
            }
        except IndexUnavailable as exc:
            self._last_error = exc.message
            self._last_error_code = exc.code
            return {
                "ok": False,
                "status": "degraded",
                **base,
                "chroma": self._chroma_version or "unavailable",
                "vectors": None,
                "error": {"code": exc.code, "message": exc.message},
            }
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            self._last_error_code = "INDEX_UNAVAILABLE"
            return {
                "ok": False,
                "status": "degraded",
                **base,
                "chroma": "unavailable",
                "vectors": None,
                "error": {"code": "INDEX_UNAVAILABLE", "message": self._last_error},
            }
