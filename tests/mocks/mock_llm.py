"""可脚本化的 LLM 替身。

用途：让成员五（Agent）、成员三（工具）在**真实模型接口还没写好的时候**
就能跑通自己的逻辑，也让我（成员六）能在不调用真实 API 的前提下做回归测试。

用法
----
    from tests.mocks import MockLLM

    # 场景一：先检索，再作答（最常见的正常链路）
    llm = MockLLM([
        {"type": "tool_call", "tool": "kb_search", "args": {"query": "年假"}},
        {"type": "text", "content": "根据《员工手册》，年假为 5 个工作日。"},
    ])

    # 场景二：模型一直要求调工具（测 MAX_TOOL_ITERATIONS）
    llm = MockLLM.always_tool_call()

    # 场景三：模型超时
    llm = MockLLM.timeout()

    # 拿到流式增量
    for chunk in llm.stream(messages, tools=[KB_SEARCH_SCHEMA]):
        if chunk.delta:
            print(chunk.delta, end="")

约定
----
MockLLM 抛出的 LLMError.code 取值与 `docs/接口规范.md` 的错误码表一致
（`LLM_TIMEOUT` / `LLM_UPSTREAM_ERROR`），这样上层不需要为 mock 单独写分支。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Iterator


class LLMError(Exception):
    """模拟模型调用失败。上层应按 code 决定发什么 error 事件。"""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or code
        super().__init__(f"{code}: {self.message}")


@dataclass
class LLMChunk:
    """一行流式输出。"""

    delta: str = ""
    tool_call: dict[str, Any] | None = None
    finish_reason: str | None = None


@dataclass
class MockLLM:
    """按脚本逐轮返回内容的假模型。"""

    script: list[dict[str, Any]] = field(default_factory=list)
    default: dict[str, Any] | None = None
    #: 每次 stream 调用时把 text 切成多大的片段（模拟 token 粒度）
    chunk_size: int = 4
    #: 每片之间等多久（毫秒）。设成 20 左右能让流式测试有可供观测的时间差
    token_delay_ms: int = 0

    calls: list[dict[str, Any]] = field(default_factory=list)
    _cursor: int = 0

    # ---- 内部 ----

    def _next_turn(self) -> dict[str, Any]:
        if self._cursor < len(self.script):
            turn = self.script[self._cursor]
            self._cursor += 1
            return turn
        if self.default is not None:
            return self.default
        return {"type": "text", "content": "（MockLLM 的脚本已经用完，请补充 script）"}

    # ---- 对外接口 ----

    def stream(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> Iterator[LLMChunk]:
        """流式返回。成员五的 Agent 循环应该消费这个。"""
        self.calls.append({"messages": list(messages), "tools": tools})
        turn = self._next_turn()
        kind = turn.get("type")

        if kind == "timeout":
            time.sleep(float(turn.get("seconds", 0.05)))
            raise LLMError("LLM_TIMEOUT", "模型响应超时")

        if kind == "error":
            raise LLMError(turn.get("code", "LLM_UPSTREAM_ERROR"), turn.get("message", ""))

        if kind == "tool_call":
            yield LLMChunk(
                tool_call={
                    "tool": turn.get("tool", "kb_search"),
                    "args": turn.get("args", {}),
                    "call_id": turn.get("call_id", f"c-{len(self.calls):03d}"),
                },
                finish_reason="tool_calls",
            )
            return

        if kind == "text":
            content = turn.get("content", "")
            size = max(1, int(turn.get("chunk_size", self.chunk_size)))
            delay = float(turn.get("token_delay_ms", self.token_delay_ms)) / 1000.0
            for start in range(0, len(content), size):
                if delay:
                    time.sleep(delay)
                yield LLMChunk(delta=content[start : start + size])
            yield LLMChunk(finish_reason="stop")
            return

        raise ValueError(f"MockLLM 不认识这种 turn: {turn!r}")

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None, **_: Any) -> dict[str, Any]:
        """非流式版本，返回 OpenAI 风格的一个 response 对象。"""
        text_parts: list[str] = []
        tool_call = None
        for chunk in self.stream(messages, tools):
            if chunk.delta:
                text_parts.append(chunk.delta)
            if chunk.tool_call:
                tool_call = chunk.tool_call
        message: dict[str, Any] = {"role": "assistant", "content": "".join(text_parts)}
        if tool_call:
            message["tool_calls"] = [tool_call]
        return {"choices": [{"message": message, "finish_reason": "tool_calls" if tool_call else "stop"}]}

    # ---- 断言辅助 ----

    def assert_tool_called(self, tool: str = "kb_search") -> None:
        for call in self.calls:
            for msg in call["messages"]:
                if msg.get("role") == "tool" and msg.get("name") == tool:
                    return
        raise AssertionError(f"期望模型至少请求过一次 {tool!r}，实际没有")

    # ---- 常用场景的快捷构造 ----

    @classmethod
    def tool_then_answer(
        cls,
        answer: str,
        *,
        tool: str = "kb_search",
        args: dict[str, Any] | None = None,
    ) -> "MockLLM":
        """一轮工具调用 + 一轮作答。"""
        return cls(
            [
                {"type": "tool_call", "tool": tool, "args": args or {"query": "年假"}},
                {"type": "text", "content": answer},
            ]
        )

    @classmethod
    def always_tool_call(cls, tool: str = "kb_search", args: dict[str, Any] | None = None) -> "MockLLM":
        """永远要求调工具 —— 专门用来验证 MAX_TOOL_ITERATIONS 生效。"""
        return cls(default={"type": "tool_call", "tool": tool, "args": args or {"query": "年假"}})

    @classmethod
    def timeout(cls, seconds: float = 0.05) -> "MockLLM":
        return cls([{"type": "timeout", "seconds": seconds}])

    @classmethod
    def upstream_error(cls) -> "MockLLM":
        return cls([{"type": "error", "code": "LLM_UPSTREAM_ERROR"}])

    @classmethod
    def plain(cls, content: str) -> "MockLLM":
        return cls([{"type": "text", "content": content}])
