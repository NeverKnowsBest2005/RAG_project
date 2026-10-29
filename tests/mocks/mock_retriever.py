"""可脚本化的检索替身。

用途：
  1. 成员五测 Agent 循环时，不依赖成员四的检索是否写完
  2. 成员三测工具执行器时，可以精确控制"返回空 / 抛异常 / 很慢"
  3. 成员六做回归时，把检索边界情况稳定复现出来

返回结构严格遵循 `docs/接口规范.md` 第 9 节。

用法
----
    from tests.mocks import MockRetriever

    retriever = MockRetriever.with_hits([
        {"doc_name": "员工手册.md", "text": "年假 5 天", "score": 0.9},
    ])
    result = retriever.search("年假", top_k=5)
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class MockRetriever:
    """按模式返回固定结果的假检索器。"""

    #: hits / empty / error / slow / raise
    mode: str = "hits"
    #: 预置的命中结果（缺 chunk_id / doc_name 会自动补齐）
    hits: list[dict[str, Any]] = field(default_factory=list)
    #: slow 模式下的延迟（毫秒）
    delay_ms: int = 200
    #: error 模式下的错误码
    error_code: str = "RETRIEVAL_ERROR"

    calls: list[dict[str, Any]] = field(default_factory=list)

    def search(self, query: str, top_k: int = 5) -> dict[str, Any]:
        self.calls.append({"query": query, "top_k": top_k})
        started = time.perf_counter()

        if self.mode == "raise":
            raise RuntimeError("模拟检索模块内部异常（未捕获的那一种）")

        if self.mode == "slow":
            time.sleep(self.delay_ms / 1000.0)

        if self.mode in {"error", "slow_error"}:
            return {
                "query": query,
                "top_k": top_k,
                "hits": [],
                "error": {"code": self.error_code, "message": "检索模块不可用"},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }

        hits = [] if self.mode == "empty" else self._normalize(self.hits[:top_k])
        return {
            "query": query,
            "top_k": top_k,
            "hits": hits,
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }

    def _normalize(self, hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for idx, hit in enumerate(hits):
            item = dict(hit)
            doc = item.setdefault("doc_name", "mock-doc.md")
            item.setdefault("chunk_index", idx)
            item.setdefault("chunk_id", f"{doc}::c{idx:04d}")
            item.setdefault("score", round(0.9 - 0.1 * idx, 3))
            item.setdefault("text", "")
            item.setdefault("source_path", f"knowledge_base/sample/{doc}")
            item.setdefault("start_line", 1)
            out.append(item)
        return out

    # ---- 快捷构造 ----

    @classmethod
    def with_hits(cls, hits: list[dict[str, Any]], **kwargs: Any) -> "MockRetriever":
        return cls(mode="hits", hits=hits, **kwargs)

    @classmethod
    def empty(cls) -> "MockRetriever":
        return cls(mode="empty")

    @classmethod
    def failing(cls, code: str = "RETRIEVAL_ERROR") -> "MockRetriever":
        return cls(mode="error", error_code=code)

    @classmethod
    def raising(cls) -> "MockRetriever":
        """抛异常版本 —— 用来验证工具执行器确实做了 try/except。"""
        return cls(mode="raise")

    @classmethod
    def slow(cls, delay_ms: int = 200) -> "MockRetriever":
        return cls(mode="slow")
