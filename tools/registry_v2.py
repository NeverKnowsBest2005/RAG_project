"""工具注册表 v2（M3-01）。

与 v1 的 ``tools/registry.py`` 并存：

* v1 仍然只认识 ``kb_search``，供旧 ``agent/orchestrator.py`` 使用；
* v2 增加命名空间、完整 JSON Schema、参数校验、超时和统一信封；
* 旧 ``TOOLS_SCHEMA`` / ``execute_tool`` 的行为不变。

设计边界
--------
1. 工具 handler 接受 ``(args, context)``，返回 ``data`` 字典；信封由本模块生成。
2. handler 抛出的 ``ToolError`` 会转成可识别的业务错误码；其他异常统一收敛，
   绝不让异常穿透到 Agent / SSE。
3. 每个调用都有 ``trace_id``，审计只记录参数哈希，不记录参数正文。
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Any, Callable

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_MS = 8000
_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="tool-v2")

#: v2 工具 handler：(已校验参数, 调用上下文) -> data
ToolHandlerV2 = Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]


class ToolError(Exception):
    """工具业务错误；错误码会原样进入信封。"""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass(frozen=True)
class ToolSpecV2:
    name: str
    namespace: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandlerV2
    timeout_ms: int = DEFAULT_TIMEOUT_MS
    version: str = "2.0"
    tags: tuple[str, ...] = field(default_factory=tuple)

    def json_schema(self) -> dict[str, Any]:
        schema = dict(self.parameters or {})
        schema.setdefault("type", "object")
        schema.setdefault("properties", {})
        schema.setdefault("required", [])
        return schema

    def openai_schema(self) -> dict[str, Any]:
        """渲染为 OpenAI function calling 的 tools 项。"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.json_schema(),
            },
        }

    def mcp_schema(self) -> dict[str, Any]:
        """渲染为 MCP tools/list 的条目。"""
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.json_schema(),
        }


_REGISTRY_V2: dict[str, ToolSpecV2] = {}
_LOADED = False


def register_tool_v2(
    name: str,
    *,
    namespace: str,
    description: str,
    parameters: dict[str, Any],
    handler: ToolHandlerV2,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    version: str = "2.0",
    tags: tuple[str, ...] = (),
) -> ToolSpecV2:
    if not name or not name.isidentifier():
        raise ValueError(f"工具名必须是非空标识符，实际是 {name!r}")
    if not callable(handler):
        raise TypeError("handler 必须可调用")
    if timeout_ms <= 0:
        raise ValueError("timeout_ms 必须大于 0")

    spec = ToolSpecV2(
        name=name,
        namespace=namespace,
        description=description,
        parameters=dict(parameters or {}),
        handler=handler,
        timeout_ms=int(timeout_ms),
        version=version,
        tags=tuple(tags),
    )
    _REGISTRY_V2[name] = spec
    return spec


def ensure_tools_loaded() -> None:
    """延迟导入工具模块，避免 ``function_calling`` 与工具模块循环导入。"""
    global _LOADED
    if _LOADED:
        return
    _LOADED = True
    for module in ("tools.kb_tool", "tools.ticket_tools", "tools.skill_tools"):
        try:
            importlib.import_module(module)
        except Exception:  # pragma: no cover - 导入失败应显式暴露，但不能让 getter 崩
            logger.exception("加载工具模块失败：%s", module)


def get_tool_v2(name: str) -> ToolSpecV2 | None:
    ensure_tools_loaded()
    return _REGISTRY_V2.get(name)


def tool_names_v2() -> list[str]:
    ensure_tools_loaded()
    return sorted(_REGISTRY_V2)


def get_tools_schema_v2(namespace: str | None = None) -> list[dict[str, Any]]:
    ensure_tools_loaded()
    specs = [
        spec
        for name, spec in _REGISTRY_V2.items()
        if namespace is None or spec.namespace == namespace
    ]
    return [spec.openai_schema() for spec in sorted(specs, key=lambda item: item.name)]


def get_mcp_tools_v2(namespace: str | None = None) -> list[dict[str, Any]]:
    ensure_tools_loaded()
    specs = [
        spec
        for spec in _REGISTRY_V2.values()
        if namespace is None or spec.namespace == namespace
    ]
    return [spec.mcp_schema() for spec in sorted(specs, key=lambda item: item.name)]


# ---------------------------------------------------------------------------
# JSON Schema 校验（只覆盖本项目用到的关键字，不引入 jsonschema 依赖）
# ---------------------------------------------------------------------------


def _is_object(value: Any) -> bool:
    return isinstance(value, dict)


