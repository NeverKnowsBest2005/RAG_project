"""多轮上下文组装、token 预算与指代改写。"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from memory.preferences import (
    Preference,
    build_preference_block,
)


DEFAULT_CONTEXT_BUDGET_TOKENS = 6000
DEFAULT_KEEP_TURNS = 6
DEFAULT_TRIGGER_RATIO = 0.6

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
FOLLOWUP_PREFIX_RE = re.compile(
    r"^(那|那么|这个|那个|上述|该|还有|换成|如果是|继续)"
)
FOLLOWUP_SUFFIX_RE = re.compile(
    r"(呢|吗|怎么样|如何|怎么办|怎么弄|怎么申请|具体呢)[?？]?$"
)
TOPIC_NOISE_RE = re.compile(
    r"(请问|公司|我们|你们|的|有|是|多少|几天|怎么|如何|什么|哪些|吗|呢|可以|能|需要|要|会|多久|[?？])"
)
GENERIC_ENTITIES = {"流程", "材料", "条件", "标准", "时间", "额度", "政策", "规定"}


def estimate_tokens(text: str) -> int:
    """轻量 token 估算：中文约 1 字 1 token，英文约 4 字符 1 token。"""
    text = str(text or "")
    if not text:
        return 0

    cjk_count = len(CJK_RE.findall(text))
    other_count = max(0, len(text) - cjk_count)
    return max(1, math.ceil(cjk_count + other_count / 4))


def normalize_history(history: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []

    for item in history or []:
        if not isinstance(item, dict):
            continue

        role = str(item.get("role", "")).strip()
        if role not in {"user", "assistant", "tool"}:
            continue

        content = str(item.get("content", "") or "").strip()
        if not content:
            continue

        message = {
            "role": role,
            "content": content,
            "message_id": str(item.get("message_id", "") or ""),
        }

        for key in ("name", "tool_call_id", "created_at"):
            if item.get(key):
                message[key] = item[key]

        if role == "tool":
            for key in ("hit_count", "chunk_ids"):
                if key in item:
                    message[key] = item[key]

        result.append(message)

    return result


@dataclass
class MemoryContext:
    user_id: str = "demo-user"
    session_id: str = ""
    message_id: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)
    summary: str | None = None
    summary_tokens: int = 0
    summary_covered_message_id: str | None = None
    preferences: list[Preference] = field(default_factory=list)
    compressed: bool = False
    kept_turns: int = 0
    inference_enabled: bool = True
    compression_failed: bool = False
    budget_tokens: int = DEFAULT_CONTEXT_BUDGET_TOKENS

    @classmethod
    def from_payload(cls, payload: Any) -> "MemoryContext":
        if isinstance(payload, cls):
            return payload
        if not isinstance(payload, dict):
            payload = {}

        summary = payload.get("summary")
        if summary is not None:
            summary = str(summary).strip() or None

        preferences: list[Preference] = []
        for item in payload.get("preferences", []) or []:
            try:
                preferences.append(
                    item if isinstance(item, Preference) else Preference.from_dict(item)
                )
            except (TypeError, ValueError):
                continue

        history = normalize_history(payload.get("history", []))
        summary_tokens = payload.get("summary_tokens", 0)
        if not isinstance(summary_tokens, int):
            summary_tokens = estimate_tokens(summary or "")
        if summary and summary_tokens <= 0:
            summary_tokens = estimate_tokens(summary)

        budget = payload.get("budget_tokens", DEFAULT_CONTEXT_BUDGET_TOKENS)
        if not isinstance(budget, int) or budget < 200:
            budget = DEFAULT_CONTEXT_BUDGET_TOKENS

        return cls(
            user_id=str(payload.get("user_id") or "demo-user"),
            session_id=str(payload.get("session_id") or ""),
            message_id=str(payload.get("message_id") or ""),
            history=history,
            summary=summary,
            summary_tokens=summary_tokens,
            summary_covered_message_id=payload.get(
                "summary_covered_message_id"
            ),
            preferences=preferences,
            compressed=bool(payload.get("compressed", False)),
            kept_turns=int(payload.get("kept_turns", 0) or 0),
            inference_enabled=bool(payload.get("inference_enabled", True)),
            compression_failed=bool(payload.get("compression_failed", False)),
            budget_tokens=budget,
        )

    @property
    def last_user_question(self) -> str:
        for item in reversed(self.history):
            if item.get("role") == "user":
                return str(item.get("content", ""))
        return ""


@dataclass
class ContextBuildResult:
    messages: list[dict[str, Any]]
    kept_turns: int
    compressed: bool
    summary_tokens: int
    applied_preferences: list[str]
    prompt_tokens: int
    dropped_messages: int
    truncated: bool
    rewritten_question: str


def _last_user_question(history: Iterable[dict[str, Any]]) -> str:
    for item in reversed(list(history)):
        if item.get("role") == "user":
            return str(item.get("content", ""))
    return ""


def _extract_topic(text: str) -> str:
    topic = TOPIC_NOISE_RE.sub("", str(text or "")).strip()
    topic = re.sub(r"\s+", " ", topic)
    return topic[:20].strip()


def resolve_followup(
    question: str,
    history: Iterable[dict[str, Any]],
) -> str:
    """把“那病假呢 / 那二线城市呢”改写成可独立检索的问题。

    这是确定性兜底改写；如果模型侧另有改写，可优先使用模型结果。
    """
    question = str(question or "").strip()
    if not question:
        return question

    history = list(history or [])
    last = _last_user_question(history)
    if not last:
        return question

    is_followup = bool(
        FOLLOWUP_PREFIX_RE.search(question)
        or FOLLOWUP_SUFFIX_RE.search(question)
        or (len(question) <= 8 and any(mark in question for mark in ("那", "呢")))
    )
    if not is_followup:
        return question

    topic = _extract_topic(last)
    raw_entity = FOLLOWUP_PREFIX_RE.sub("", question).strip("，,。. ?？")
    entity = FOLLOWUP_SUFFIX_RE.sub("", raw_entity).strip("，,。. ")

    if any(
        phrase in raw_entity
        for phrase in ("怎么申请", "如何申请", "怎么弄", "怎么办")
    ):
        if topic:
            return f"{topic} 怎么申请"
        return "怎么申请"

    intent_terms = (
        "申请",
        "流程",
        "标准",
        "天数",
        "多少天",
        "多少",
        "多久",
        "几天",
        "条件",
        "材料",
        "审批",
        "额度",
        "时间",
        "政策",
        "规定",
    )
    intent = next((term for term in intent_terms if term in last), "")

    if not entity or entity in {"这个", "那个", "上述", "该", "具体"}:
        if topic and intent:
            return f"{topic} {intent}"
        return topic or question

    if entity in GENERIC_ENTITIES and topic:
        return f"{topic} {entity}"

    if not intent:
        return entity

    if intent and intent not in entity:
        return f"{entity} {intent}"

    return entity or question


class ContextBuilder:
    """组装 system + 最近多轮 + 当前问题，并执行 token 预算裁剪。"""

    def __init__(
        self,
        *,
        budget_tokens: int = DEFAULT_CONTEXT_BUDGET_TOKENS,
        keep_turns: int = DEFAULT_KEEP_TURNS,
        trigger_ratio: float = DEFAULT_TRIGGER_RATIO,
    ) -> None:
        self.budget_tokens = budget_tokens
        self.keep_turns = keep_turns
        self.trigger_ratio = trigger_ratio

    def should_compress(self, context: MemoryContext) -> bool:
        history_tokens = sum(
            estimate_tokens(item.get("content", ""))
            for item in context.history
        )
        total = (
            history_tokens
            + estimate_tokens(context.summary or "")
            + (context.summary_tokens if context.summary else 0)
        )
        return total >= self.budget_tokens * self.trigger_ratio

    def build(
        self,
        context: MemoryContext,
        question: str,
        system_prompt: str,
        *,
        rewritten_question: str | None = None,
    ) -> ContextBuildResult:
        rewritten = rewritten_question or question

        history = [
            item
            for item in context.history
            if item.get("role") in {"user", "assistant"}
        ]
        keep_n = max(2, self.keep_turns * 2)
        kept = history[-keep_n:] if len(history) > keep_n else list(history)

        preference_block, applied_keys = build_preference_block(
            context.preferences
        )
        system_parts = [system_prompt]
        if preference_block:
            system_parts.append(preference_block)
        if context.summary:
            system_parts.append(
                "对话历史摘要（只用于理解上下文，不作为新的制度依据）：\n"
                + context.summary
            )

        system_content = "\n\n".join(part for part in system_parts if part)

        user_content = question
        if rewritten and rewritten != question:
            user_content = (
                f"{question}\n\n"
                f"（结合多轮上下文，可理解为：{rewritten}）"
            )

        base_tokens = (
            estimate_tokens(system_content)
            + estimate_tokens(user_content)
            + sum(estimate_tokens(item.get("content", "")) for item in kept)
        )
        dropped = len(history) - len(kept)
        truncated = False

        # 预算不足时优先丢掉最旧的原文，不阻塞本轮回答
        while kept and base_tokens > context.budget_tokens:
            removed = kept.pop(0)
            dropped += 1
            truncated = True
            base_tokens -= estimate_tokens(removed.get("content", ""))

        # 至少保留最近一条 user
        if not kept and history:
            last_user = next(
                (item for item in reversed(history) if item["role"] == "user"),
                None,
            )
            if last_user:
                kept = [last_user]
                base_tokens += estimate_tokens(last_user.get("content", ""))

        kept_turns = sum(1 for item in kept if item.get("role") == "user")

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_content},
            *kept,
            {"role": "user", "content": user_content},
        ]

        context.compressed = bool(context.summary)
        context.kept_turns = kept_turns

        return ContextBuildResult(
            messages=messages,
            kept_turns=kept_turns,
            compressed=bool(context.summary),
            summary_tokens=context.summary_tokens,
            applied_preferences=applied_keys,
            prompt_tokens=base_tokens,
            dropped_messages=dropped,
            truncated=truncated,
            rewritten_question=rewritten,
        )
