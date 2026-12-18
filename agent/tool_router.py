"""Agent v2 的工具意图路由与本地/MCP 工具适配。"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from agent.skills import SkillToolProvider


TICKET_QUERY_MARKERS = (
    "查询工单",
    "工单查询",
    "工单进度",
    "工单状态",
    "工单号",
    "我的工单",
    "我提交的工单",
    "看看工单",
    "工单列表",
    "工单怎么样",
)

TICKET_CREATE_MARKERS = (
    "报修",
    "故障",
    "创建工单",
    "提交工单",
    "提一张",
    "提个工单",
    "申请维修",
    "无法打印",
    "打印机坏了",
    "坏了",
    "修一下",
)

KB_MARKERS = (
    "制度",
    "政策",
    "规定",
    "流程",
    "标准",
    "年假",
    "病假",
    "事假",
    "婚假",
    "产假",
    "报销",
    "差旅",
    "住宿",
    "采购",
    "合同",
    "信息安全",
    "密码",
    "入职",
    "转正",
    "绩效",
    "晋升",
    "薪酬",
    "福利",
    "知识库",
)


@dataclass(frozen=True)
class Intent:
    kind: str
    allowed_tools: tuple[str, ...]
    reason: str


def classify_intent(question: str) -> Intent:
    q = str(question or "")

    skill_markers = ("使用技能", "按技能", "SKILL", "年假计算", "报销预审", "转人工")
    if any(marker in q for marker in skill_markers):
        return Intent(
            kind="skill",
            allowed_tools=(
                "skill_list",
                "skill_load",
                "kb_search",
                "kb_get_document",
                "ticket_create",
                "ticket_query",
            ),
            reason="识别到技能或转人工意图",
        )

    has_ticket = "工单" in q or any(marker in q for marker in TICKET_CREATE_MARKERS)
    wants_query = any(marker in q for marker in TICKET_QUERY_MARKERS)
    wants_create = any(marker in q for marker in TICKET_CREATE_MARKERS)
    has_kb = any(marker in q for marker in KB_MARKERS)

    if has_ticket and wants_query:
        return Intent(
            kind="ticket_query",
            allowed_tools=("ticket_query",),
            reason="识别到工单查询意图",
        )

    if has_ticket and wants_create:
        if has_kb and "根据" in q:
            return Intent(
                kind="both",
                allowed_tools=(
                    "kb_search",
                    "kb_get_document",
                    "ticket_create",
                    "ticket_query",
                ),
                reason="同时涉及知识库依据与工单创建",
            )
        return Intent(
            kind="ticket_create",
            allowed_tools=("ticket_create",),
            reason="识别到工单创建意图",
        )

    if "工单" in q:
        return Intent(
            kind="ticket_query",
            allowed_tools=("ticket_query",),
            reason="识别到工单关键词",
        )

    if has_kb:
        return Intent(
            kind="kb",
            allowed_tools=("kb_search", "kb_get_document"),
            reason="识别到企业知识库意图",
        )

    return Intent(
        kind="general",
        allowed_tools=(),
        reason="一般问答",
    )


class ToolProvider(Protocol):
    def schemas(self) -> list[dict]: ...

    def execute(self, name: str, args: dict, context: dict) -> dict: ...


class DefaultToolProvider:
    """适配成员三的 tools.function_calling（延迟导入，避免测试依赖）。"""

    def __init__(self, backend: str = "local") -> None:
        self.backend = backend

    def _module(self):
        try:
            from tools import function_calling
        except ImportError as exc:
            raise RuntimeError("tools.function_calling 尚未实现") from exc
        return function_calling

    def schemas(self) -> list[dict]:
        module = self._module()
        getter = getattr(module, "get_tools_schema_v2", None)
        if not callable(getter):
            raise RuntimeError("tools.function_calling.get_tools_schema_v2 未实现")
        return list(getter())

    def execute(self, name: str, args: dict, context: dict) -> dict:
        module = self._module()
        executor = getattr(module, "execute_tool_v2", None)
        if not callable(executor):
            raise RuntimeError("tools.function_calling.execute_tool_v2 未实现")

        merged_context = dict(context)
        merged_context["tool_backend"] = self.backend
        return executor(name, args, context=merged_context)


class ToolRouter:
    def __init__(
        self,
        provider: ToolProvider | None = None,
        *,
        backend: str = "local",
        skill_provider: SkillToolProvider | None = None,
    ) -> None:
        self.provider = provider or DefaultToolProvider(backend)
        self.skill_provider = skill_provider

    def schemas_for(self, intent: Intent) -> list[dict]:
        schemas = self.provider.schemas()
        if intent.kind == "skill" and self.skill_provider is not None:
            existing = {
                item.get("function", {}).get("name")
                for item in schemas
                if isinstance(item, dict)
            }
            for item in self.skill_provider.schemas():
                name = item.get("function", {}).get("name")
                if name not in existing:
                    schemas.append(item)
        if not intent.allowed_tools:
            return schemas

        filtered = []
        for item in schemas:
            function = item.get("function") if isinstance(item, dict) else None
            name = function.get("name") if isinstance(function, dict) else None
            if name in intent.allowed_tools:
                filtered.append(item)

        return filtered or schemas

    def prepare_args(
        self,
        name: str,
        args: dict,
        *,
        rewritten_question: str,
        original_question: str,
    ) -> dict:
        args = dict(args or {})

        if name != "kb_search":
            return args

        query = str(args.get("query", "") or "").strip()
        if not query:
            args["query"] = rewritten_question or original_question
            return args

        if (
            rewritten_question
            and rewritten_question != original_question
            and (
                any(marker in query for marker in ("那", "这个", "上述", "该"))
                or query.strip() == original_question.strip()
            )
        ):
            args["query"] = rewritten_question

        return args

    def execute(
        self,
        name: str,
        args: dict,
        context: dict,
    ) -> dict:
        trace_id = str(uuid.uuid4().hex[:12])
        started = time.perf_counter()

        try:
            if name in SkillToolProvider.names and self.skill_provider is not None:
                result = self.skill_provider.execute(name, args, context)
            else:
                result = self.provider.execute(name, args, context)
        except Exception as exc:
            result = {
                "ok": False,
                "tool": name,
                "error": {
                    "code": "MCP_UNAVAILABLE" if name.startswith("ticket_") else "KB_UNAVAILABLE",
                    "message": f"工具执行失败：{type(exc).__name__}",
                },
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "trace_id": trace_id,
            }

        if not isinstance(result, dict):
            result = {
                "ok": False,
                "tool": name,
                "error": {
                    "code": "MCP_UNAVAILABLE" if name.startswith("ticket_") else "KB_UNAVAILABLE",
                    "message": "工具返回格式异常",
                },
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "trace_id": trace_id,
            }

        result.setdefault("latency_ms", int((time.perf_counter() - started) * 1000))
        result.setdefault("trace_id", trace_id)
        return result


def dedupe_key(name: str, args: dict) -> str:
    return name + "::" + json.dumps(
        args,
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
