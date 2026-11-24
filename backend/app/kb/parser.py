"""文档解析：把字节流变成「带页码/行号可追溯」的纯文本。

支持矩阵
--------
| 类型 | 依赖 | 说明 |
|---|---|---|
| `.md` / `.txt` | 标准库 | 自动识别 UTF-8(BOM) / UTF-16(BOM) / GB18030 |
| `.docx` | 标准库（zipfile + ElementTree） | 只取正文段落与表格文字，图片/批注丢弃 |
| `.pdf` | `pypdf`（可选安装） | 按页提取文本；扫描件无文字层会明确失败，不糊弄 |

两条硬约束
----------
1. **不做任何"美化"改写**：解析结果就是后续 `text[start:end]` 的底稿。
   一旦在这里重排段落，`start_line` 就会对不上原文，引用真实性直接失效。
2. 解析失败一律抛 `KB_PARSE_FAILED`，由上层标记文档 `failed`，
   **不写任何向量**——坏文件不能污染已有索引。
"""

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
    """解析结果。

    page_starts: 每一页正文在 `text` 中的起始字符偏移（PDF 才有）。
                 切块时用二分查到这个数组，就能给每个片段标上页码。
    """

    text: str
    file_type: str
    page_starts: tuple[int, ...] = ()
    warnings: tuple[str, ...] = ()


def _decode_text(data: bytes) -> tuple[str, tuple[str, ...]]:
    """按 BOM → UTF-8 → GB18030 的顺序解码，最后兜底替换非法字节。"""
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
    """统一成 \\n：否则 Windows 的 \\r\\n 会让行号算错一倍。"""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _parse_text(data: bytes) -> tuple[str, tuple[str, ...]]:
    text, warnings = _decode_text(data)
    # Markdown 里的 \x0b/\x0c 等控制字符会让前端展示错乱，统一成空格
    text = text.replace("\x0b", " ").replace("\x0c", "\n")
    return _normalize_newlines(text), warnings


def _parse_docx(data: bytes) -> tuple[str, tuple[str, ...]]:
    """直接从 OOXML 里抽段落文字，避免为解析一个文件引入 python-docx。"""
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

    text = "\n\n".join(paragraphs)
    return text, ("DOCX 行号以解析后的纯文本为准（原始 Word 无稳定行号）",)


def _parse_pdf(data: bytes) -> tuple[str, tuple[int, ...], tuple[str, ...]]:
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover - 取决于是否装可选依赖
        raise KBError(
            KBCode.KB_PARSE_FAILED,
            "未安装 PDF 解析依赖，请执行 pip install pypdf 后重试（或改用 .md/.txt）",
        ) from None

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - pypdf 异常类型很杂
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
        except Exception:  # noqa: BLE001 - 单页失败不应让整篇失败
            logger.warning("PDF 某一页文本提取失败，已跳过该页")
            page_text = ""
        page_text = _normalize_newlines(page_text).strip()
        page_starts.append(offset)
        block = f"{page_text}\n\n" if page_text else ""
        texts.append(block)
        offset += len(block)

    text = "".join(texts).strip()
    warnings: list[str] = ["PDF 行号按解析后纯文本计算，页码随 chunk 元数据给出"]
    if not text:
        raise KBError(
            KBCode.KB_PARSE_FAILED,
            "PDF 没有可提取的文字层（可能是扫描件），当前版本不做 OCR",
        )
    return text, tuple(page_starts), tuple(warnings)


def parse_bytes(data: bytes, file_type: str) -> ParsedDoc:
    """按类型解析。`file_type` 只接受 md/txt/pdf/docx。"""
    file_type = file_type.lower()

    if file_type in {"md", "txt"}:
        text, warnings = _parse_text(data)
    elif file_type == "docx":
        text, warnings = _parse_docx(data)
    elif file_type == "pdf":
        text, page_starts, warnings = _parse_pdf(data)
        if not text.strip():
            raise KBError(KBCode.KB_PARSE_FAILED, "PDF 内容为空")
        return ParsedDoc(text=text, file_type=file_type, page_starts=page_starts, warnings=warnings)
    else:
        raise KBError(KBCode.KB_UNSUPPORTED_TYPE, f"不支持的解析类型：{file_type}")

    text = text.strip()
    if not text:
        raise KBError(KBCode.KB_PARSE_FAILED, "文档没有可索引的文本内容")
    return ParsedDoc(text=text, file_type=file_type, warnings=warnings)
