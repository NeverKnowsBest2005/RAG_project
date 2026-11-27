"""PDF parser (M4-01). pypdf is optional; scanned PDFs surface OCR_REQUIRED."""

from __future__ import annotations

from pathlib import Path

from .base import ParsedDocument, ParsedPage, ParseError


def parse_pdf(path: Path) -> ParsedDocument:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError as exc:
        raise ParseError("PARSER_NOT_AVAILABLE", "未安装 pypdf，无法解析 PDF") from exc

    try:
        reader = PdfReader(str(path))
    except Exception as exc:  # noqa: BLE001
        raise ParseError("PARSE_FAILED", f"PDF 解析失败：{type(exc).__name__}") from exc

    pages: list[ParsedPage] = []
    warnings: list[str] = []
    line_cursor = 1
    for index, page in enumerate(reader.pages, start=1):
        try:
            page_text = (page.extract_text() or "").replace("\r\n", "\n").replace("\r", "\n")
        except Exception:  # noqa: BLE001 - a damaged page must not kill the whole document
            page_text = ""
            warnings.append(f"PAGE_{index}_EXTRACT_FAILED")
        page_text = "\n".join(line.rstrip() for line in page_text.splitlines()).strip()
        if not page_text:
            warnings.append(f"PAGE_{index}_EMPTY")
            pages.append(ParsedPage(text="", page_no=index, start_line=line_cursor, end_line=line_cursor))
            line_cursor += 1
            continue
        line_count = page_text.count("\n") + 1
        pages.append(
            ParsedPage(
                text=page_text,
                page_no=index,
                start_line=line_cursor,
                end_line=line_cursor + line_count - 1,
            )
        )
        line_cursor += line_count

    text = "\n\n".join(page.text for page in pages if page.text).strip()
    if not text:
        warnings.append("OCR_REQUIRED")
    metadata = {
        "format": "pdf",
        "page_count": len(pages),
        "encrypted": bool(getattr(reader, "is_encrypted", False)),
    }
    return ParsedDocument(text=text, pages=pages, metadata=metadata, warnings=warnings)
