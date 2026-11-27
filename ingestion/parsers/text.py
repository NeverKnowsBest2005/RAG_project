"""Plain text / Markdown parser with conservative encoding detection."""

from __future__ import annotations

from pathlib import Path

from .base import ParsedDocument, ParsedPage, ParseError


def _read_text(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    if b"\x00" in raw[:4096] and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ParseError("UNSUPPORTED_FILE_TYPE", "文本文件含二进制内容")
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise ParseError("UNSUPPORTED_FILE_TYPE", "无法识别文本编码")


def parse_text(path: Path, *, suffix: str = "") -> ParsedDocument:
    text, encoding = _read_text(path)
    if not text.strip():
        raise ParseError("EMPTY_CONTENT", "文档没有可提取的文本")
    line_count = max(1, text.count("\n") + 1)
    return ParsedDocument(
        text=text,
        pages=[ParsedPage(text=text, page_no=None, start_line=1, end_line=line_count)],
        metadata={
            "format": "markdown" if suffix.lower() in {".md", ".markdown"} else "text",
            "encoding": encoding,
            "line_count": line_count,
        },
    )
