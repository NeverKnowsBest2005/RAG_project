"""SSE 编解码工具（v1.1）。

编码：服务端把事件拼成 ``event: xxx\\ndata: {...}\\n\\n``；
心跳：长时间没有事件时插入 ``: ping\\n\\n`` 注释帧（SSE 规范中前端/解析器一律忽略），
      避免代理或浏览器把「长时间静默」误判成断流（v1.1 新增硬性要求）。
解码：解析器按行缓冲、空行提交，能正确处理 TCP 分包导致的残帧。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Mapping
from contextlib import suppress
from typing import Any

#: 心跳间隔（秒）：契约要求「空闲超过 15s 必须发一帧注释」，这里取 15s。
HEARTBEAT_INTERVAL_SEC = 15.0


def sse_event(event: str, data: Mapping[str, Any]) -> str:
    """拼装一帧 SSE 消息。结尾必须是两个换行，否则前端读不到完整帧。"""
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n"


def sse_comment(text: str) -> str:
    """注释帧，可用作心跳（前端会忽略）。"""
    return f": {text}\n\n"


def heartbeat_frame() -> str:
    """契约规定的心跳帧：一行 SSE 注释。"""
    return sse_comment("ping")


async def with_heartbeat(
    source: AsyncIterator[str],
    interval: float = HEARTBEAT_INTERVAL_SEC,
) -> AsyncIterator[str]:
    """把帧流的「等待上游」时间切成 interval 段，超时先发心跳，不取消上游。

    实现要点：同一时刻只允许一个 ``__anext__`` 在飞；心跳时 **不取消** 它，
    只等下一轮再收结果。否则取消 async generator 的 anext 会让上游状态不可预测。
    """
    if interval <= 0:
        async for frame in source:
            yield frame
        return

    iterator = source.__aiter__()
    pending: asyncio.Future[str] | None = None
    try:
        while True:
            if pending is None:
                pending = asyncio.ensure_future(iterator.__anext__())
            done, _ = await asyncio.wait({pending}, timeout=interval)
            if not done:
                yield heartbeat_frame()
                continue
            finished, pending = pending, None
            try:
                frame = finished.result()
            except StopAsyncIteration:
                return
            yield frame
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
            with suppress(asyncio.CancelledError, StopAsyncIteration):
                await pending
        aclose = getattr(iterator, "aclose", None)
        if aclose is not None:
            with suppress(RuntimeError, StopAsyncIteration):
                await aclose()


def _parse_block(block: str) -> tuple[str, Any] | None:
    """解析单个事件块；无 data 行（如纯注释）返回 None。"""
    event = "message"
    data_lines: list[str] = []

    for raw_line in block.split("\n"):
        line = raw_line.rstrip("\r")
        if not line or line.startswith(":"):
            continue
        field_name, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if field_name == "event":
            event = value
        elif field_name == "data":
            data_lines.append(value)

    if not data_lines:
        return None

    raw = "\n".join(data_lines)
    if raw == "[DONE]":
        return event, None
    try:
        return event, json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"SSE data 段不是合法 JSON: {raw[:200]!r}") from exc


def parse_sse_frames(text: str) -> list[tuple[str, Any]]:
    """把一整段 SSE 文本解析成 (event, data) 列表。

    用于测试与前端实现参考；生产链路是流式的，不会一次性拿到全文。
    """
    frames: list[tuple[str, Any]] = []
    normalized = text.replace("\r\n", "\n")
    for block in normalized.split("\n\n"):
        parsed = _parse_block(block)
        if parsed is not None:
            frames.append(parsed)
    return frames


async def iter_sse_events(lines: AsyncIterator[str]) -> AsyncIterator[tuple[str, Any]]:
    """流式解析：逐行喂入，按空行提交一帧，正确处理跨包残帧。"""
    buffer = ""
    async for line in lines:
        buffer += line.rstrip("\r\n") + "\n"
        while "\n\n" in buffer:
            block, buffer = buffer.split("\n\n", 1)
            parsed = _parse_block(block)
            if parsed is not None:
                yield parsed
