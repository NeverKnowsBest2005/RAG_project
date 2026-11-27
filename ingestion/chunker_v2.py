"""Structure-aware chunking v2 (M4-02).

The chunker never crosses a page boundary, keeps table rows intact, and records
page/line locators for citation.  The legacy ``retrieval.chunker`` remains
untouched so the v1 BM25 contract keeps working.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from ingestion.parsers.base import ParsedDocument, ParsedPage

MAX_CHUNK_CHARS = 480
OVERLAP_CHARS = 60
MIN_CHUNK_CHARS = 20
_SENTENCE_END = re.compile(r"(?<=[。！？；.!?;])\s*")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _is_table_line(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2


def _blocks(page: ParsedPage) -> list[tuple[int, int, str]]:
    """Return (start_line, end_line, text) blocks, preserving table rows."""
    lines = page.text.splitlines()
    blocks: list[list[Any]] = []
    current: list[Any] | None = None

    def flush() -> None:
        nonlocal current
        if current is not None:
            blocks.append(current)
            current = None

    for offset, line in enumerate(lines):
        line_no = page.start_line + offset
        stripped = line.strip()
        if not stripped:
            flush()
            continue
        if _is_table_line(line):
            if current is None or not current[3]:
                flush()
                current = [line_no, line_no, [line], True]
            else:
                current[1] = line_no
                current[2].append(line)
            continue
        if current is not None and current[3]:
            flush()
        if current is None:
            current = [line_no, line_no, [line], False]
        else:
            current[1] = line_no
            current[2].append(line)
    flush()

    out: list[tuple[int, int, str]] = []
    for start, end, lines_, _table in blocks:
        text = "\n".join(lines_).strip()
        if text:
            out.append((start, end, text))
    return out


def _split_text(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    sentences = [part for part in _SENTENCE_END.split(text) if part]
    pieces: list[str] = []
    current = ""
    for sentence in sentences:
        if not current:
            current = sentence
        elif len(current) + 1 + len(sentence) <= max_chars:
            current += "\n" + sentence if "\n" in sentence else sentence
        else:
            pieces.append(current)
            current = sentence
    if current:
        pieces.append(current)
    # Hard split anything still oversized (e.g. a giant table cell).
    final: list[str] = []
    for piece in pieces:
        if len(piece) <= max_chars:
            final.append(piece)
        else:
            final.extend(piece[i : i + max_chars] for i in range(0, len(piece), max_chars))
    return final


def _split_table(lines: list[str], max_chars: int) -> list[str]:
    if len("\n".join(lines)) <= max_chars:
        return ["\n".join(lines)]
    header = lines[0]
    rows = lines[1:] or [header]
    chunks: list[str] = []
    current = [header]
    for row in rows:
        candidate = "\n".join(current + [row])
        if len(candidate) > max_chars and len(current) > 1:
            chunks.append("\n".join(current))
            current = [header, row] if header != row else [row]
        else:
            current.append(row)
    chunks.append("\n".join(current))
    return chunks


def chunk_document(
    parsed: ParsedDocument,
    *,
    doc_id: str,
    doc_name: str,
    version: int = 1,
    source_path: str = "",
    max_chars: int = MAX_CHUNK_CHARS,
    overlap_chars: int = OVERLAP_CHARS,
) -> list[dict[str, Any]]:
    max_chars = max(80, int(max_chars))
    overlap_chars = max(0, min(int(overlap_chars), max_chars // 3))
    chunks: list[dict[str, Any]] = []

    for page in parsed.pages or [ParsedPage(text=parsed.text)]:
        if not page.text.strip():
            continue
        for block_start, block_end, block_text in _blocks(page):
            previous_tail = ""
            lines = block_text.splitlines()
            parts = _split_table(lines, max_chars) if _is_table_line(lines[0]) else _split_text(block_text, max_chars)
            for part in parts:
                part = part.strip()
                if not part:
                    continue
                text = part
                if previous_tail and overlap_chars:
                    text = previous_tail + "\n" + part
                start_line = block_start
                body_offset = 0
                if previous_tail and text.startswith(previous_tail):
                    body_offset = len(previous_tail) + 1
                start_line = block_start + block_text[:body_offset].count("\n") if body_offset else block_start
                end_line = start_line + max(0, text.count("\n"))
                chunk_index = len(chunks)
                locator_type = "page_line" if page.page_no is not None else "line"
                chunks.append(
                    {
                        "doc_id": doc_id,
                        "doc_name": doc_name,
                        "version": int(version),
                        "chunk_id": f"{doc_id}::v{int(version)}::c{chunk_index:04d}",
                        "chunk_index": chunk_index,
                        "text": text,
                        "content_sha256": _hash(text),
                        "source_path": source_path,
                        "start_line": start_line,
                        "end_line": end_line,
                        "page_no": page.page_no,
                        "locator": {
                            "type": locator_type,
                            "page_no": page.page_no,
                            "start_line": start_line,
                            "end_line": end_line,
                        },
                    }
                )
                previous_tail = text[-overlap_chars:] if overlap_chars else ""
    # Remove accidental duplicates produced by overlap-only tails.
    unique: list[dict[str, Any]] = []
    seen: set[str] = set()
    for chunk in chunks:
        if chunk["text"] in seen:
            continue
        seen.add(chunk["text"])
        chunk["chunk_index"] = len(unique)
        chunk["chunk_id"] = f"{doc_id}::v{int(version)}::c{len(unique):04d}"
        unique.append(chunk)
    return unique


__all__ = ["MAX_CHUNK_CHARS", "OVERLAP_CHARS", "chunk_document"]
