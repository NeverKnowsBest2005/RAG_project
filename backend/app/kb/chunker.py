from __future__ import annotations

import hashlib
import re
from bisect import bisect_right
from dataclasses import dataclass

_BOUNDARY = re.compile(r"[。！？!?；;：:\n]")
_FRONT_MATTER = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)", re.DOTALL)
_STATUS_LINE = re.compile(r"^status:\s*(\S+)", re.MULTILINE)
_HARD_SLICE = 240


@dataclass(frozen=True)
class Chunk:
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

    def metadata(self) -> dict[str, object]:
        data: dict[str, object] = {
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
        return data


def split_front_matter(text: str) -> tuple[str, int]:
    match = _FRONT_MATTER.match(text)
    if not match:
        return "active", 0
    found = _STATUS_LINE.search(match.group(1))
    status = found.group(1).strip().lower() if found else "active"
    return status, match.end()


def _atomic_spans(text: str, start: int) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    cursor = start
    for match in _BOUNDARY.finditer(text, start):
        end = match.end()
        if end > cursor:
            spans.append((cursor, end))
            cursor = end
    if cursor < len(text):
        spans.append((cursor, len(text)))

    result: list[tuple[int, int]] = []
    for span_start, span_end in spans:
        while span_end - span_start > _HARD_SLICE:
            result.append((span_start, span_start + _HARD_SLICE))
            span_start += _HARD_SLICE
        if span_end > span_start:
            result.append((span_start, span_end))
    return result


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _windows(atoms: list[tuple[int, int]], size: int, overlap: int) -> list[tuple[int, int]]:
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
        if not any(ch.isalnum() for ch in body):
            continue

        index = len(chunks)
        page = bisect_right(page_starts, start) if page_starts else None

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
