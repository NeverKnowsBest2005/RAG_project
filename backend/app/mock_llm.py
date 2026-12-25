"""Mock 模型（v1.1）：在没有密钥时提供与真实模式同构的输出。

不是「另一个接口」，而是 llm.stream_chat() 内部的一条实现分支，
因此前端代码在 Mock 与真实模式之间切换时完全不需要改动。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence

from .config import get_settings
from .schemas import CitationRef, StreamChunk

_CHUNK_SIZE = 3

#: Mock 答案：带 [1][2] 引用标记，让前端在 Mock 阶段就能把「正文标记 ↔ 引用卡片」对上
_MOCK_ANSWER_TEMPLATE = (
    "关于「{question}」，根据《员工手册》第 3 章第 2 条：员工入职满一年后，"
    "每年享有 5 天带薪年假；入职满 10 年后增加至 10 天[1]。"
    "年假需提前 3 个工作日申请，由直属主管审批[2]。"
    "以上结论来自知识库检索结果，引用原文见下方来源。"
)

#: Mock 示例引用：字段与 v1.1 契约完全一致（source_path 仅为占位，真实来源由成员四/五提供）
_MOCK_REFS: tuple[dict[str, object], ...] = (
    {
        "ref_id": 1,
        "chunk_id": "员工手册.md::c0012",
        "doc_name": "员工手册.md",
        "chunk_index": 12,
        "score": 0.87,
        "source_path": "docs/knowledge_base/sample/员工手册.md",
        "start_line": 12,
        "text": "第 3 章第 2 条 员工入职满一年后，每年享有 5 天带薪年假；入职满 10 年后增加至 10 天。",
    },
    {
        "ref_id": 2,
        "chunk_id": "考勤制度.md::c0005",
        "doc_name": "考勤制度.md",
        "chunk_index": 5,
        "score": 0.62,
        "source_path": "docs/knowledge_base/sample/考勤制度.md",
        "start_line": 5,
        "text": "年假需提前 3 个工作日在 OA 系统提交申请，由直属主管审批。",
    },
)


def _last_user_message(messages: Sequence[dict]) -> str:
    for message in reversed(list(messages)):
        if message.get("role") == "user":
            return str(message.get("content") or "")
    return ""


def _split(text: str, size: int = _CHUNK_SIZE) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)]


async def stream_mock(messages: Sequence[dict]) -> AsyncIterator[StreamChunk]:
    """按小块产出答案，模拟真实的流式打字效果。"""
    settings = get_settings()
    delay = settings.mock_delay_ms / 1000

    if settings.mock_tool_call:
        # 用于验证 Function Calling 链路：先吐一次工具调用增量
        yield StreamChunk(
            kind="tool_call",
            tool_call={
                "index": 0,
                "id": "mock-call-1",
                "name": "kb_search",
                "arguments": json.dumps({"query": _last_user_message(messages)}, ensure_ascii=False),
            },
        )
        if delay:
            await asyncio.sleep(delay)

    answer = _MOCK_ANSWER_TEMPLATE.format(question=_last_user_message(messages))
    for piece in _split(answer):
        yield StreamChunk(kind="content", delta=piece)
        if delay:
            await asyncio.sleep(delay)

    yield StreamChunk(kind="finish", finish_reason="stop")


def mock_refs() -> list[CitationRef]:
    return [CitationRef(**item) for item in _MOCK_REFS]
