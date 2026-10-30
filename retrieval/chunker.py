"""文档切分：按空行切块、超长块按句子再切，记录行号与来源路径。

切分策略保持与上一版一致（避免影响已经调好的检索效果）：
- 片段上限 220 字符（`MAX_CHUNK_CHARS`）；
- 先按空行切块，块内再按 `。；！？` 切成句子，保证句子不被腰斩；
- 相邻小块合并到不超过上限，避免碎片过多；
- front matter 不进入检索内容。

关键点：**片段文本是原文的逐字切片**，`start_line` 由字符偏移算出。
这样引用文本天然是原文子串、行号天然准确 —— "引用可追溯"才能被自动验证。
"""

from __future__ import annotations

import re
from typing import Any

from retrieval.loader import doc_status

MAX_CHUNK_CHARS = 220


def _blocks(text: str) -> list[tuple[int, int]]:
    """按空行切块，返回字符区间。"""
    spans: list[tuple[int, int]] = []
    start = 0
    for match in re.finditer(r"\n[ \t]*\n", text):
        if match.start() > start:
            spans.append((start, match.start()))
        start = match.end()
    if start < len(text):
        spans.append((start, len(text)))
    return spans


def _split_block(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """超长块按句子切开。"""
    if end - start <= MAX_CHUNK_CHARS:
        return [(start, end)]

    segment = text[start:end]
    cuts = [0]
    for match in re.finditer(r"(?<=[。；！？])", segment):
        if match.end() < len(segment):
            cuts.append(match.end())
    cuts.append(len(segment))

    pieces: list[tuple[int, int]] = []
    piece_start = 0
    for cut in cuts[1:]:
        if cut - piece_start > MAX_CHUNK_CHARS and piece_start < cut:
            pieces.append((start + piece_start, start + cut))
            piece_start = cut
    if piece_start < len(segment):
        pieces.append((start + piece_start, start + len(segment)))
    return pieces or [(start, end)]


def split_document(
    doc_name: str,
    text: str,
    source_path: str,
) -> list[dict[str, Any]]:
    """把一篇文档切成带行号的片段。

    参数
    ----
    doc_name    : 文档名（含扩展名），用作 `chunk_id` 前缀与前端展示
    text        : 文档全文
    source_path : 该文档的仓库相对路径，由调用方按**实际知识库目录**算出来。
                  这里接收而不是硬编码，是为了换知识库目录时引用依然正确（修 D1）。
    """
    blocks = _blocks(text)
    # 第一块如果是 front matter，跳过（只是元数据，不该进检索）
    if blocks and text[blocks[0][0] : blocks[0][1]].lstrip().startswith("---"):
        blocks = blocks[1:]

    pieces: list[tuple[int, int]] = []
    for block_start, block_end in blocks:
        pieces.extend(_split_block(text, block_start, block_end))

    ranges: list[tuple[int, int]] = []
    current: list[int] | None = None
    for piece_start, piece_end in pieces:
        if current is None:
            current = [piece_start, piece_end]
        elif piece_end - current[0] <= MAX_CHUNK_CHARS:
            current[1] = piece_end
        else:
            ranges.append((current[0], current[1]))
            current = [piece_start, piece_end]
    if current is not None:
        ranges.append((current[0], current[1]))

    status = doc_status(text)
    chunks: list[dict[str, Any]] = []
    for index, (range_start, range_end) in enumerate(ranges):
        body = text[range_start:range_end].strip()
        if not body:
            continue
        chunks.append(
            {
                "doc_name": doc_name,
                "chunk_index": index,
                "chunk_id": f"{doc_name}::c{index:04d}",
                "text": body,
                "source_path": source_path,
                "start_line": text.count("\n", 0, range_start) + 1,
                #: 仅供检索层过滤用，不会出现在对外返回的 hits 里
                "status": status,
            }
        )
    return chunks
