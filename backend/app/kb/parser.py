from __future__ import annotations

import io
import logging
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from .errors import KBCode, KBError

logger = logging.getLogger(__name__)

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_BOM_UTF16 = (b"\xff\xfe", b"\xfe\xff")


@dataclass(frozen=True)
class ParsedDoc:
    text: str
    file_type: str
    page_starts: tuple[int, ...] = ()
    warnings: tuple[str, ...] = ()


def _decode_text(data: bytes) -> tuple[str, tuple[str, ...]]:
    warnings: list[str] = []
    if data.startswith(_BOM_UTF16):
        try:
            return data.decode("utf-16"), ("按 UTF-16 解码",)
        except UnicodeDecodeError:
            warnings.append("UTF-16 解码失败，改用 UTF-8")

    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if encoding == "gb18030":
            warnings.append("非 UTF-8 编码，已按 GB18030 解码")
        return text, tuple(warnings)

    warnings.append("存在无法解码的字节，已用替换字符兜底")
    return data.decode("utf-8", errors="replace"), tuple(warnings)


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _parse_text(data: bytes) -> tuple[str, tuple[str, ...]]:
    text, warnings = _decode_text(data)
    text = text.replace("\x0b", " ").replace("\x0c", "\n")
    return _normalize_newlines(text), warnings


def _parse_docx(data: bytes) -> tuple[str, tuple[str, ...]]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            xml = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise KBError(KBCode.KB_PARSE_FAILED, "DOCX 文件结构损坏，无法解析") from exc

    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise KBError(KBCode.KB_PARSE_FAILED, "DOCX 正文 XML 解析失败") from exc

    paragraphs: list[str] = []
    for paragraph in root.iter(f"{_W}p"):
        parts: list[str] = []
        for node in paragraph.iter():
            if node.tag == f"{_W}t":
                parts.append(node.text or "")
            elif node.tag == f"{_W}tab":
                parts.append("\t")
            elif node.tag in (f"{_W}br", f"{_W}cr"):
                parts.append("\n")
        line = "".join(parts).strip()
        if line:
            paragraphs.append(line)

    return "\n\n".join(paragraphs), ("DOCX 行号以解析后的纯文本为准",)


def _parse_pdf(data: bytes) -> tuple[str, tuple[int, ...], tuple[str, ...]]:
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]
    except ImportError:
        raise KBError(
            KBCode.KB_PARSE_FAILED,
            "未安装 PDF 解析依赖，请执行 pip install pypdf 后重试",
        ) from None

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        raise KBError(KBCode.KB_PARSE_FAILED, "PDF 文件损坏或已加密，无法解析") from exc

    if getattr(reader, "is_encrypted", False):
        try:
            reader.decrypt("")
        except Exception as exc:  # noqa: BLE001
            raise KBError(KBCode.KB_PARSE_FAILED, "PDF 已加密，无法解析") from exc

    texts: list[str] = []
    page_starts: list[int] = []
    offset = 0
    for page in reader.pages:
        try:
            page_text = page.extract_text() or ""
        except Exception:  # noqa: BLE001
            logger.warning("PDF 某一页文本提取失败，已跳过该页")
            page_text = ""
        page_text = _normalize_newlines(page_text).strip()
        page_starts.append(offset)
        block = f"{page_text}\n\n" if page_text else ""
        texts.append(block)
        offset += len(block)

    text = "".join(texts).strip()
    if not text:
        raise KBError(KBCode.KB_PARSE_FAILED, "PDF 没有可提取的文字层（可能是扫描件）")
    return text, tuple(page_starts), ("PDF 行号按解析后纯文本计算，页码随 chunk 元数据给出",)


def parse_bytes(data: bytes, file_type: str) -> ParsedDoc:
    file_type = file_type.lower()

    if file_type in {"md", "txt"}:
        text, warnings = _parse_text(data)
    elif file_type == "docx":
        text, warnings = _parse_docx(data)
    elif file_type == "pdf":
        text, page_starts, warnings = _parse_pdf(data)
        return ParsedDoc(text=text, file_type=file_type, page_starts=page_starts, warnings=warnings)
    else:
        raise KBError(KBCode.KB_UNSUPPORTED_TYPE, f"不支持的解析类型：{file_type}")

    text = text.strip()
    if not text:
        raise KBError(KBCode.KB_PARSE_FAILED, "文档没有可索引的文本内容")
    return ParsedDoc(text=text, file_type=file_type, warnings=warnings)
