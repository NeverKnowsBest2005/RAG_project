"""Function Calling 工具模块（成员三）。

对外两个符号：

    from tools.function_calling import TOOLS_SCHEMA, execute_tool

- `TOOLS_SCHEMA`  ：`list[dict]`，直接传给模型的 `tools` 参数
- `execute_tool`  ：`(name, args) -> dict`，永不抛异常
"""

from tools.function_calling import (
    KB_SEARCH,
    TOOLS_SCHEMA,
    execute_tool,
    execute_tool_v2,
    get_mcp_tools_v2,
    get_tools_schema_v2,
)
from tools.registry import get_tool, get_tools_schema, register_tool, tool_names

__all__ = [
    "KB_SEARCH",
    "TOOLS_SCHEMA",
    "execute_tool",
    "execute_tool_v2",
    "get_mcp_tools_v2",
    "get_tool",
    "get_tools_schema",
    "get_tools_schema_v2",
    "register_tool",
    "tool_names",
]
