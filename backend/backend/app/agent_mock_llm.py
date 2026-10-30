"""没有大模型密钥时，顶替 `orchestrator` 里模型调用的替身。

为什么需要它
------------
成员五的 Agent 通过 `chat(...)` / `iter_chat(...)` 调用大模型。没有密钥时这一步会抛异常，
整条链路（Agent → 工具 → 检索 → 引用）就完全跑不起来，也就没法验证桥接和流式是否接通。

这个替身做两件事：
1. 第一轮：返回一个 `kb_search` 的 tool_call，让 Agent 真的去检索；
2. 第二轮：把 tool 消息里的 hits 拼成答案，并**逐段** yield 出去，模拟真实模型的流式输出。

关于 `TOKEN_DELAY_MS`
---------------------
真实模型是逐 token 生成的，段与段之间通常有几十毫秒。这里加一个小延迟来模拟这个节奏，
否则 mock 会在亚毫秒内把整段答案吐完，`test_tokens_are_not_a_burst` 会误判成"假流式"。

**它不产生任何虚构内容**：答案完全由检索到的原文拼接。
所以用它跑出来的引用，真实性仍然可以被测试验证。

⚠️ 联调替身，不能作为验收依据。配了真密钥（`settings.is_mock == False`）后自动失效。
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Iterator

#: backend/backend/app/agent_mock_llm.py → 仓库根目录
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from agent._env import Function, Message, ToolCall  # noqa: E402

NO_INFO = "知识库中暂无相关信息"
MAX_CITED_REFS = 2

#: 每段吐多少字符
_DELTA_SIZE = 6

#: 段与段之间的延迟（毫秒），模拟真实模型的生成节奏
_DEFAULT_TOKEN_DELAY_MS = 10


def _token_delay_seconds() -> float:
    raw = os.getenv("LLM_MOCK_TOKEN_DELAY_MS", "")
    try:
        value = float(raw) if raw else float(_DEFAULT_TOKEN_DELAY_MS)
    except ValueError:
        value = float(_DEFAULT_TOKEN_DELAY_MS)
    return max(0.0, value) / 1000.0


def _last_user(messages: list[dict[str, Any]]) -> str:
    for message in reversed(messages):
        if message.get("role") == "user":
            return str(message.get("content") or "")
    return ""


def _compose(tool_content: str) -> str:
    """把工具返回的 hits 拼成答案。没有命中就给兜底话术。"""
    try:
        payload = json.loads(tool_content)
    except (json.JSONDecodeError, TypeError):
        return f"{NO_INFO}，检索结果格式异常，我无法基于可靠资料回答。"

    hits = payload.get("hits") if isinstance(payload, dict) else None
    if not isinstance(hits, list) or not hits:
        return (
            f"{NO_INFO}，我无法回答这个问题。"
            "建议联系相关归口部门确认，或补充相关制度文档后重试。"
        )

    parts: list[str] = []
    for hit in hits[:MAX_CITED_REFS]:
        if not isinstance(hit, dict):
            continue
        doc = str(hit.get("doc_name", "")).removesuffix(".md")
        text = " ".join(str(hit.get("text", "")).split())
        ref_id = hit.get("ref_id")
        if not doc or not text:
            continue
        parts.append(f"根据《{doc}》的规定：{text}[{ref_id}]。")

    if not parts:
        return f"{NO_INFO}，检索到的内容无法支撑回答。"
    return "".join(parts)


def _build_message(messages: list[dict[str, Any]], tool_choice: Any) -> Message:
    """决定这一轮是"发起工具调用"还是"给出最终答案"。"""
    tool_messages = [m for m in messages if m.get("role") == "tool"]

    if not tool_messages and tool_choice != "none":
        question = _last_user(messages)
        return Message(
            role="assistant",
            content=None,
            tool_calls=[
                ToolCall(
                    id="c-001",
                    type="function",
                    function=Function(
                        name="kb_search",
                        arguments=json.dumps(
                            {"query": question[:100], "top_k": 5},
                            ensure_ascii=False,
                        ),
                    ),
                )
            ],
        )

    content = _compose(str(tool_messages[-1].get("content", ""))) if tool_messages else f"{NO_INFO}。"
    return Message(role="assistant", content=content)


def chat(
    messages: list[dict[str, Any]],
    *,
    temperature: float = 0,
    tools: list[dict] | None = None,
    tool_choice: str | dict | None = None,
    model: str | None = None,
    client: Any = None,
) -> Message:
    """非流式版本，与 `_env.chat` 同签名。"""
    return _build_message(messages, tool_choice)


def iter_chat(
    messages: list[dict[str, Any]],
    *,
    temperature: float = 0,
    tools: list[dict] | None = None,
    tool_choice: str | dict | None = None,
    model: str | None = None,
    client: Any = None,
) -> Iterator[tuple[str, Any]]:
    """流式版本，与 `_env.iter_chat` 同签名：先逐段 ("delta", 文本)，最后 ("message", Message)。"""
    message = _build_message(messages, tool_choice)

    # 工具调用轮没有内容，直接交回完整 message
    if message.tool_calls:
        yield "message", message
        return

    text = message.content or ""
    delay = _token_delay_seconds()
    for start in range(0, len(text), _DELTA_SIZE):
        piece = text[start : start + _DELTA_SIZE]
        if delay:
            time.sleep(delay)
        yield "delta", piece

    yield "message", Message(role="assistant", content=text)
