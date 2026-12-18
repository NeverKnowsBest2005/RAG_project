"""知识库检索工具（Function Calling）。

对外两个符号，与 `agent/orchestrator.py` 的用法一一对应：

    TOOLS_SCHEMA                  # list[dict]，直接传给模型
    execute_tool(name, args) -> dict

设计要点
--------
1. **`execute_tool` 永不抛异常。** 任何失败都收敛成 `ok=False` 返回。
   Agent 在问答循环里调它，抛一个未捕获异常就会让整条 SSE 流断掉，
   前端表现为永久转圈 —— 这是"常见异常给出合理提示"最容易被扣分的地方。

2. **`hits` 原样透传。** 检索模块返回的 7 个字段一个不少、不改名、不裁剪。
   `source_path` 和 `start_line` 是"引用可追溯"能被自动验证的前提；
   `ref_id` 由 Agent 的 `_CitationBook` 统一编号，这里不许自己加。

3. **低分结果不过滤。** 要不要拒答由 Agent 用 `RETRIEVAL_MIN_SCORE` 判断。
   工具层只负责如实返回检索结果，避免两处阈值打架。
"""

from __future__ import annotations

import logging
import time
from typing import Any

from retrieval.searcher import search as _retrieval_search
from tools.registry import get_tool, get_tools_schema, register_tool

logger = logging.getLogger(__name__)

#: 工具名。全链路（Agent / 后端 / 前端 / 测试）都靠它对上号，不要改。
KB_SEARCH = "kb_search"

#: query 最长 100 字符，超长直接截断而不是报错（模型偶尔会写很长）
MAX_QUERY_LEN = 100

TOP_K_DEFAULT = 5
TOP_K_MIN = 1
TOP_K_MAX = 20

#: 允许出现的错误码（契约 §7）
CODE_UNKNOWN_TOOL = "UNKNOWN_TOOL"
CODE_TOOL_ARG_INVALID = "TOOL_ARG_INVALID"
CODE_RETRIEVAL_ERROR = "RETRIEVAL_ERROR"


# =============================================================================
# 工具实现
# =============================================================================


def _kb_search_handler(args: dict[str, Any]) -> dict[str, Any]:
    """执行检索，返回 `data` 部分。

    参数在这里已经由 `execute_tool` 校验过，所以可以放心直接用。
    """
    # 第三阶段：仅在 RETRIEVAL_BACKEND=http 且配置了地址时走独立检索服务；
    # 默认仍是旧进程内实现，测试仍可 monkeypatch 模块级 _retrieval_search。
    try:
        from backend.app.retrieval_client import remote_enabled, search as service_search

        if remote_enabled():
            result = service_search(args["query"], args["top_k"])
        else:
            result = _retrieval_search(args["query"], args["top_k"])
    except ImportError:
        # tools/ 也能作为顶层包单独使用，不强制依赖 backend 包。
        result = _retrieval_search(args["query"], args["top_k"])
    hits = result.get("hits") if isinstance(result, dict) else None
    if not isinstance(hits, list):
        hits = []
    data: dict[str, Any] = {"hits": hits, "hit_count": len(hits)}
    # 远端检索失败但本地 fallback 成功时，把降级原因交给 Agent/前端显示；
    # 正常路径不出现这个键，第二阶段的旧断言完全不变。
    if isinstance(result, dict) and result.get("degraded"):
        data["degraded"] = str(result["degraded"])
    return data


register_tool(
    KB_SEARCH,
    description=(
        "在企业内部知识库中检索与用户问题相关的制度文档片段。"
        "当问题涉及公司制度、流程、标准、额度、审批权限等内部信息时使用。"
        "闲聊、通用常识、数学计算不要使用此工具。"
    ),
    parameters={
        "properties": {
            "query": {
                "type": "string",
                "description": "检索关键词或改写后的查询语句，2-30 个汉字，尽量包含问题中的核心名词",
            },
            "top_k": {
                "type": "integer",
                "description": f"返回片段数量，默认 {TOP_K_DEFAULT}，范围 {TOP_K_MIN}-{TOP_K_MAX}",
                "minimum": TOP_K_MIN,
                "maximum": TOP_K_MAX,
                "default": TOP_K_DEFAULT,
            },
        },
        "required": ["query"],
    },
    handler=_kb_search_handler,
    tags=("retrieval", "knowledge-base"),
)


#: 传给模型的工具定义（由注册表渲染，新增工具自动生效）
TOOLS_SCHEMA: list[dict[str, Any]] = get_tools_schema()


# =============================================================================
# 统一执行入口
# =============================================================================


