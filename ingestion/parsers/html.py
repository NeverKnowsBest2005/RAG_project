"""HTML parser. BeautifulSoup is optional; stdlib fallback keeps CI dependency-free."""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

from .base import ParsedDocument, ParsedPage, ParseError

_BLOCK_TAGS = {
    "p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
    "section", "article", "header", "footer", "pre", "blockquote", "table",
}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._in_title = False
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript"}:
            self._skip += 1
        if tag == "title":
            self._in_title = True
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"} and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._in_title:
            self.title += data
        elif data.strip():
            self.parts.append(data)

    def text(self) -> str:
        lines = [" ".join(part.split()) for part in "".join(self.parts).splitlines()]
        return "\n".join(line for line in lines if line)


def parse_html(path: Path) -> ParsedDocument:
    raw = path.read_text(encoding="utf-8", errors="replace")
    title = ""
    try:
        from bs4 import BeautifulSoup  # type: ignore

        soup = BeautifulSoup(raw, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        text = soup.get_text("\n")
        text = "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())
    except ImportError:
        parser = _TextExtractor()
        parser.feed(raw)
        text = parser.text()
        title = parser.title.strip()

    if not text.strip():
        raise ParseError("EMPTY_CONTENT", "HTML 没有可提取的正文")
    return ParsedDocument(
        text=text,
        pages=[ParsedPage(text=text, page_no=None, start_line=1, end_line=max(1, text.count("\n") + 1))],
        metadata={"format": "html", "title": title, "line_count": max(1, text.count("\n") + 1)},
    )
