"""文件类型识别与文本提取（v2 平台层）。

这里只做“平台层安全校验”和“可选的本地文本提取”：
- 上传时按 magic bytes 识别真实类型，不信任客户端 Content-Type；
- PDF/DOCX 的完整解析仍归成员四；本模块只在依赖存在时提供只读兜底，
  依赖缺失时明确返回 None，由路由给出 CONTENT_UNAVAILABLE，而不是 500。

注意：DOCX 是 ZIP 容器，必须同时检查 `word/document.xml`，不能只看 PK 头。
"""

from __future__ import annotations

import html
import zipfile
from html.parser import HTMLParser
from pathlib import Path

MIME_BY_SUFFIX: dict[str, str] = {
    ".md": "text/markdown",
    ".txt": "text/plain",
    ".html": "text/html",
    ".htm": "text/html",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

TEXT_SUFFIXES = {".md", ".txt", ".html", ".htm"}
GENERIC_MIMES = {"", "application/octet-stream", "binary/octet-stream", "text/plain"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.parts.append(data)

    def text(self) -> str:
        return "\n".join(self.parts)


def detect_mime(path: Path, suffix: str) -> str | None:
    """按内容识别 MIME；返回 None 表示内容与扩展名不匹配。"""
    suffix = suffix.lower()
    if suffix == ".pdf":
        try:
            with path.open("rb") as handle:
                return "application/pdf" if handle.read(5) == b"%PDF-" else None
        except OSError:
            return None

    if suffix == ".docx":
        try:
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
        except (OSError, zipfile.BadZipFile):
            return None
        return MIME_BY_SUFFIX[".docx"] if "word/document.xml" in names else None

    if suffix in TEXT_SUFFIXES:
        try:
            raw = path.read_bytes()
            head = raw[:8192]
            if b"\x00" in head:
                return None
            # 文本扩展名不应接受 PDF/ZIP 等二进制魔数；否则 .md 可伪装成 PDF。
            if head.startswith(b"%PDF-") or head.startswith(b"PK\x03\x04"):
                return None
            raw.decode("utf-8-sig")
        except (OSError, UnicodeDecodeError):
            return None
        return MIME_BY_SUFFIX[suffix]

    return None


def declared_mime_compatible(suffix: str, declared: str | None) -> bool:
    """客户端声明的 MIME 只做宽松校验；真正的类型以 magic bytes 为准。"""
    expected = MIME_BY_SUFFIX.get(suffix.lower())
    if expected is None:
        return False
    value = (declared or "").split(";", 1)[0].strip().lower()
    if value in GENERIC_MIMES:
        return True
    if suffix.lower() in TEXT_SUFFIXES:
        return value.startswith("text/")
    return value == expected


def _read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8-sig", errors="replace")


def extract_text(path: Path, suffix: str) -> str | None:
    """提取可读文本；可选依赖缺失或格式不支持时返回 None。"""
    suffix = suffix.lower()
    if suffix in TEXT_SUFFIXES:
        text = _read_text(path)
        if suffix in {".html", ".htm"}:
            parser = _TextExtractor()
            parser.feed(text)
            return parser.text()
        return text

    if suffix == ".docx":
        try:
            import docx  # type: ignore[import-not-found]
        except ImportError:
            return None
        try:
            document = docx.Document(str(path))
        except Exception:
            return None
        parts = [p.text for p in document.paragraphs if p.text.strip()]
        for table in document.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
        return "\n".join(parts) or None

    if suffix == ".pdf":
        try:
            from pypdf import PdfReader  # type: ignore[import-not-found]
        except ImportError:
            return None
        try:
            reader = PdfReader(str(path))
            pages = [(page.extract_text() or "").strip() for page in reader.pages]
        except Exception:
            return None
        text = "\n\n".join(page for page in pages if page)
        return text or None

    return None


def extract_pdf_pages(path: Path) -> list[str] | None:
    """按页提取 PDF 文本；pypdf 未安装或解析失败时返回 None。"""
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        reader = PdfReader(str(path))
        return [((page.extract_text() or "").strip()) for page in reader.pages]
    except Exception:
        return None


def html_to_text(raw: str) -> str:
    """供历史调用方使用的小工具；保留转义实体。"""
    parser = _TextExtractor()
    parser.feed(raw)
    return html.unescape(parser.text())
