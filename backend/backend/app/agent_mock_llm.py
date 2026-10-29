"""没有大模型密钥时，顶替 `orchestrator.chat()` 的模型替身。

为什么需要它
------------
成员五的 Agent 通过 `chat(...)` 调用大模型。没有密钥时这一步会抛异常，
整条链路（Agent → 工具 → 检索 → 引用）就完全跑不起来，也就没法验证桥接是否写对。

这个替身做两件事：
1. 第一轮：返回一个 `kb_search` 的 tool_call，让 Agent 真的去检索；
2. 第二轮：把 tool 消息里的 hits 拼成答案，并带上 `[ref_id]` 引用标记。

**它不产生任何虚构内容**：答案完全由检索到的原文拼接，和 fake_server 的做法一致。
所以用它跑出来的引用，真实性仍然可以被测试验证。

⚠️ 联调替身，不能作为验收依据。配了真密钥（`settings.is_mock == False`）后自动失效。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

#: backend/backend/app/agent_mock_llm.py → 仓库根目录
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from agent.agent._env import Function, Message, ToolCall  # noqa: E402

NO_INFO = "知识库中暂无相关信息"
MAX_CITED_REFS = 2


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


def chat(
    messages: list[dict[str, Any]],
    *,
    temperature: float = 0,
    tools: list[dict] | None = None,
    tool_choice: str | dict | None = None,
    stream: bool = False,
    client: Any = None,
    model: str | None = None,
) -> Message:
    """与 `_env.chat` 同签名，返回完整的 `Message`。"""
    tool_messages = [m for m in messages if m.get("role") == "tool"]

    # 还没有检索过 → 先调工具
    if not tool_messages and tool_choice != "none":
        question = _last_user(messages)
        return Message(
            role="assistant",
            content=None,
            tool_calls=[
                ToolCall(
                    id="c-001",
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

    # 已经有检索结果（或被告知不要再调工具）→ 给最终答案
    content = _compose(str(tool_messages[-1].get("content", ""))) if tool_messages else f"{NO_INFO}。"
    return Message(role="assistant", content=content)
