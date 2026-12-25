"""知识库检索的唯一对外入口。

```python
from retrieval.searcher import search

result = search("员工年假有几天", top_k=5)
result["hits"]   # 已按 score 降序，字段符合 docs/接口规范.md §9
```

约定
----
* `kb_dir` 可以省略：省略时读环境变量 `KB_DIR`，再缺省 `docs/knowledge_base/sample`；
  传 `None` 与省略等价（**不会**静默返回空结果）。
* 相对路径按**仓库根目录**解析，不依赖进程 cwd。
* 检索失败（目录不存在、解析异常等）一律返回空 `hits`，**绝不抛异常** ——
  一个未捕获异常就会让整条 SSE 流断掉。
"""

from __future__ import annotations

import logging
import time
from typing import Any

from retrieval.index import ChunkIndex
from retrieval.loader import resolve_kb_dir

logger = logging.getLogger(__name__)

#: 以"解析后的绝对路径"为 key 缓存索引，避免每个请求都读盘
_INDEX_CACHE: dict[str, ChunkIndex] = {}


def get_index(kb_dir: str | None = None) -> ChunkIndex:
    """取得（必要时构建）指定知识库目录的索引。"""
    key = str(resolve_kb_dir(kb_dir))
    index = _INDEX_CACHE.get(key)
    if index is None:
        index = ChunkIndex()
        index.build(key)
        _INDEX_CACHE[key] = index
        logger.info("已构建知识库索引：%s（%d 个片段）", key, len(index.chunks))
    return index


def reset_cache() -> None:
    """清空索引缓存。改了知识库文件或换了 `KB_DIR` 之后调用。"""
    _INDEX_CACHE.clear()


def search(
    query: str,
    top_k: int = 5,
    kb_dir: str | None = None,
) -> dict[str, Any]:
    """检索入口，严格遵守 `docs/接口规范.md` §9 的返回结构。"""
    started = time.perf_counter()

    try:
        hits = get_index(kb_dir).search(query, top_k)
    except Exception:  # noqa: BLE001 - 检索失败不许把异常抛给上游
        logger.exception("检索失败（query=%r, kb_dir=%r）", query, kb_dir)
        hits = []

    return {
        "query": query,
        "top_k": top_k,
        "hits": hits,
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }


def search_v2(
    query: str,
    top_k: int = 5,
    kb_dir: str | None = None,
    *,
    data_dir: str | None = None,
    kb_id: str | None = None,
    filters: dict[str, Any] | None = None,
    mode: str = "hybrid",
    min_score: float = 0.0,
) -> dict[str, Any]:
    """Hybrid retrieval facade; imports lazily to avoid a circular import."""
    from retrieval.hybrid import search_v2 as hybrid_search

    return hybrid_search(
        query,
        top_k=top_k,
        kb_dir=kb_dir,
        data_dir=data_dir,
        kb_id=kb_id,
        filters=filters,
        mode=mode,
        min_score=min_score,
    )
