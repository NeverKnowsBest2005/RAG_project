"""知识库工具 v2（M3-02）。

* ``kb_search``：优先调用成员四的 ``retrieval.searcher.search_v2``；尚未交付时
  自动回退现有的 ``search``（中文 bigram 索引），并把 v1 hit 归一化为 v2 hit。
* ``kb_get_document``：从成员二的 SQLite + ``data/chunks/{doc_id}.json`` 读取文档
  元数据和分块，不依赖 FastAPI 路由。

工具层只负责“查到了什么”，是否拒答由 Agent 的 ``min_score`` 决定。
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from tools.registry_v2 import ToolError, register_tool_v2

logger = logging.getLogger(__name__)

DEFAULT_TOP_K = 5
MAX_TOP_K = 20
MAX_DOC_CHARS = 50000
DEFAULT_DOC_CHARS = 12000


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _lookup_doc_id(doc_name: str, kb_id: str | None) -> str | None:
    if not doc_name:
        return None
    try:
        from backend.app.db import list_documents

        items, _ = list_documents(
            kb_id=kb_id if kb_id and kb_id != "default" else None,
            limit=50,
            offset=0,
        )
        for item in items:
            if item.get("doc_name") == doc_name:
                return str(item["doc_id"])
    except Exception:  # DB 尚未初始化或工具单独使用时允许没有 doc_id
        logger.debug("无法从 DB 解析 doc_id：%s", doc_name, exc_info=True)
    return None


def _lookup_doc_mime(doc_name: str, kb_id: str | None) -> str | None:
    if not doc_name:
        return None
    try:
        from backend.app.db import list_documents

        items, _ = list_documents(
            kb_id=kb_id if kb_id and kb_id != "default" else None,
            limit=50,
            offset=0,
        )
        for item in items:
            if item.get("doc_name") == doc_name:
                return str(item.get("mime") or "") or None
    except Exception:
        logger.debug("无法从 DB 解析 mime：%s", doc_name, exc_info=True)
    return None


def _normalise_hit(
    raw: dict[str, Any],
    *,
    kb_id: str | None,
    doc_cache: dict[str, str | None],
) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    text = str(raw.get("text") or "")
    if not text.strip():
        return None

    doc_name = str(raw.get("doc_name") or "")
    doc_id = raw.get("doc_id")
    if not doc_id and doc_name:
        if doc_name not in doc_cache:
            doc_cache[doc_name] = _lookup_doc_id(doc_name, kb_id)
        doc_id = doc_cache[doc_name]

    start_line = raw.get("start_line", 1)
    try:
        start_line = max(1, int(start_line))
    except (TypeError, ValueError):
        start_line = 1
    end_line = raw.get("end_line")
    if end_line is None:
        end_line = start_line + text.count("\n")
    try:
        end_line = max(start_line, int(end_line))
    except (TypeError, ValueError):
        end_line = start_line + text.count("\n")

    locator = raw.get("locator")
    if not isinstance(locator, dict):
        locator = {"type": "line", "start_line": start_line, "end_line": end_line}

    try:
        score = round(float(raw.get("score") or 0.0), 4)
    except (TypeError, ValueError):
        score = 0.0

    return {
        "chunk_id": str(raw.get("chunk_id") or ""),
        "doc_id": str(doc_id) if doc_id else None,
        "doc_name": doc_name,
        "chunk_index": int(raw.get("chunk_index") or 0),
        "score": score,
        "text": text,
        "source_path": str(raw.get("source_path") or ""),
        "start_line": start_line,
        "end_line": end_line,
        "page_no": raw.get("page_no"),
        "locator": locator,
        "kb_id": raw.get("kb_id") or kb_id or "default",
    }


def _search_once(
    *,
    query: str,
    top_k: int,
    kb_id: str | None,
    filters: dict[str, Any],
    mode: str,
) -> tuple[list[dict[str, Any]], str, str | None]:
    """优先独立检索服务（RETRIEVAL_BACKEND=http），再 search_v2，最后回退 v1。"""
    try:
        from backend.app.retrieval_client import remote_enabled, search as remote_search

        if remote_enabled():
            result = remote_search(
                query,
                top_k=top_k,
                kb_id=kb_id or "default",
                mode=mode,
                filters=filters or None,
            )
            hits = result.get("hits") if isinstance(result, dict) else None
            if isinstance(hits, list):
                resolved_mode = str(result.get("mode") or mode)
                return (
                    [item for item in hits if isinstance(item, dict)],
                    f"{resolved_mode}:remote" if not result.get("degraded") else f"{resolved_mode}:remote-degraded",
                    str(result["degraded"]) if result.get("degraded") else None,
                )
    except ImportError:
        pass
    except Exception:
        logger.warning("独立检索服务调用失败，回退进程内检索", exc_info=True)

    try:
        from retrieval import searcher as searcher_module

        search_v2 = getattr(searcher_module, "search_v2", None)
        if callable(search_v2):
            result = search_v2(
                query,
                top_k=top_k,
                kb_id=kb_id,
                filters=filters,
                mode=mode,
            )
            hits = result.get("hits") if isinstance(result, dict) else None
            if isinstance(hits, list):
                return (
                    [item for item in hits if isinstance(item, dict)],
                    f"{mode}:search_v2",
                    None,
                )
    except TypeError:
        logger.info("search_v2 签名不兼容，回退 search")
    except Exception:
        logger.exception("search_v2 执行失败，回退 search")

    from retrieval.searcher import search

    result = search(query, top_k=top_k)
    hits = result.get("hits") if isinstance(result, dict) else None
    return (
        [item for item in hits if isinstance(item, dict)] if isinstance(hits, list) else [],
        "keyword:fallback",
        None,
    )


def _filter_hits(
    hits: list[dict[str, Any]],
    filters: dict[str, Any],
    kb_id: str | None,
) -> list[dict[str, Any]]:
    if not filters:
        return hits

    min_score = filters.get("min_score")
    doc_name = filters.get("doc_name")
    mime = filters.get("mime")
    source_path = filters.get("source_path")

    filtered: list[dict[str, Any]] = []
    for hit in hits:
        if min_score is not None:
            try:
                if float(hit.get("score") or 0) < float(min_score):
                    continue
            except (TypeError, ValueError):
                pass
        if doc_name and str(hit.get("doc_name") or "") != str(doc_name):
            continue
        if source_path and str(source_path) not in str(hit.get("source_path") or ""):
            continue
        if mime and str(hit.get("mime") or "") != str(mime):
            continue
        if kb_id and hit.get("kb_id") and str(hit["kb_id"]) != str(kb_id):
            continue
        filtered.append(hit)
    return filtered


def _kb_search(args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    query = str(args["query"]).strip()
    if not query:
        raise ToolError("TOOL_ARG_INVALID", "query 不能为空")

    top_k = int(args.get("top_k", DEFAULT_TOP_K))
    kb_id = args.get("kb_id")
    filters = args.get("filters") if isinstance(args.get("filters"), dict) else {}
    mode = str(args.get("mode") or "hybrid")

    raw_hits, mode_used, degraded = _search_once(
        query=query,
        top_k=top_k,
        kb_id=kb_id,
        filters=filters,
        mode=mode,
    )

    doc_cache: dict[str, str | None] = {}
    hits = []
    for raw in raw_hits:
        normalised = _normalise_hit(raw, kb_id=kb_id, doc_cache=doc_cache)
        if normalised is not None:
            hits.append(normalised)
    if filters.get("mime"):
        mime_cache: dict[str, str | None] = {}
        for hit in hits:
            doc_name = str(hit.get("doc_name") or "")
            if doc_name not in mime_cache:
                mime_cache[doc_name] = _lookup_doc_mime(doc_name, kb_id)
            hit["mime"] = mime_cache[doc_name]
    hits = _filter_hits(hits, filters, kb_id)
    hits = hits[:top_k]

    payload: dict[str, Any] = {
        "query": query,
        "top_k": top_k,
        "kb_id": kb_id or "default",
        "mode": mode_used,
        "hits": hits,
        "hit_count": len(hits),
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
        "backend": "remote" if mode_used.endswith((":remote", ":remote-degraded")) else "local",
    }
    if degraded:
        payload["degraded"] = degraded
    return payload


def _document_payload(document: dict[str, Any]) -> dict[str, Any]:
    return {
        "doc_id": document["doc_id"],
        "kb_id": document.get("kb_id") or "default",
        "doc_name": document.get("doc_name") or "",
        "mime": document.get("mime") or "",
        "size_bytes": document.get("size_bytes") or 0,
        "version": document.get("version") or 1,
        "status": document.get("status") or "",
        "chunk_count": document.get("chunk_count") or 0,
        "embedding_model": document.get("embedding_model") or None,
        "created_at": document.get("created_at"),
        "updated_at": document.get("updated_at"),
    }


def _public_sample(doc_id: str):
    """Only the bundled active demo documents, never a caller-supplied path."""
    root = Path(__file__).resolve().parents[1] / "docs/knowledge_base/sample"
    for path in root.glob("*.md"):
        if path.is_symlink() or "已废止" in path.name:
            continue
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        if not lines or lines[0] != "---" or "---" not in lines[1:]:
            continue
        header = lines[1:lines.index("---", 1)]
        if f"doc_id: {doc_id}" in header and "status: active" in header:
            return {"doc_id": doc_id, "doc_name": path.name, "status": "ready",
                    "chunk_count": len(lines)}, [
                {"text": line, "start_line": n, "end_line": n}
                for n, line in enumerate(lines, 1)
            ]
    return None, []


def _kb_get_document(args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    doc_id = str(args["doc_id"]).strip()
    if not doc_id:
        raise ToolError("TOOL_ARG_INVALID", "doc_id 不能为空")

    try:
        from backend.app.config import get_upload_settings
        from backend.app.db import get_document, init_db
    except Exception as exc:
        raise ToolError("KB_UNAVAILABLE", "文档服务不可用") from exc

    init_db()
    document = get_document(doc_id)
    chunks: list[dict[str, Any]] = []
    if document is None and os.getenv("READ_PUBLIC_SAMPLES") == "1" and os.getenv("AUTH_MODE") == "off":
        document, chunks = _public_sample(doc_id)
    if document is None or document.get("deleted_at"):
        raise ToolError("DOC_NOT_FOUND", f"文档不存在：{doc_id}")
    if document.get("status") != "ready":
        raise ToolError(
            "DOC_NOT_READY",
            f"文档尚未完成入库（当前状态：{document.get('status')}）",
        )

    settings = get_upload_settings()
    chunks_path = settings.data_dir / "chunks" / f"{doc_id}.json"
    if not chunks and chunks_path.exists():
        try:
            loaded = json.loads(chunks_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                chunks = [item for item in loaded if isinstance(item, dict)]
        except Exception:
            logger.exception("读取 chunk 文件失败：%s", chunks_path)

    start_line = args.get("start_line")
    end_line = args.get("end_line")
    around_line = args.get("around_line")
    page = args.get("page")
    if around_line is not None and start_line is None and end_line is None:
        center = max(1, int(around_line))
        start_line, end_line = max(1, center - 20), center + 20
    if start_line is not None or end_line is not None:
        low = int(start_line or 1)
        high = int(end_line or 10**9)
        chunks = [
            item
            for item in chunks
            if int(item.get("end_line") or item.get("start_line") or 1) >= low
            and int(item.get("start_line") or 1) <= high
        ]
    if page is not None:
        page_no = int(page)
        chunks = [item for item in chunks if int(item.get("page_no") or 0) == page_no]

    max_chars = int(args.get("max_chars") or DEFAULT_DOC_CHARS)
    max_chars = max(1000, min(max_chars, MAX_DOC_CHARS))
    used = 0
    selected: list[dict[str, Any]] = []
    truncated = False
    for item in chunks:
        text = str(item.get("text") or "")
        if used + len(text) > max_chars:
            remaining = max_chars - used
            if remaining > 0:
                copy = dict(item)
                copy["text"] = text[:remaining]
                selected.append(copy)
            truncated = True
            break
        selected.append(item)
        used += len(text)

    return {
        "document": _document_payload(document),
        "chunks": selected,
        "chunk_count": len(selected),
        "total_chunks": len(chunks),
        "truncated": truncated,
        "max_chars": max_chars,
    }


register_tool_v2(
    "kb_search",
    namespace="kb",
    description=(
        "在企业内部知识库中检索与问题相关的制度文档片段。"
        "支持 query/top_k/kb_id/filters/mode；返回的每个 hit 带 doc_id、"
        "doc_name、source_path、start_line/end_line，可直接作为引用来源。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "minLength": 1,
                "maxLength": 200,
                "description": "检索关键词或改写后的查询语句",
            },
            "top_k": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_TOP_K,
                "default": DEFAULT_TOP_K,
                "description": "返回片段数量",
            },
            "kb_id": {
                "type": "string",
                "maxLength": 64,
                "description": "知识库 ID，默认 default",
            },
            "filters": {
                "type": "object",
                "description": "可选过滤：doc_name/mime/source_path/min_score",
                "properties": {
                    "doc_name": {"type": "string"},
                    "mime": {"type": "string"},
                    "source_path": {"type": "string"},
                    "min_score": {"type": "number", "minimum": 0, "maximum": 1},
                },
                "additionalProperties": False,
            },
            "mode": {
                "type": "string",
                "enum": ["hybrid", "keyword", "vector"],
                "default": "hybrid",
                "description": "检索模式；成员四的向量检索未接入时自动回退 keyword",
            },
        },
        "required": ["query"],
        "additionalProperties": False,
    },
    handler=_kb_search,
    timeout_ms=12000,
    tags=("retrieval", "knowledge-base", "mcp"),
)

register_tool_v2(
    "kb_get_document",
    namespace="kb",
    description=(
        "按 doc_id 读取已完成入库的文档元数据与分块内容，可用 start_line/end_line "
        "截取引用附近内容；文档未 ready 时返回 DOC_NOT_READY。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "doc_id": {"type": "string", "minLength": 1, "maxLength": 80},
            "start_line": {"type": "integer", "minimum": 1},
            "end_line": {"type": "integer", "minimum": 1},
            "around_line": {
                "type": "integer",
                "minimum": 1,
                "description": "以该行居中读取上下文；与 start_line/end_line 二选一",
            },
            "page": {
                "type": "integer",
                "minimum": 1,
                "description": "PDF 页码；仅对带 page_no 的 chunk 生效",
            },
            "max_chars": {
                "type": "integer",
                "minimum": 1000,
                "maximum": MAX_DOC_CHARS,
                "default": DEFAULT_DOC_CHARS,
            },
        },
        "required": ["doc_id"],
        "additionalProperties": False,
    },
    handler=_kb_get_document,
    timeout_ms=8000,
    tags=("retrieval", "knowledge-base", "mcp"),
)
