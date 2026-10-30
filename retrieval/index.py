"""中文分词 + 索引与打分。

**打分公式与上一版保持完全一致**（IDF 加权的查询覆盖率 + 轻微 tf 加成），
因为验收用例的预期是照它调出来的，换算法会让 23 条用例的阈值失效。

如果要做成标准 BM25（`k1`/`b`），请单独开一个分支做 A/B 对比，
不要直接替换 —— 见 `docs/给成员四-检查结果.md` 第五节。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from retrieval.chunker import split_document
from retrieval.loader import load_documents, resolve_kb_dir

_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_ALNUM = re.compile(r"[a-z0-9]+")

#: 对外返回的 hit 字段（契约 §9，顺序按契约排）
HIT_FIELDS = (
    "chunk_id",
    "doc_name",
    "chunk_index",
    "score",
    "text",
    "source_path",
    "start_line",
)


def tokenize(text: str) -> list[str]:
    """中文字符二元组 + 英文/数字词。"""
    lowered = text.lower()
    tokens = _ALNUM.findall(lowered)
    for run in _CJK_RUN.findall(lowered):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


class ChunkIndex:
    """极简 BM25 风味索引。"""

    def __init__(self) -> None:
        self.chunks: list[dict[str, Any]] = []
        self._idf: dict[str, float] = {}
        #: 建索引时实际使用的目录（绝对路径），便于排查问题
        self.kb_dir: str = ""

    def build(self, kb_dir: str | None = None) -> None:
        directory = resolve_kb_dir(kb_dir)
        self.kb_dir = str(directory)
        documents = load_documents(directory)

        self.chunks = []
        for doc_name in sorted(documents):
            text, source_path = documents[doc_name]
            self.chunks.extend(split_document(doc_name, text, source_path))

        df: Counter[str] = Counter()
        for chunk in self.chunks:
            chunk["_tokens"] = Counter(tokenize(chunk["text"]))
            for token in chunk["_tokens"]:
                df[token] += 1

        total = max(1, len(self.chunks))
        self._idf = {tok: math.log(1.0 + total / (1.0 + count)) for tok, count in df.items()}

    def _idf_of(self, token: str) -> float:
        return self._idf.get(token, math.log(1.0 + max(1, len(self.chunks))))

    def search(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        query_tokens = list(dict.fromkeys(tokenize(query)))
        if not query_tokens:
            return []
        denominator = sum(self._idf_of(t) for t in query_tokens) or 1.0

        scored: list[tuple[float, dict[str, Any]]] = []
        for chunk in self.chunks:
            # 已废止文档在检索阶段就过滤掉，不能"返回了但分数低"
            if chunk.get("status") == "deprecated":
                continue
            tf: Counter[str] = chunk["_tokens"]
            numerator = 0.0
            for token in query_tokens:
                freq = tf.get(token, 0)
                if freq:
                    numerator += self._idf_of(token) * (1.0 + 0.25 * math.log(freq))
            if numerator <= 0:
                continue
            scored.append((min(1.0, numerator / denominator), chunk))

        scored.sort(key=lambda pair: pair[0], reverse=True)

        # 只返回契约里的 7 个字段：内部字段（_tokens/status）不外泄
        hits: list[dict[str, Any]] = []
        for score, chunk in scored[: max(0, int(top_k))]:
            item = {field: chunk[field] for field in HIT_FIELDS if field != "score"}
            item["score"] = round(score, 4)
            hits.append({field: item[field] for field in HIT_FIELDS})
        return hits