def _type_matches(value: Any, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "null":
        return value is None
    return True


def _apply_defaults(value: Any, schema: dict[str, Any]) -> Any:
    if not isinstance(schema, dict):
        return value
    if isinstance(value, dict) and schema.get("type") == "object":
        result = dict(value)
        properties = schema.get("properties") or {}
        if isinstance(properties, dict):
            for key, child in properties.items():
                if key not in result and isinstance(child, dict) and "default" in child:
                    result[key] = child["default"]
        return result
    return value


def _validate_node(value: Any, schema: dict[str, Any], path: str) -> None:
    if not isinstance(schema, dict):
        return

    if "enum" in schema and value not in schema["enum"]:
        raise ToolError(
            "TOOL_ARG_INVALID",
            f"{path} 必须是 {schema['enum']} 之一",
        )

    expected = schema.get("type")
    if isinstance(expected, list):
        if value is None and "null" in expected:
            return
        if not any(_type_matches(value, item) for item in expected):
            raise ToolError("TOOL_ARG_INVALID", f"{path} 类型不匹配，期望 {expected}")
    elif isinstance(expected, str):
        if value is None and expected != "null":
            raise ToolError("TOOL_ARG_INVALID", f"{path} 不能为 null")
        if not _type_matches(value, expected):
            raise ToolError(
                "TOOL_ARG_INVALID",
                f"{path} 类型不匹配，期望 {expected}，实际 {type(value).__name__}",
            )

    if isinstance(value, str):
        if "minLength" in schema and len(value) < int(schema["minLength"]):
            raise ToolError("TOOL_ARG_INVALID", f"{path} 长度不能小于 {schema['minLength']}")
        if "maxLength" in schema and len(value) > int(schema["maxLength"]):
            raise ToolError("TOOL_ARG_INVALID", f"{path} 长度不能大于 {schema['maxLength']}")
        if schema.get("pattern"):
            import re

            if re.search(str(schema["pattern"]), value) is None:
                raise ToolError("TOOL_ARG_INVALID", f"{path} 格式不合法")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise ToolError("TOOL_ARG_INVALID", f"{path} 不能小于 {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            raise ToolError("TOOL_ARG_INVALID", f"{path} 不能大于 {schema['maximum']}")

    if isinstance(value, list):
        if "minItems" in schema and len(value) < int(schema["minItems"]):
            raise ToolError("TOOL_ARG_INVALID", f"{path} 至少需要 {schema['minItems']} 项")
        if "maxItems" in schema and len(value) > int(schema["maxItems"]):
            raise ToolError("TOOL_ARG_INVALID", f"{path} 最多允许 {schema['maxItems']} 项")
        items = schema.get("items")
        if isinstance(items, dict):
            for index, item in enumerate(value):
                _validate_node(item, items, f"{path}[{index}]")

    if isinstance(value, dict):
        properties = schema.get("properties")
        required = schema.get("required") or []
        if isinstance(required, list):
            for key in required:
                if key not in value:
                    raise ToolError("TOOL_ARG_INVALID", f"缺少必填参数 {path}.{key}" if path != "args" else f"缺少必填参数 {key}")
        if isinstance(properties, dict):
            for key, child in properties.items():
                if key in value:
                    _validate_node(value[key], child, f"{path}.{key}" if path != "args" else key)
        if schema.get("additionalProperties") is False and isinstance(properties, dict):
            unknown = set(value) - set(properties)
            if unknown:
                raise ToolError("TOOL_ARG_INVALID", f"未知参数：{', '.join(sorted(unknown))}")


def validate_tool_args(spec: ToolSpecV2, args: Any) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise ToolError("TOOL_ARG_INVALID", "工具参数必须是 JSON 对象")
    normalized = _apply_defaults(args, spec.json_schema())
    _validate_node(normalized, spec.json_schema(), "args")
    return normalized


# ---------------------------------------------------------------------------
# 执行与信封
# ---------------------------------------------------------------------------


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _error_code_for(name: str) -> str:
    if name.startswith("ticket_"):
        return "TICKET_UNAVAILABLE"
    if name.startswith("kb_"):
        return "KB_UNAVAILABLE"
    return "TOOL_EXECUTION_ERROR"


def _fail(name: str, code: str, message: str, started: float, trace_id: str) -> dict[str, Any]:
    return {
        "ok": False,
        "tool": name,
        "error": {"code": code, "message": message},
        "latency_ms": _elapsed_ms(started),
        "trace_id": trace_id,
    }


def _audit(
    *,
    trace_id: str,
    context: dict[str, Any],
    name: str,
    args: Any,
    ok: bool,
    latency_ms: int,
    error_code: str | None,
) -> None:
    try:
        from tools.audit import audit_tool_call

        audit_tool_call(
            trace_id=trace_id,
            context=context,
            tool=name,
            args=args,
            ok=ok,
            latency_ms=latency_ms,
            error_code=error_code,
        )
    except Exception:  # 审计失败不能影响工具结果
        logger.exception("工具审计写入失败")


def _execute_local(
    spec: ToolSpecV2,
    normalized: dict[str, Any],
    context: dict[str, Any],
) -> dict[str, Any]:
    future = _EXECUTOR.submit(spec.handler, normalized, context)
    try:
        return future.result(timeout=spec.timeout_ms / 1000.0)
    except FutureTimeout:
        future.cancel()
        raise ToolError("TOOL_TIMEOUT", f"工具 {spec.name} 执行超时") from None


def execute_tool_v2(
    name: str,
    args: Any,
    *,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """执行 v2 工具，返回统一信封；**永不抛异常**。"""
    started = time.perf_counter()
    ctx = dict(context or {})
    trace_id = str(ctx.get("trace_id") or uuid.uuid4().hex[:12])
    ctx.setdefault("trace_id", trace_id)
    ctx.setdefault("tool_backend", os.getenv("TOOL_BACKEND", "local").strip().lower() or "local")
    ctx.setdefault("mcp_fallback", os.getenv("MCP_FALLBACK_LOCAL", "1"))

    spec = get_tool_v2(name)
    if spec is None:
        result = _fail(name, "UNKNOWN_TOOL", f"未注册的工具：{name}", started, trace_id)
        _audit(
            trace_id=trace_id,
            context=ctx,
            name=name,
            args=args,
            ok=False,
            latency_ms=result["latency_ms"],
            error_code="UNKNOWN_TOOL",
        )
        return result

    try:
        normalized = validate_tool_args(spec, args)
    except ToolError as exc:
        result = _fail(name, exc.code, exc.message, started, trace_id)
        _audit(
            trace_id=trace_id,
            context=ctx,
            name=name,
            args=args,
            ok=False,
            latency_ms=result["latency_ms"],
            error_code=exc.code,
        )
        return result
    except Exception:
        logger.exception("工具参数校验异常：%s", name)
        result = _fail(name, "TOOL_ARG_INVALID", "工具参数校验失败", started, trace_id)
        _audit(
            trace_id=trace_id,
            context=ctx,
            name=name,
            args=args,
            ok=False,
            latency_ms=result["latency_ms"],
            error_code="TOOL_ARG_INVALID",
        )
        return result

    backend = str(ctx.get("tool_backend") or "local").lower()
    if backend == "mcp":
        try:
            from tools.mcp_client import get_mcp_client

            result = get_mcp_client().call_tool(name, normalized, ctx)
            if isinstance(result, dict) and result.get("ok") is True:
                result.setdefault("trace_id", trace_id)
                return result
            error = (result or {}).get("error") if isinstance(result, dict) else None
            error_code = str((error or {}).get("code") or "MCP_UNAVAILABLE")
            # 业务错误（例如 TICKET_NOT_FOUND）必须原样返回，不能伪装成
            # “MCP 不可用”后回退本地，否则会掩盖真实的用户错误。
            if error_code not in {"MCP_UNAVAILABLE", "MCP_TIMEOUT", "MCP_TOOL_ERROR"}:
                result = dict(result or {})
                result.setdefault("tool", name)
                result["ok"] = False
                result.setdefault("latency_ms", _elapsed_ms(started))
                result.setdefault("trace_id", trace_id)
                _audit(
                    trace_id=trace_id,
                    context=ctx,
                    name=name,
                    args=normalized,
                    ok=False,
                    latency_ms=int(result.get("latency_ms") or 0),
                    error_code=error_code,
                )
                return result
            raise ToolError(
                "MCP_UNAVAILABLE",
                str((error or {}).get("message") or "MCP 工具调用失败"),
            )
        except Exception as exc:
            fallback = str(ctx.get("mcp_fallback", "1")).lower() not in {"0", "false", "no"}
            if not fallback:
                result = (
                    exc
                    if isinstance(exc, dict)
                    else _fail(name, "MCP_UNAVAILABLE", f"MCP 不可用：{type(exc).__name__}", started, trace_id)
                )
                _audit(
                    trace_id=trace_id,
                    context=ctx,
                    name=name,
                    args=normalized,
                    ok=False,
                    latency_ms=result["latency_ms"],
                    error_code="MCP_UNAVAILABLE",
                )
                return result
            logger.warning("MCP 调用失败，回退本地工具：%s", exc)

    try:
        data = _execute_local(spec, normalized, ctx)
    except ToolError as exc:
        result = _fail(name, exc.code, exc.message, started, trace_id)
        _audit(
            trace_id=trace_id,
            context=ctx,
            name=name,
            args=normalized,
            ok=False,
            latency_ms=result["latency_ms"],
            error_code=exc.code,
        )
        return result
    except Exception:
        logger.exception("工具执行失败：%s", name)
        result = _fail(name, _error_code_for(name), "工具执行失败，请稍后重试", started, trace_id)
        _audit(
            trace_id=trace_id,
            context=ctx,
            name=name,
            args=normalized,
            ok=False,
            latency_ms=result["latency_ms"],
            error_code=result["error"]["code"],
        )
        return result

    if not isinstance(data, dict):
        result = _fail(name, _error_code_for(name), "工具返回格式异常", started, trace_id)
        _audit(
            trace_id=trace_id,
            context=ctx,
            name=name,
            args=normalized,
            ok=False,
            latency_ms=result["latency_ms"],
            error_code=result["error"]["code"],
        )
        return result

    result = {
        "ok": True,
        "tool": name,
        "data": data,
        "latency_ms": _elapsed_ms(started),
        "trace_id": trace_id,
    }
    _audit(
        trace_id=trace_id,
        context=ctx,
        name=name,
        args=normalized,
        ok=True,
        latency_ms=result["latency_ms"],
        error_code=None,
    )
    return result
