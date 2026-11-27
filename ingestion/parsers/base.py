"""Parser contracts shared by all document formats (M4-01)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class ParseError(Exception):
    """A parser failure that can be reported without leaking internals."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass
class ParsedPage:
    text: str
    page_no: int | None = None
    start_line: int = 1
    end_line: int = 1
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedDocument:
    text: str
    pages: list[ParsedPage] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.pages and self.text:
            self.pages = [
                ParsedPage(
                    text=self.text,
                    page_no=None,
                    start_line=1,
                    end_line=max(1, self.text.count("\n") + 1),
                )
            ]

    @property
    def page_count(self) -> int:
        return len([p for p in self.pages if p.page_no is not None])

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "pages": [
                {
                    "text": page.text,
                    "page_no": page.page_no,
                    "start_line": page.start_line,
                    "end_line": page.end_line,
                    "metadata": page.metadata,
                }
                for page in self.pages
            ],
            "metadata": self.metadata,
            "warnings": self.warnings,
        }
