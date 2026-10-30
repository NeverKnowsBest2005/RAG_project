"""工具注册表。

Function Calling 的"工具"不只是一个函数，它是三件事的组合：

1. **Schema** —— 给大模型看的定义（名字、描述、参数 JSON Schema）
2. **Handler** —— 真正执行的函数
3. **Result 归一化** —— 无论成功失败，都收敛成统一的 `ToolResult`

把这层单独抽出来，好处是加第二个工具（比如 `get_employee_info`）时
只需要 `register_tool(...)`，`execute_tool` 和 Agent 侧一行都不用改。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

#: Handler 签名：接收已校验的参数字典，返回 `data` 部分（不含 ok/tool/latency_ms）
ToolHandler = Callable[[dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class ToolSpec:
    """一个工具的完整定义。"""

    name: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandler
    #: 只用于日志/排查，不参与校验
    tags: tuple[str, ...] = field(default_factory=tuple)

    def schema(self) -> dict[str, Any]:
        """渲染成 OpenAI 兼容的 function calling schema。"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": self.parameters.get("properties", {}),
                    "required": list(self.parameters.get("required", [])),
                },
            },
        }


_REGISTRY: dict[str, ToolSpec] = {}


def register_tool(
    name: str,
    *,
    description: str,
    parameters: dict[str, Any],
    handler: ToolHandler,
    tags: tuple[str, ...] = (),
) -> ToolSpec:
    """注册（或覆盖）一个工具。

    参数
    ----
    parameters : 形如 `{"properties": {...}, "required": [...]}`，
                 会原样塞进 schema 的 `parameters.properties` / `parameters.required`
    """
    if not name or not name.isidentifier():
        raise ValueError(f"工具名必须是非空标识符，实际是 {name!r}")
    if not callable(handler):
        raise TypeError("handler 必须可调用")

    spec = ToolSpec(
        name=name,
        description=description,
        parameters=parameters,
        handler=handler,
        tags=tags,
    )
    _REGISTRY[name] = spec
    return spec


def get_tool(name: str) -> ToolSpec | None:
    return _REGISTRY.get(name)


def tool_names() -> list[str]:
    return sorted(_REGISTRY)


def get_tools_schema() -> list[dict[str, Any]]:
    """所有工具的 schema 列表，直接传给模型的 `tools` 参数。"""
    return [_REGISTRY[name].schema() for name in tool_names()]
