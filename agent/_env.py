"""LLM 客户端封装：同步 chat + 流式 iter_chat。

如果你们项目已有自己的 _env.py，请不要整体覆盖，只需要合并本文件的
`iter_chat()` 和 `Message / ToolCall / Function / Usage` 类型定义。

环境变量：
    OPENAI_API_KEY / DEEPSEEK_API_KEY
    OPENAI_BASE_URL / DEEPSEEK_BASE_URL（默认 https://api.deepseek.com）
    OPENAI_MODEL / DEEPSEEK_MODEL（默认 deepseek-chat）
    LLM_TIMEOUT_SECONDS（默认 120）
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from openai import OpenAI


@dataclass
class Function:
    name: str
    arguments: str


@dataclass
class ToolCall:
    id: str
    type: str
    function: Function


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass
class Message:
    role: str = "assistant"
    content: str | None = None
    tool_calls: list[ToolCall] | None = None
    usage: Usage | None = None


_client: OpenAI | None = None


def _first_env(*names: str) -> str:
    for name in names:
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def make_client() -> OpenAI:
    global _client
    if _client is not None:
        return _client

    api_key = _first_env("OPENAI_API_KEY", "DEEPSEEK_API_KEY")
    if not api_key:
        raise RuntimeError("未配置 OPENAI_API_KEY 或 DEEPSEEK_API_KEY")

    base_url = (
        _first_env(
            "OPENAI_BASE_URL",
            "DEEPSEEK_BASE_URL",
        )
        or "https://api.deepseek.com"
    )

    timeout = float(os.getenv("LLM_TIMEOUT_SECONDS", "120"))

    _client = OpenAI(
        api_key=api_key,
        base_url=base_url,
        timeout=timeout,
    )
    return _client


def get_model_id() -> str:
    return (
        _first_env(
            "OPENAI_MODEL",
            "DEEPSEEK_MODEL",
            "LLM_MODEL",
        )
        or "deepseek-chat"
    )


def _parse_usage(value: Any) -> Usage | None:
    if value is None:
        return None

    def get(key: str) -> int:
        if isinstance(value, dict):
            item = value.get(key)
        else:
            item = getattr(value, key, None)
        return item if isinstance(item, int) else 0

    return Usage(
        prompt_tokens=get("prompt_tokens"),
        completion_tokens=get("completion_tokens"),
        total_tokens=get("total_tokens"),
    )


def _parse_tool_calls(value: Any) -> list[ToolCall] | None:
    if not value:
        return None

    calls: list[ToolCall] = []
    for item in value:
        function = getattr(item, "function", None)
        calls.append(
            ToolCall(
                id=str(getattr(item, "id", "") or ""),
                type=str(getattr(item, "type", "function") or "function"),
                function=Function(
                    name=str(getattr(function, "name", "") or ""),
                    arguments=str(getattr(function, "arguments", "{}") or "{}"),
                ),
            )
        )
    return calls or None


def chat(
    messages: list[dict],
    *,
    temperature: float = 0,
    tools: list[dict] | None = None,
    tool_choice: str | dict | None = None,
    model: str | None = None,
    client: OpenAI | None = None,
) -> Message:
    """非流式调用，用于工具决策轮。"""
    if client is None:
        client = make_client()
    if model is None:
        model = get_model_id()

    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "stream": False,
    }
    if tools:
        kwargs["tools"] = tools
    if tool_choice is not None:
        kwargs["tool_choice"] = tool_choice

    if model == "deepseek-flash":
        kwargs["extra_body"] = {"thinking": {"type": "disabled"}}
    completion = client.chat.completions.create(**kwargs)
    if not completion.choices:
        return Message(role="assistant", content=None)

    message = completion.choices[0].message
    return Message(
        role=str(getattr(message, "role", "assistant") or "assistant"),
        content=getattr(message, "content", None),
        tool_calls=_parse_tool_calls(getattr(message, "tool_calls", None)),
        usage=_parse_usage(getattr(completion, "usage", None)),
    )


def iter_chat(
    messages: list[dict],
    *,
    temperature: float = 0,
    tools: list[dict] | None = None,
    tool_choice: str | dict | None = None,
    model: str | None = None,
    client: OpenAI | None = None,
) -> Iterator[tuple[str, Any]]:
    """流式调用：先逐段 yield ("delta", 文本)，最后 yield ("message", Message)。"""
    if client is None:
        client = make_client()
    if model is None:
        model = get_model_id()

    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "stream": True,
    }
    if tools:
        kwargs["tools"] = tools
    if tool_choice is not None:
        kwargs["tool_choice"] = tool_choice

    content_parts: list[str] = []
    tool_calls_map: dict[int, dict[str, str]] = {}
    usage: Any = None

    if model == "deepseek-flash":
        kwargs["extra_body"] = {"thinking": {"type": "disabled"}}
    response = client.chat.completions.create(**kwargs)

    for chunk in response:
        if getattr(chunk, "usage", None):
            usage = chunk.usage

        if not getattr(chunk, "choices", None):
            continue

        delta = chunk.choices[0].delta
        if delta is None:
            continue

        if delta.content:
            content_parts.append(delta.content)
            yield "delta", delta.content

        if delta.tool_calls:
            for tc_delta in delta.tool_calls:
                index = getattr(tc_delta, "index", 0) or 0
                slot = tool_calls_map.setdefault(
                    index,
                    {"id": "", "name": "", "arguments": ""},
                )

                if tc_delta.id:
                    slot["id"] = tc_delta.id

                if tc_delta.function:
                    if tc_delta.function.name:
                        slot["name"] = tc_delta.function.name
                    if tc_delta.function.arguments:
                        slot["arguments"] += tc_delta.function.arguments

    tool_calls = [
        ToolCall(
            id=value["id"],
            type="function",
            function=Function(
                name=value["name"],
                arguments=value["arguments"],
            ),
        )
        for _, value in sorted(tool_calls_map.items())
    ]

    yield "message", Message(
        role="assistant",
        content="".join(content_parts) or None,
        tool_calls=tool_calls or None,
        usage=_parse_usage(usage),
    )
