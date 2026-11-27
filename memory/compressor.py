"""滚动摘要与 token 预算压缩。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from memory.context import (
    DEFAULT_CONTEXT_BUDGET_TOKENS,
    DEFAULT_KEEP_TURNS,
    DEFAULT_TRIGGER_RATIO,
    MemoryContext,
    estimate_tokens,
)


Summarizer = Callable[[list[dict[str, Any]], str | None], str]


@dataclass
class CompressionResult:
    summary: str | None
    summary_tokens: int
    covered_message_id: str | None
    kept_messages: list[dict[str, Any]]
    kept_turns: int
    compressed: bool
    failed: bool = False
    truncated: bool = False
    error: str | None = None

    def to_updates(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "summary_tokens": self.summary_tokens,
            "summary_covered_message_id": self.covered_message_id,
            "compressed": self.compressed,
            "compression_failed": self.failed,
            "kept_turns": self.kept_turns,
        }


def _trim_to_tokens(text: str, max_tokens: int) -> str:
    text = str(text or "").strip()
    if estimate_tokens(text) <= max_tokens:
        return text

    while text and estimate_tokens(text) > max_tokens:
        text = text[:-40].rstrip()

    return text + "…" if text else ""


def _short(text: str, limit: int = 100) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= limit else text[:limit] + "…"


def _fallback_summary(
    old_messages: Iterable[dict[str, Any]],
    existing_summary: str | None,
) -> str:
    lines: list[str] = []
    if existing_summary:
        lines.append(f"此前摘要：{_short(existing_summary, 240)}")

    for message in old_messages:
        role = message.get("role")
        if role == "tool":
            name = message.get("name", "tool")
            hit_count = message.get("hit_count", 0)
            chunk_ids = message.get("chunk_ids") or []
            ids = ",".join(str(item) for item in chunk_ids[:6])
            lines.append(
                f"工具 {name}：命中 {hit_count} 条"
                + (f"，chunk_id={ids}" if ids else "")
            )
            continue

        if role == "user":
            lines.append(f"用户：{_short(message.get('content', ''), 100)}")
        elif role == "assistant":
            lines.append(f"助手：{_short(message.get('content', ''), 100)}")

    return "\n".join(lines).strip()


class TokenBudgetCompressor:
    def __init__(
        self,
        *,
        budget_tokens: int = DEFAULT_CONTEXT_BUDGET_TOKENS,
        trigger_ratio: float = DEFAULT_TRIGGER_RATIO,
        keep_turns: int = DEFAULT_KEEP_TURNS,
        max_summary_tokens: int = 600,
    ) -> None:
        self.budget_tokens = budget_tokens
        self.trigger_ratio = trigger_ratio
        self.keep_turns = keep_turns
        self.max_summary_tokens = max_summary_tokens

    def should_compress(self, context: MemoryContext) -> bool:
        total = sum(
            estimate_tokens(item.get("content", ""))
            for item in context.history
        ) + estimate_tokens(context.summary or "")
        return total >= self.budget_tokens * self.trigger_ratio

    def compress(
        self,
        context: MemoryContext,
        summarizer: Summarizer | None = None,
    ) -> CompressionResult:
        history = list(context.history)
        keep_n = max(2, self.keep_turns * 2)
        old = history[:-keep_n] if len(history) > keep_n else []
        kept = history[-keep_n:] if len(history) > keep_n else history

        covered_id = context.summary_covered_message_id
        if covered_id and old:
            covered_index = next(
                (
                    index
                    for index, item in enumerate(old)
                    if item.get("message_id") == covered_id
                ),
                None,
            )
            if covered_index is not None:
                old = old[covered_index + 1 :]

        if not old:
            return CompressionResult(
                summary=context.summary,
                summary_tokens=context.summary_tokens,
                covered_message_id=context.summary_covered_message_id,
                kept_messages=kept,
                kept_turns=sum(1 for item in kept if item.get("role") == "user"),
                compressed=bool(context.summary),
            )

        failed = False
        error = None

        if summarizer is not None:
            try:
                summary = summarizer(old, context.summary)
            except Exception:
                failed = True
                error = "CONTEXT_COMPRESSION_FAILED"
                summary = _fallback_summary(old, context.summary)
        else:
            summary = _fallback_summary(old, context.summary)

        summary = _trim_to_tokens(summary, self.max_summary_tokens)
        covered = (
            str(old[-1].get("message_id") or "")
            or context.summary_covered_message_id
        )

        return CompressionResult(
            summary=summary or context.summary,
            summary_tokens=estimate_tokens(summary or ""),
            covered_message_id=covered,
            kept_messages=kept,
            kept_turns=sum(1 for item in kept if item.get("role") == "user"),
            compressed=True,
            failed=failed,
            truncated=failed,
            error=error,
        )

    def compress_to_budget(
        self,
        context: MemoryContext,
        summarizer: Summarizer | None = None,
    ) -> CompressionResult:
        """先滚动摘要；如果摘要后仍超预算，则标记截断。"""
        result = self.compress(context, summarizer)

        total = (
            estimate_tokens(result.summary or "")
            + sum(
                estimate_tokens(item.get("content", ""))
                for item in result.kept_messages
            )
        )
        if total > self.budget_tokens:
            result.truncated = True

        return result
