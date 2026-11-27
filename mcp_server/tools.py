"""MCP Server 的工具与资源定义（M3-04）。"""

from __future__ import annotations

from typing import Any

MCP_SERVER_NAME = "rag-kb-mcp"
MCP_SERVER_VERSION = "1.0.0"
MCP_PROTOCOL_VERSION = "2024-11-05"


def tool_definitions() -> list[dict[str, Any]]:
    from tools.function_calling import get_mcp_tools_v2

    return get_mcp_tools_v2()


def call_tool(name: str, arguments: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    from tools.function_calling import execute_tool_v2

    return execute_tool_v2(
        name,
        arguments,
        context={**context, "tool_backend": "local"},
    )
