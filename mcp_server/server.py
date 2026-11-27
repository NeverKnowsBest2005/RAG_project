"""最小 MCP stdio server（M3-04）。

实现 MCP 2024-11-05 的核心方法，不依赖官方 SDK：
``initialize``、``tools/list``、``tools/call``、``resources/list``、
``resources/templates/list``、``resources/read``、``ping``。

协议约定
--------
* stdout 只输出 JSON-RPC 行；日志一律写 stderr；
* 工具失败不抛 JSON-RPC error，而是返回 ``isError: true`` 的 CallToolResult；
* 协议错误使用标准 JSON-RPC 错误码。

启动：``python -m mcp_server.server``
"""

from __future__ import annotations

import json
import os
import sys
import traceback
import uuid
from typing import Any

from mcp_server.resources import (
    list_resource_templates,
    list_resources,
    read_resource,
)
from mcp_server.tools import (
    MCP_PROTOCOL_VERSION,
    MCP_SERVER_NAME,
    MCP_SERVER_VERSION,
    call_tool,
    tool_definitions,
)

JSONRPC_PARSE_ERROR = -32700
JSONRPC_INVALID_REQUEST = -32600
JSONRPC_METHOD_NOT_FOUND = -32601
JSONRPC_INVALID_PARAMS = -32602
JSONRPC_INTERNAL_ERROR = -32603


def _response(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _context(params: dict[str, Any]) -> dict[str, Any]:
    meta = params.get("_meta")
    meta = meta if isinstance(meta, dict) else {}
    return {
        "user_id": str(meta.get("user_id") or os.getenv("MCP_USER_ID") or "demo-user"),
        "session_id": str(meta.get("session_id") or ""),
        "trace_id": str(meta.get("trace_id") or uuid.uuid4().hex[:12]),
        "tool_backend": "local",
    }


def _handle_initialize(request_id: Any, params: dict[str, Any]) -> dict[str, Any]:
    requested = str(params.get("protocolVersion") or MCP_PROTOCOL_VERSION)
    version = requested if requested in {MCP_PROTOCOL_VERSION} else MCP_PROTOCOL_VERSION
    return _response(
        request_id,
        {
            "protocolVersion": version,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"subscribe": False, "listChanged": False},
            },
            "serverInfo": {"name": MCP_SERVER_NAME, "version": MCP_SERVER_VERSION},
        },
    )


def _handle_tools_call(request_id: Any, params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    if not isinstance(name, str) or not name.strip():
        return _error(request_id, JSONRPC_INVALID_PARAMS, "tools/call 缺少 name")
    arguments = params.get("arguments")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return _error(request_id, JSONRPC_INVALID_PARAMS, "tools/call.arguments 必须是对象")

    result = call_tool(name, arguments, _context(params))
    ok = result.get("ok") is True
    payload: dict[str, Any] = {
        "content": [
            {
                "type": "text",
                "text": json.dumps(result, ensure_ascii=False, default=str),
            }
        ],
        "isError": not ok,
    }
    if ok and isinstance(result.get("data"), dict):
        payload["structuredContent"] = result["data"]
    return _response(request_id, payload)


def _handle_resources_read(request_id: Any, params: dict[str, Any]) -> dict[str, Any]:
    uri = params.get("uri")
    if not isinstance(uri, str) or not uri.strip():
        return _error(request_id, JSONRPC_INVALID_PARAMS, "resources/read 缺少 uri")
    try:
        return _response(request_id, read_resource(uri, _context(params)))
    except ValueError as exc:
        return _error(request_id, JSONRPC_INVALID_PARAMS, str(exc))
    except Exception:
        traceback.print_exc(file=sys.stderr)
        return _error(request_id, JSONRPC_INTERNAL_ERROR, "读取资源失败")


def handle_request(request: Any) -> dict[str, Any] | None:
    """处理单条 JSON-RPC 请求；通知返回 None。"""
    if not isinstance(request, dict):
        return _error(None, JSONRPC_INVALID_REQUEST, "请求必须是 JSON 对象")
    if request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
        return _error(request.get("id"), JSONRPC_INVALID_REQUEST, "不是合法的 JSON-RPC 2.0 请求")

    request_id = request.get("id")
    is_notification = "id" not in request
    method = request["method"]
    params = request.get("params") if isinstance(request.get("params"), dict) else {}

    if method in {"notifications/initialized", "notifications/cancelled"}:
        return None

    if method == "initialize":
        return _handle_initialize(request_id, params)
    if method == "ping":
        return _response(request_id, {})
    if method == "tools/list":
        return _response(request_id, {"tools": tool_definitions()})
    if method == "tools/call":
        return _handle_tools_call(request_id, params)
    if method == "resources/list":
        return _response(request_id, {"resources": list_resources()})
    if method == "resources/templates/list":
        return _response(request_id, {"resourceTemplates": list_resource_templates()})
    if method == "resources/read":
        return _handle_resources_read(request_id, params)
    if method == "logging/setLevel":
        return _response(request_id, {})
    if method == "shutdown":
        return _response(request_id, {})

    if is_notification:
        return None
    return _error(request_id, JSONRPC_METHOD_NOT_FOUND, f"不支持的方法：{method}")


def serve(stdin: Any = None, stdout: Any = None) -> None:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout

    for line in stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            response = _error(None, JSONRPC_PARSE_ERROR, f"JSON 解析失败：{exc.msg}")
        else:
            try:
                if isinstance(payload, list):
                    responses = [item for item in (handle_request(req) for req in payload) if item]
                    response = responses if responses else None
                else:
                    response = handle_request(payload)
            except Exception:
                traceback.print_exc(file=sys.stderr)
                response = _error(
                    payload.get("id") if isinstance(payload, dict) else None,
                    JSONRPC_INTERNAL_ERROR,
                    "服务器内部错误",
                )

        if response is None:
            continue
        try:
            stdout.write(json.dumps(response, ensure_ascii=True, separators=(",", ":")) + "\n")
            stdout.flush()
        except BrokenPipeError:
            break


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        serve()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
