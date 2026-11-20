"""模型层：全项目唯一的模型调用出口。

对外只暴露 stream_chat() / collect()，成员三（Function Calling）与成员五（Agent）
都通过这两个函数调用模型，不直接碰 httpx 或供应商 SDK。

设计要点：
- 未配置密钥 → 自动转 mock_llm，接口行为完全一致；
- 直接打 OpenAI 兼容的 /chat/completions，不引入官方 SDK，规避版本漂移；
- tools / tool_choice 原样透传（本模块不定义工具、不解析工具语义）。
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx

from .config import get_settings
from .errors import ErrorCode, LLMError, from_upstream_status
from .mock_llm import stream_mock
from .schemas import StreamChunk

logger = logging.getLogger(__name__)

_client: httpx.AsyncClient | None = None


async def init_client() -> None:
    """在 FastAPI lifespan 中创建共享连接池。"""
    global _client
    if _client is not None and not _client.is_closed:
        return
    settings = get_settings()
    _client = httpx.AsyncClient(
        timeout=httpx.Timeout(settings.timeout, connect=10.0),
        limits=httpx.Limits(max_connections=50, max_keepalive_connections=10),
    )


async def aclose_client() -> None:
    global _client
    if _client is not None and not _client.is_closed:
        await _client.aclose()
    _client = None


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(get_settings().timeout, connect=10.0),
            limits=httpx.Limits(max_connections=50, max_keepalive_connections=10),
        )
    return _client


def _build_payload(
    settings: Any,
    messages: Sequence[dict],
    tools: list[dict] | None,
    tool_choice: str | dict | None,
    temperature: float | None,
    max_tokens: int | None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": settings.model,
        "messages": list(messages),
        "stream": True,
        "temperature": settings.temperature if temperature is None else temperature,
        "max_tokens": settings.max_tokens if max_tokens is None else max_tokens,
    }
    if tools and settings.supports_tools:
        payload["tools"] = tools
        payload["tool_choice"] = tool_choice or "auto"
    return payload


def _upstream_error_message(code: ErrorCode, status: int) -> str:
    """把上游失败收敛成不含原始响应体的可读文案。

    契约要求 error.message 不得包含 API Key、内部路径、堆栈；上游 401 的响应体里
    通常会回显（部分）Key 和 request_id，因此原始 body 只写服务端日志，不下发前端。
    """
    if code is ErrorCode.LLM_AUTH_ERROR:
        return "模型服务鉴权失败（请检查 LLM_API_KEY 配置）"
    if code is ErrorCode.LLM_RATE_LIMIT:
        return "模型服务限流，请稍后重试"
    if code is ErrorCode.LLM_TIMEOUT:
        return "模型响应超时"
    return f"模型服务返回异常（HTTP {status}）"


async def _stream_real(
    settings: Any,
    messages: Sequence[dict],
    tools: list[dict] | None = None,
    tool_choice: str | dict | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> AsyncIterator[StreamChunk]:
    """真实调用：手写 SSE 解析，只取 delta 内容与 tool_calls 增量。"""
    payload = _build_payload(settings, messages, tools, tool_choice, temperature, max_tokens)
    headers = {
        "Authorization": f"Bearer {settings.api_key}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    client = _get_client()
    tool_calls: dict[int, dict[str, Any]] = {}

    try:
        async with client.stream(
            "POST", settings.endpoint, json=payload, headers=headers
        ) as response:
            if response.status_code >= 400:
                body = (await response.aread()).decode("utf-8", "replace")[:500]
                code = from_upstream_status(response.status_code)
                # 原始响应体只写服务端日志：可能含上游回显的 Key、request_id 等信息
                logger.warning("上游返回 %s：%s", response.status_code, body)
                raise LLMError(
                    code,
                    _upstream_error_message(code, response.status_code),
                    upstream_status=response.status_code,
                )

            async for line in response.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if not raw:
                    continue
                if raw == "[DONE]":
                    break
                try:
                    obj = json.loads(raw)
                except json.JSONDecodeError:
                    continue

                choices = obj.get("choices") or [{}]
                choice = choices[0] if choices else {}
                delta = choice.get("delta") or {}

                content = delta.get("content")
                if content:
                    yield StreamChunk(kind="content", delta=content)

                for call in delta.get("tool_calls") or []:
                    index = int(call.get("index", 0))
                    slot = tool_calls.setdefault(
                        index, {"index": index, "id": None, "name": "", "arguments": ""}
                    )
                    if call.get("id"):
                        slot["id"] = call["id"]
                    function = call.get("function") or {}
                    if function.get("name"):
                        slot["name"] += function["name"]
                    if function.get("arguments"):
                        slot["arguments"] += function["arguments"]
                    yield StreamChunk(kind="tool_call", tool_call=dict(slot))

                finish_reason = choice.get("finish_reason")
                if finish_reason:
                    yield StreamChunk(kind="finish", finish_reason=finish_reason)

    except httpx.TimeoutException as exc:
        logger.warning("模型调用超时：%s", exc.__class__.__name__)
        raise LLMError(ErrorCode.LLM_TIMEOUT, "模型响应超时") from exc
    except httpx.HTTPError as exc:
        logger.warning("上游连接失败：%s", exc)
        raise LLMError(
            ErrorCode.LLM_UPSTREAM_ERROR, "模型服务连接失败，请稍后重试"
        ) from exc


async def stream_chat(
    messages: Sequence[dict],
    tools: list[dict] | None = None,
    tool_choice: str | dict | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> AsyncIterator[StreamChunk]:
    """统一流式调用入口。

    - 无密钥 / FORCE_MOCK=true：走 Mock，事件结构与真实模式一致；
    - 有密钥：调用真实模型，逐块产出 StreamChunk。
    """
    settings = get_settings()

    if settings.is_mock:
        async for chunk in stream_mock(messages):
            yield chunk
        return

    generator = _stream_real(
        settings,
        messages,
        tools=tools,
        tool_choice=tool_choice,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    try:
        while True:
            try:
                chunk = await asyncio.wait_for(generator.__anext__(), timeout=settings.timeout)
            except StopAsyncIteration:
                break
            except (asyncio.TimeoutError, TimeoutError) as exc:
                raise LLMError(
                    ErrorCode.LLM_TIMEOUT, f"模型响应超时（超过 {settings.timeout:g} 秒）"
                ) from exc
            yield chunk
    finally:
        await generator.aclose()


async def collect(
    messages: Sequence[dict],
    **kwargs: Any,
) -> tuple[str, list[dict], str | None]:
    """非流式便捷封装：把流聚合为 (完整答案, 工具调用列表, 结束原因)。"""
    parts: list[str] = []
    calls: dict[int, dict] = {}
    finish_reason: str | None = None

    async for chunk in stream_chat(messages, **kwargs):
        if chunk.kind == "content":
            parts.append(chunk.delta)
        elif chunk.kind == "tool_call" and chunk.tool_call:
            calls[int(chunk.tool_call.get("index", 0))] = chunk.tool_call
        elif chunk.kind == "finish":
            finish_reason = chunk.finish_reason

    return "".join(parts), [calls[key] for key in sorted(calls)], finish_reason
