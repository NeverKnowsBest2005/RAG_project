"""模型层与工具函数单元测试（不访问外网）。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from app import llm
from app.errors import ErrorCode, LLMError, from_upstream_status
from app.providers import PRESETS, resolve
from app.schemas import StreamChunk
from app.sse import iter_sse_events, parse_sse_frames


async def test_iter_sse_events_handles_partial_frames():
    async def lines():
        yield "event: token"
        yield 'data: {"delta": "员"}'
        yield ""
        yield ": ping"
        yield ""
        yield "event: done"
        yield 'data: {"finish_reason": "stop"}'
        yield ""

    events = [event async for event in iter_sse_events(lines())]

    assert events == [
        ("token", {"delta": "员"}),
        ("done", {"finish_reason": "stop"}),
    ]


def test_parse_sse_frames_accepts_crlf():
    text = 'event: start\r\ndata: {"session_id": "a"}\r\n\r\n'
    assert parse_sse_frames(text) == [("start", {"session_id": "a"})]


def test_parse_sse_frames_rejects_broken_json():
    with pytest.raises(ValueError):
        parse_sse_frames("event: x\ndata: {broken\n\n")


def test_provider_preset_defaults():
    resolved = resolve("deepseek")
    assert resolved.base_url == PRESETS["deepseek"].base_url
    assert resolved.model == PRESETS["deepseek"].default_model
    assert resolved.is_known is True


def test_provider_override_wins_over_preset():
    resolved = resolve(
        "deepseek",
        base_url_override="http://gateway.local/v1/",
        model_override="my-model",
    )
    assert resolved.base_url == "http://gateway.local/v1"
    assert resolved.model == "my-model"


def test_unknown_provider_falls_back_to_generic():
    resolved = resolve("not-exist", base_url_override="http://x/v1", model_override="m")
    assert resolved.is_known is False
    assert resolved.name == "not-exist"
    assert resolved.base_url == "http://x/v1"


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, ErrorCode.LLM_AUTH_ERROR),
        (403, ErrorCode.LLM_AUTH_ERROR),
        (429, ErrorCode.LLM_RATE_LIMIT),
        (504, ErrorCode.LLM_TIMEOUT),
        (500, ErrorCode.LLM_UPSTREAM_ERROR),
        (400, ErrorCode.LLM_UPSTREAM_ERROR),
    ],
)
def test_error_code_mapping(status, expected):
    assert from_upstream_status(status) is expected


def _fake_settings(**overrides):
    base = dict(
        mode="real",
        is_mock=False,
        timeout=5.0,
        model="test-model",
        temperature=0.1,
        max_tokens=32,
        supports_tools=True,
        base_url="http://test.local/v1",
        chat_path="/chat/completions",
        endpoint="http://test.local/v1/chat/completions",
        api_key="sk-test",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


async def test_stream_timeout_maps_to_llm_timeout(monkeypatch):
    fake = _fake_settings(timeout=0.05)

    async def slow(*args, **kwargs):
        await asyncio.sleep(1.0)
        yield StreamChunk(kind="content", delta="late")

    monkeypatch.setattr(llm, "get_settings", lambda: fake)
    monkeypatch.setattr(llm, "_stream_real", slow)

    with pytest.raises(LLMError) as excinfo:
        async for _ in llm.stream_chat([{"role": "user", "content": "hi"}]):
            pass

    assert excinfo.value.code is ErrorCode.LLM_TIMEOUT


async def test_tools_passthrough_and_stream_parsing(monkeypatch):
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        body = (
            'data: {"choices":[{"delta":{"content":"员工"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"年假"},"finish_reason":null}]}\n\n'
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, text=body)

    fake = _fake_settings()
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(llm, "get_settings", lambda: fake)
    monkeypatch.setattr(llm, "_client", client)

    tools = [
        {
            "type": "function",
            "function": {"name": "kb_search", "parameters": {"type": "object"}},
        }
    ]
    chunks = [
        chunk
        async for chunk in llm.stream_chat(
            [{"role": "user", "content": "年假"}], tools=tools
        )
    ]
    await client.aclose()
    monkeypatch.setattr(llm, "_client", None)

    assert captured["payload"]["stream"] is True
    assert captured["payload"]["tools"] == tools
    assert captured["payload"]["tool_choice"] == "auto"
    assert "".join(c.delta for c in chunks if c.kind == "content") == "员工年假"
    assert any(c.kind == "finish" and c.finish_reason == "stop" for c in chunks)


async def test_upstream_auth_error_does_not_leak_response_body(monkeypatch):
    """上游 401 的响应体可能回显 Key，error.message 里绝不能带出去（契约 §4.3）。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"error": {"message": "Your api key: sk-verysecret1234567890 is invalid"}},
        )

    fake = _fake_settings()
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(llm, "get_settings", lambda: fake)
    monkeypatch.setattr(llm, "_client", client)

    with pytest.raises(LLMError) as excinfo:
        async for _ in llm.stream_chat([{"role": "user", "content": "hi"}]):
            pass
    await client.aclose()
    monkeypatch.setattr(llm, "_client", None)

    err = excinfo.value
    assert err.code is ErrorCode.LLM_AUTH_ERROR
    assert err.fatal is True
    assert "sk-verysecret" not in err.message
    assert "api key" not in err.message.lower()
    assert "鉴权失败" in err.message


async def test_upstream_500_error_message_is_generic(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="internal stack: /srv/app/main.py Traceback")

    fake = _fake_settings()
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(llm, "get_settings", lambda: fake)
    monkeypatch.setattr(llm, "_client", client)

    with pytest.raises(LLMError) as excinfo:
        async for _ in llm.stream_chat([{"role": "user", "content": "hi"}]):
            pass
    await client.aclose()
    monkeypatch.setattr(llm, "_client", None)

    err = excinfo.value
    assert err.code is ErrorCode.LLM_UPSTREAM_ERROR
    assert "Traceback" not in err.message
    assert "/srv/app" not in err.message
    assert "HTTP 500" in err.message