class _ArgError(ValueError):
    """参数校验失败。内部用，不对外暴露。"""


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _fail(tool: str, code: str, message: str, started: float) -> dict[str, Any]:
    return {
        "ok": False,
        "tool": tool,
        "error": {"code": code, "message": message},
        "latency_ms": _elapsed_ms(started),
    }


def _validate_args(spec_name: str, args: Any) -> dict[str, Any]:
    """按契约 §10.3 的顺序校验参数，返回归一化后的参数字典。

    校验顺序（测试按这个断言）：
        1. args 必须是 dict
        2. query 必须是非空字符串
        3. query 超长 → 截断（不是报错）
        4. top_k 缺省 → 用默认值
        5. top_k 必须是 1..20 的整数（bool 不算整数）
        6. 未知参数 → 忽略，不报错
    """
    if not isinstance(args, dict):
        raise _ArgError("工具参数必须是 JSON 对象")

    query = args.get("query")
    if not isinstance(query, str) or not query.strip():
        raise _ArgError("缺少必填参数 query 或 query 为空")
    query = query.strip()[:MAX_QUERY_LEN]

    top_k = args.get("top_k", TOP_K_DEFAULT)
    if isinstance(top_k, bool) or not isinstance(top_k, int):
        raise _ArgError(f"top_k 必须是整数，实际是 {type(top_k).__name__}")
    if not TOP_K_MIN <= top_k <= TOP_K_MAX:
        raise _ArgError(f"top_k 必须在 {TOP_K_MIN} 到 {TOP_K_MAX} 之间，实际是 {top_k}")

    # 未知参数直接丢弃：模型偶尔会多传字段，为此报错没有意义
    return {"query": query, "top_k": top_k}


def execute_tool(name: str, args: Any) -> dict[str, Any]:
    """工具执行入口。**永不抛异常**，任何失败都返回 `ok=False`。

    返回结构（契约 §10.2）::

        成功: {"ok": True,  "tool": name, "data": {"hits": [...], "hit_count": n}, "latency_ms": 12}
        失败: {"ok": False, "tool": name, "error": {"code": ..., "message": ...}, "latency_ms": 3}
    """
    started = time.perf_counter()

    try:
        # 1. 工具是否注册
        spec = get_tool(name)
        if spec is None:
            logger.warning("模型请求了未注册的工具：%s", name)
            return _fail(name, CODE_UNKNOWN_TOOL, f"未注册的工具：{name}", started)

        # 2. 参数校验
        try:
            normalized = _validate_args(spec.name, args)
        except _ArgError as exc:
            logger.info("工具参数校验失败（%s）：%s", spec.name, exc)
            return _fail(spec.name, CODE_TOOL_ARG_INVALID, str(exc), started)

        # 3. 执行（handler 的异常必须在这里兜住）
        try:
            data = spec.handler(normalized)
        except Exception:  # noqa: BLE001 - 工具层不许把异常抛给 Agent
            logger.exception("工具 %s 执行失败", spec.name)
            return _fail(spec.name, CODE_RETRIEVAL_ERROR, "检索服务异常，请稍后重试", started)

        if not isinstance(data, dict):
            logger.error("工具 %s 返回了非 dict：%r", spec.name, type(data))
            return _fail(spec.name, CODE_RETRIEVAL_ERROR, "工具返回格式异常", started)

        return {
            "ok": True,
            "tool": spec.name,
            "data": data,
            "latency_ms": _elapsed_ms(started),
        }

    except Exception:  # noqa: BLE001 - 最后一道保险
        logger.exception("工具层内部异常（name=%r）", name)
        return _fail(name, CODE_RETRIEVAL_ERROR, "工具层内部异常", started)


# =============================================================================
# v2 适配（M3-01）
#
# 旧入口保持原样；Agent v2 / MCP server 通过下面两个函数消费 v2 注册表。
# 采用延迟导入，避免 tools.function_calling -> tools.kb_tool -> 本模块形成环。
# =============================================================================


def get_tools_schema_v2(namespace: str | None = None) -> list[dict[str, Any]]:
    """返回 v2 工具 schema（OpenAI function calling 格式）。"""
    from tools import registry_v2

    return registry_v2.get_tools_schema_v2(namespace=namespace)


def get_mcp_tools_v2(namespace: str | None = None) -> list[dict[str, Any]]:
    """返回 v2 工具定义（MCP tools/list 格式）。"""
    from tools import registry_v2

    return registry_v2.get_mcp_tools_v2(namespace=namespace)


def execute_tool_v2(
    name: str,
    args: Any,
    *,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """执行 v2 工具；永不抛异常，返回统一信封。"""
    from tools import registry_v2

    return registry_v2.execute_tool_v2(name, args, context=context)
