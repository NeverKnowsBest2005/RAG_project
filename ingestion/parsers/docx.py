"""DOCX parser (M4-01), using python-docx when installed."""

from __future__ import annotations

from pathlib import Path

from .base import ParsedDocument, ParsedPage, ParseError


def parse_docx(path: Path) -> ParsedDocument:
    try:
        from docx import Document  # type: ignore
    except ImportError as exc:
        raise ParseError("PARSER_NOT_AVAILABLE", "未安装 python-docx，无法解析 DOCX") from exc

    try:
        document = Document(str(path))
    except Exception as exc:  # noqa: BLE001
        raise ParseError("PARSE_FAILED", f"DOCX 解析失败：{type(exc).__name__}") from exc

    lines: list[str] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if text:
            lines.append(text)

    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
            if any(cells):
                lines.append(" | ".join(cells))

    text = "\n".join(lines)
    if not text.strip():
        raise ParseError("EMPTY_CONTENT", "DOCX 没有可提取的文本")
    line_count = max(1, text.count("\n") + 1)
    title = ""
    try:
        title = str(document.core_properties.title or "").strip()
    except Exception:  # noqa: BLE001
        pass
    return ParsedDocument(
        text=text,
        pages=[ParsedPage(text=text, page_no=None, start_line=1, end_line=line_count)],
        metadata={"format": "docx", "title": title, "line_count": line_count},
    )
