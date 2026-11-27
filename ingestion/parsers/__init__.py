"""Document parser registry (M4-01)."""

from __future__ import annotations

from pathlib import Path

from .base import ParsedDocument, ParsedPage, ParseError
from .docx import parse_docx
from .html import parse_html
from .pdf import parse_pdf
from .text import parse_text

SUPPORTED_SUFFIXES = {".md", ".markdown", ".txt", ".html", ".htm", ".docx", ".pdf"}


def parse_document(path: Path, *, suffix: str | None = None) -> ParsedDocument:
    target = Path(path)
    ext = (suffix or target.suffix).lower()
    if ext in {".md", ".markdown", ".txt"}:
        return parse_text(target, suffix=ext)
    if ext in {".html", ".htm"}:
        return parse_html(target)
    if ext == ".docx":
        return parse_docx(target)
    if ext == ".pdf":
        return parse_pdf(target)
    raise ParseError("UNSUPPORTED_FILE_TYPE", f"不支持的文档类型：{ext or '(无扩展名)'}")


__all__ = [
    "ParsedDocument",
    "ParsedPage",
    "ParseError",
    "SUPPORTED_SUFFIXES",
    "parse_document",
]
