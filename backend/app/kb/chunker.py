"""可配置切块：长度、重叠、行号、页码、稳定 chunk_id。

与 v1 `retrieval/chunker.py` 的区别
----------------------------------
v1 是"按空行切 + 不超过 220 字"，参数写死、没有重叠，够用但不满足本轮要求。
v2 要求：**长度和重叠可配置**、元数据（行号/页码）完整、chunk_id 稳定。

关键取舍
--------
* 片段文本仍然是**原文的逐字切片**（`text[start:end]`），不做空格规整、不改标点。
  这是"引用可追溯"能自动验证的前提：成员六拿到 `source_path + start_line` 后
  按行取原文，必须能在片段里找到。
* 窗口边界对齐到句子，不腰斩句子；重叠只在句子边界上回退，因此实际重叠
  长度 ≤ 配置值，而不是严格等于。
* `chunk_id` 采用契约 §9.1 的格式 `<doc_name>::c<4 位序号>`，同一文件同一套
  参数切两次结果完全一致（确定性）。
"""

from __future__ import annotations

import hashlib
import re
from bisect import bisect_right
from dataclasses import dataclass, field
from typing import Any

#: 句子/块结束符：中文标点、英文标点、换行都当作可切分点
_BOUNDARY = re.compile(r"[。！？!?；;：:\n]")

#: front matter：文件开头的 --- ... --- 块
_FRONT_MATTER = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)", re.DOTALL)
_STATUS_LINE = re.compile(r"^status:\s*(\S+)", re.MULTILINE)

#: 超长"句子"（没有标点的长段落）按这个粒度硬切，避免一个 atom 撑爆窗口
_HARD_SLICE = 240


@dataclass(frozen=True)
class Chunk:
    """一个待入库的片段。"""

    chunk_id: str
    doc_id: str
    doc_name: str
    chunk_index: int
    text: str
    source_path: str
    start_line: int
    end_line: int
    status: str = "active"
    page: int | None = None
    content_hash: str = ""
    file_type: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def metadata(self) -> dict[str, Any]:
        """Chroma metadata：只放标量，None 一律省略（Chroma 不收 None）。"""
        data: dict[str, Any] = {
            "doc_id": self.doc_id,
            "doc_name": self.doc_name,
            "chunk_id": self.chunk_id,
            "chunk_index": self.chunk_index,
            "source_path": self.source_path,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "status": self.status,
            "content_hash": self.content_hash,
            "file_type": self.file_type,
        }
        if self.page is not None:
            data["page"] = self.page
        data.update(self.extra)
        return data

    def to_hit(self, score: float) -> dict[str, Any]:
        """转成契约 §9 的 hit 结构（成员三可直接复用）。"""
        hit = {
            "chunk_id": self.chunk_id,
            "doc_name": self.doc_name,
            "chunk_index": self.chunk_index,
            "score": round(float(score), 4),
            "text": self.text,
            "source_path": self.source_path,
            "start_line": self.start_line,
            "end_line": self.end_line,
        }
        if self.page is not None:
            hit["page"] = self.page
        return hit


def split_front_matter(text: str) -> tuple[str, int]:
    """返回 (文档状态, 正文起始偏移)。front matter 本身不进检索内容。"""
    match = _FRONT_MATTER.match(text)
    if not match:
        return "active", 0
    found = _STATUS_LINE.search(match.group(1))
    status = found.group(1).strip().lower() if found else "active"
    return status, match.end()


def _atomic_spans(text: str, start: int) -> list[tuple[int, int]]:
    """把正文切成"原子"（句子级区间），覆盖 [start, len(text))。"""
    spans: list[tuple[int, int]] = []
    cursor = start
    for match in _BOUNDARY.finditer(text, start):
        end = match.end()
        if end > cursor:
            spans.append((cursor, end))
            cursor = end
    if cursor < len(text):
        spans.append((cursor, len(text)))

    # 没有标点的超长段落 → 硬切，避免单 atom 就超过窗口
    result: list[tuple[int, int]] = []
    for span_start, span_end in spans:
        while span_end - span_start > _HARD_SLICE:
            result.append((span_start, span_start + _HARD_SLICE))
            span_start += _HARD_SLICE
        if span_end > span_start:
            result.append((span_start, span_end))
    return result


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    """去掉片段首尾空白，保证 text[start:end] 本身就是干净片段。"""
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _windows(atoms: list[tuple[int, int]], size: int, overlap: int) -> list[tuple[int, int]]:
    """按句子边界做滑动窗口：窗口 ≤ size，下一窗口回退约 overlap 个字符。"""
    windows: list[tuple[int, int]] = []
    count = len(atoms)
    index = 0
    while index < count:
        start = atoms[index][0]
        end = atoms[index][1]
        last = index
        while last + 1 < count and atoms[last + 1][1] - start <= size:
            last += 1
            end = atoms[last][1]
        windows.append((start, end))
        if last + 1 >= count:
            break
        # 下一个窗口起点：从 last+1 往前退到 end-overlap 之后，至少前进一个 atom
        target = end - overlap
        nxt = last + 1
        while nxt - 1 > index and atoms[nxt - 1][0] >= target:
            nxt -= 1
        index = max(nxt, index + 1)
    return windows


def chunk_document(
    *,
    doc_id: str,
    doc_name: str,
    text: str,
    source_path: str,
    chunk_size: int,
    chunk_overlap: int,
    page_starts: tuple[int, ...] = (),
    file_type: str = "",
) -> list[Chunk]:
    """切块入口。

    参数
    ----
    text         : 解析后的正文（已统一 \\n）
    page_starts  : 每页起始字符偏移（PDF），用于给片段标页码
    """
    if chunk_size < 80:
        raise ValueError("chunk_size 不能小于 80")
    if not 0 <= chunk_overlap < chunk_size:
        raise ValueError("chunk_overlap 必须满足 0 <= overlap < chunk_size")
    if not text.strip():
        return []

    status, body_start = split_front_matter(text)
    atoms = _atomic_spans(text, body_start)
    if not atoms:
        return []

    chunks: list[Chunk] = []
    for start, end in _windows(atoms, chunk_size, chunk_overlap):
        start, end = _trim(text, start, end)
        if start >= end:
            continue
        body = text[start:end]
        # 纯空白/纯符号片段对检索没有价值，还会被契约判成"text 为空"的前兆
        if not any(ch.isalnum() for ch in body):
            continue

        index = len(chunks)
        page = None
        if page_starts:
            page = bisect_right(page_starts, start)  # 1 起页码

        chunks.append(
            Chunk(
                chunk_id=f"{doc_name}::c{index:04d}",
                doc_id=doc_id,
                doc_name=doc_name,
                chunk_index=index,
                text=body,
                source_path=source_path,
                start_line=text.count("\n", 0, start) + 1,
                end_line=text.count("\n", 0, end) + 1,
                status=status,
                page=page,
                content_hash=hashlib.sha1(body.encode("utf-8")).hexdigest()[:16],
                file_type=file_type,
            )
        )
    return chunks
