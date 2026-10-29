"""SSE 心跳与错误载荷单元测试（v1.1）。"""

from __future__ import annotations

import asyncio

from app.errors import ErrorCode, LLMError
from app.sse import heartbeat_frame, with_heartbeat


async def test_heartbeat_frame_format():
    """心跳必须是 SSE 注释帧：以冒号开头、以空行结束，前端解析器会忽略。"""
    frame = heartbeat_frame()
    assert frame.startswith(": ")
    assert frame.endswith("\n\n")
    assert "event:" not in frame and "data:" not in frame


async def test_with_heartbeat_inserts_frames_when_upstream_is_slow():
    """上游超过 interval 没有产出时，必须先发心跳，再继续转发真正的帧。"""

    async def slow_source():
        await asyncio.sleep(0.05)
        yield 'event: token\ndata: {"delta": "hi"}\n\n'

    frames = [frame async for frame in with_heartbeat(slow_source(), interval=0.01)]

    assert any(frame.startswith(": ") for frame in frames), "没有插入心跳帧"
    assert any(frame.startswith("event: token") for frame in frames), "真实帧丢了"


async def test_with_heartbeat_passthrough_when_fast():
    async def fast_source():
        yield "event: done\ndata: {}\n\n"

    frames = [frame async for frame in with_heartbeat(fast_source(), interval=1.0)]
    assert frames == ["event: done\ndata: {}\n\n"]


def test_llm_error_payload_has_fatal():
    payload = LLMError(ErrorCode.LLM_TIMEOUT, "模型响应超时").to_payload()
    assert payload == {"code": "LLM_TIMEOUT", "message": "模型响应超时", "fatal": True}

    non_fatal = LLMError(ErrorCode.TOOL_ARG_INVALID, "参数缺失").to_payload()
    assert non_fatal["fatal"] is False
