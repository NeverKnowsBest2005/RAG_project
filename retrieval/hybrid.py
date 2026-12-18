"""Hybrid lexical + vector retrieval with RRF and BM25 fallback (M4-06)."""

from __future__ import annotations

import json
import logging
import math
import os
import time
from pathlib import Path
from typing import Any

from ingestion.embedding import get_embedding_provider
from retrieval.index import tokenize
from retrieval.searcher import search as bm25_search
from retrieval.vector_store import collection_name, get_vector_store

logger = logging.getLogger(__name__)
REPO_ROOT = Path(__file__).resolve().parents[1]
RRF_K = 60


def _data_dir(data_dir: str | Path | None = None) -> Path:
    return Path(data_dir or os.getenv("APP_DATA_DIR") or REPO_ROOT / "data")


def _load_ingested_chunks(data_dir: Path) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    for path in sorted((data_dir / "chunks").glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(payload, list):
            continue
        for item in payload:
            if isinstance(item, dict) and item.get("text") and item.get("chunk_id"):
                chunks.append(item)
    return chunks


def _doc_names(data: Path) -> dict[str, str]:
    """Best-effort doc_id → doc_name lookup; retrieval must not require the API."""
    db_path = data / "app.db"
    if not db_path.exists():
        return {}
    try:
        import sqlite3

        connection = sqlite3.connect(str(db_path))
        try:
            rows = connection.execute("SELECT doc_id, doc_name FROM documents").fetchall()
        finally:
            connection.close()
        return {str(row[0]): str(row[1]) for row in rows if row and row[1]}
    except Exception:  # noqa: BLE001
        return {}


def _lexical_hits(query: str, chunks: list[dict[str, Any]], top_k: int) -> list[dict[str, Any]]:
    query_tokens = list(dict.fromkeys(tokenize(query)))
    if not query_tokens or not chunks:
        return []
    document_frequency: dict[str, int] = {token: 0 for token in query_tokens}
    tokenized: list[tuple[dict[str, Any], list[str]]] = []
    for chunk in chunks:
        tokens = tokenize(str(chunk.get("text") or ""))
        tokenized.append((chunk, tokens))
        present = set(tokens)
        for token in query_tokens:
            if token in present:
                document_frequency[token] += 1
    total = max(1, len(chunks))
    idf = {token: math.log(1.0 + total / (1.0 + count)) for token, count in document_frequency.items()}
    denominator = sum(idf.values()) or 1.0
    scored: list[tuple[float, dict[str, Any]]] = []
    for chunk, tokens in tokenized:
        present = set(tokens)
        numerator = sum(idf[token] for token in query_tokens if token in present)
        if numerator > 0:
            scored.append((numerator / denominator, chunk))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [{"chunk": chunk, "score": score} for score, chunk in scored[: max(0, int(top_k))]]


def _legacy_hits(query: str, top_k: int) -> list[dict[str, Any]]:
    try:
        payload = bm25_search(query, top_k=top_k)
    except Exception:  # noqa: BLE001
        return []
    return [{"chunk": hit, "score": float(hit.get("score") or 0.0)} for hit in payload.get("hits", [])]


def _matches(chunk: dict[str, Any], filters: dict[str, Any] | None) -> bool:
    if not filters:
        return True
    for key, expected in filters.items():
        if expected is None:
            continue
        # 检索服务契约的过滤字段是 doc_ids（复数），BM25 片段顶层仍是 doc_id。
        actual = chunk.get("doc_id") if key == "doc_ids" else chunk.get(key)
        if key == "mime" and actual is None:
            continue
        if isinstance(expected, (list, tuple, set)):
            if actual not in expected:
                return False
        elif actual != expected:
            return False
    return True


def _normalize_lexical(chunk: dict[str, Any], score: float) -> dict[str, Any]:
    start = chunk.get("start_line")
    end = chunk.get("end_line")
    if end is None and start is not None:
        end = int(start) + str(chunk.get("text") or "").count("\n")
    locator = chunk.get("locator")
    if isinstance(locator, str):
        try:
            locator = json.loads(locator)
        except ValueError:
            locator = None
    return {
        "chunk_id": chunk.get("chunk_id"),
        "doc_id": chunk.get("doc_id"),
        "doc_name": chunk.get("doc_name") or chunk.get("source_path") or "",
        "chunk_index": chunk.get("chunk_index"),
        "score": round(float(score), 6),
        "text": chunk.get("text") or "",
        "source_path": chunk.get("source_path") or "",
        "start_line": start,
        "end_line": end,
        "page_no": chunk.get("page_no"),
        "locator": locator or {"type": "line", "start_line": start, "end_line": end},
        "kb_id": chunk.get("kb_id") or "default",
    }


def _normalize_vector(hit: dict[str, Any]) -> dict[str, Any]:
    metadata = hit.get("metadata") or {}
    locator = metadata.get("locator")
    if isinstance(locator, str):
        try:
            locator = json.loads(locator)
        except ValueError:
            locator = None
    return {
        "chunk_id": hit.get("chunk_id"),
        "doc_id": metadata.get("doc_id"),
        "doc_name": metadata.get("doc_name") or "",
        "chunk_index": metadata.get("chunk_index"),
        "score": float(hit.get("score") or 0.0),
        "text": hit.get("document") or "",
        "source_path": metadata.get("source_path") or "",
        "start_line": metadata.get("start_line"),
        "end_line": metadata.get("end_line"),
        "page_no": metadata.get("page_no"),
        "locator": locator or {"type": "line"},
        "kb_id": metadata.get("kb_id") or "default",
    }


def search_v2(
    query: str,
    top_k: int = 5,
    *,
    kb_dir: str | None = None,
    data_dir: str | Path | None = None,
    kb_id: str | None = None,
    filters: dict[str, Any] | None = None,
    mode: str = "hybrid",
    min_score: float = 0.0,
    chunks_override: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    query = (query or "").strip()
    top_k = max(0, int(top_k))
    if kb_id:
        filters = {**(filters or {}), "kb_id": kb_id}
    selected = (mode or "hybrid").lower()
    if selected not in {"hybrid", "vector", "bm25", "keyword"}:
        selected = "hybrid"
    if not query or top_k == 0:
        return {
            "query": query,
            "top_k": top_k,
            "hits": [],
            "elapsed_ms": 0,
            "mode": selected,
            "fallback": False,
            "fallback_reason": "",
            "vector_count": 0,
            "bm25_count": 0,
        }

    data = _data_dir(data_dir)
    # 检索服务从 Chroma Server 的完整片段中重建词汇索引（容器内没有
    # 第二阶段的 data/chunks 文件）；第二阶段的调用方不传该参数，行为不变。
    ingested = list(chunks_override) if chunks_override is not None else _load_ingested_chunks(data)
    ingested = [chunk for chunk in ingested if _matches(chunk, filters)]
    doc_names = _doc_names(data)
    for chunk in ingested:
        if not chunk.get("doc_name") and chunk.get("doc_id"):
            chunk["doc_name"] = doc_names.get(str(chunk["doc_id"]), "")
    lexical: list[dict[str, Any]] = []
    if selected in {"hybrid", "bm25", "keyword"}:
        lexical = _lexical_hits(query, ingested, 30)
        # Only fall back to the legacy sample KB when no managed chunks exist
        # (or the caller explicitly asked for a legacy kb_dir).  Otherwise the
        # sample documents would outrank the user's own ingested knowledge.
        if kb_dir or not ingested:
            for item in _legacy_hits(query, 30):
                chunk = item["chunk"]
                if not _matches(chunk, filters):
                    continue
                normalized = _normalize_lexical(chunk, item["score"])
                if _matches(normalized, filters):
                    lexical.append({"chunk": normalized, "score": item["score"]})
        lexical.sort(key=lambda item: item["score"], reverse=True)
        lexical = lexical[:30]

    vector_hits: list[dict[str, Any]] = []
    fallback_reason = ""
    vector_count = 0
    store = None
    if selected in {"hybrid", "vector"}:
        try:
            provider = get_embedding_provider()
            store = get_vector_store(
                data_dir=data,
                collection=collection_name("kb", provider.fingerprint),
                dimension=provider.dimension,
            )
            vector_count = store.count()
            if vector_count:
                query_vector = provider.embed_texts([query])[0]
                for hit in store.query(query_vector, top_k=30, filters=filters):
                    vector_hits.append(_normalize_vector(hit))
            else:
                fallback_reason = "vector store is empty"
        except Exception as exc:  # noqa: BLE001
            logger.warning("向量检索失败，降级 BM25：%s", type(exc).__name__)
            fallback_reason = f"vector unavailable: {type(exc).__name__}"
            vector_hits = []
        finally:
            # Chroma native handles must be released before callers remove
            # temporary data directories (notably on Windows).
            if store is not None:
                try:
                    store.close()
                except Exception:  # noqa: BLE001
                    pass

    if selected == "vector" and not vector_hits:
        return {
            "query": query,
            "top_k": top_k,
            "hits": [],
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
            "mode": "vector",
            "fallback": bool(fallback_reason),
            "fallback_reason": fallback_reason,
            "vector_count": vector_count,
            "bm25_count": 0,
        }

    # BM25 is the backbone.  Keep its ranking intact; vector search is used
    # only when lexical retrieval returns nothing (e.g. a synonym-only query).
    # This is deliberate for the current hash-embedding fallback: noisy vectors
    # must not displace proven lexical hits.
    if lexical:
        hits: list[dict[str, Any]] = []
        for item in lexical:
            hit = dict(item["chunk"])
            hit["score"] = round(float(item["score"]), 6)
            if hit["score"] < float(min_score):
                continue
            hits.append(hit)
            if len(hits) >= top_k:
                break
        return {
            "query": query,
            "top_k": top_k,
            "hits": hits,
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
            "mode": "hybrid" if selected == "hybrid" else selected,
            "fallback": bool(fallback_reason),
            "fallback_reason": fallback_reason,
            "vector_count": vector_count,
            "bm25_count": len(lexical),
        }

    # Late fusion: lexical rank is the backbone; vector adds a small bonus for
    # matching chunks.  This avoids vector noise displacing a good BM25 hit.
    merged: dict[str, dict[str, Any]] = {}
    for rank, item in enumerate(vector_hits, start=1):
        chunk = item
        key = str(chunk.get("chunk_id"))
        merged[key] = {"hit": chunk, "vector_score": float(chunk.get("score") or 0.0)}
    for rank, item in enumerate(lexical, start=1):
        chunk = item["chunk"]
        key = str(chunk.get("chunk_id"))
        current = merged.get(key)
        if current:
            current["lexical_score"] = float(item["score"])
            # Prefer the lexical copy: it carries doc_id/kb_id even when an
            # older vector collection only stored a minimal metadata payload.
            current["hit"] = chunk
        else:
            merged[key] = {"hit": chunk, "lexical_score": float(item["score"])}

    if not merged:
        return {
            "query": query,
            "top_k": top_k,
            "hits": [],
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
            "mode": selected,
            "fallback": bool(fallback_reason),
            "fallback_reason": fallback_reason or "no results",
            "vector_count": vector_count,
            "bm25_count": len(lexical),
        }

    scored_items: list[tuple[float, dict[str, Any]]] = []
    for item in merged.values():
        lexical_score = item.get("lexical_score")
        vector_score = float(item.get("vector_score") or 0.0)
        if lexical_score is not None:
            score = float(lexical_score)
        elif selected == "vector":
            score = vector_score
        elif lexical:
            # When BM25 already produced candidates, keep its ranking stable;
            # vector-only chunks are used only as a fallback.
            continue
        else:
            score = 0.2 * vector_score
        scored_items.append((min(1.0, score), item["hit"]))
    scored_items.sort(key=lambda pair: pair[0], reverse=True)

    hits: list[dict[str, Any]] = []
    for score, hit in scored_items:
        hit = dict(hit)
        hit["score"] = round(score, 6)
        if hit["score"] < float(min_score):
            continue
        hits.append(hit)
        if len(hits) >= top_k:
            break

    fallback = bool(fallback_reason) or (selected == "hybrid" and not vector_hits)
    return {
        "query": query,
        "top_k": top_k,
        "hits": hits,
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
        "mode": "hybrid" if selected == "hybrid" else selected,
        "fallback": fallback,
        "fallback_reason": fallback_reason or ("vector empty; BM25 only" if fallback else ""),
        "vector_count": vector_count,
        "bm25_count": len(lexical),
    }


__all__ = ["search_v2"]
