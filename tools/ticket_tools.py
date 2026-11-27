"""工单工具（M3-03）。"""

from __future__ import annotations

from typing import Any

from services.ticket_service import (
    PRIORITIES,
    STATUSES,
    TicketError,
    create_ticket,
    query_tickets,
)
from tools.registry_v2 import ToolError, register_tool_v2


def _user_id(context: dict[str, Any]) -> str:
    return str(context.get("user_id") or "demo-user")


def _check_requester(args: dict[str, Any], user_id: str) -> None:
    requester = args.get("requester_id")
    if requester is not None and str(requester) != user_id:
        raise ToolError("TOOL_ARG_INVALID", "requester_id 必须与当前登录用户一致")


def _ticket_create(args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    user_id = _user_id(context)
    _check_requester(args, user_id)
    try:
        ticket, deduped = create_ticket(
            user_id=user_id,
            title=args.get("title"),
            description=args.get("description"),
            category=args.get("category", "general"),
            priority=args.get("priority", "normal"),
            request_id=args.get("request_id"),
        )
    except TicketError as exc:
        raise ToolError(exc.code, exc.message) from exc
    return {"ticket": ticket, "deduped": deduped}


def _ticket_query(args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    user_id = _user_id(context)
    _check_requester(args, user_id)
    try:
        tickets = query_tickets(
            user_id=user_id,
            ticket_id=args.get("ticket_id"),
            status=args.get("status"),
            limit=int(args.get("limit", 10)),
        )
    except TicketError as exc:
        raise ToolError(exc.code, exc.message) from exc

    data: dict[str, Any] = {
        "tickets": tickets,
        "total": len(tickets),
    }
    if len(tickets) == 1 and args.get("ticket_id"):
        data["ticket"] = tickets[0]
    return data


register_tool_v2(
    "ticket_create",
    namespace="ticket",
    description=(
        "为当前用户创建 IT/行政报修工单。用户描述故障、报修、申请维修时使用。"
        "request_id 用于重试幂等：同一次用户请求重试时传相同值，10 分钟内只建一张。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "title": {"type": "string", "minLength": 2, "maxLength": 120},
            "description": {"type": "string", "minLength": 2, "maxLength": 4000},
            "category": {
                "type": "string",
                "maxLength": 40,
                "default": "general",
                "description": "general/it/hr/facility 等",
            },
            "priority": {
                "type": "string",
                "enum": list(PRIORITIES),
                "default": "normal",
            },
            "request_id": {
                "type": "string",
                "maxLength": 64,
                "description": "调用方生成的幂等键；同一次用户请求重试时保持不变",
            },
            "requester_id": {
                "type": "string",
                "maxLength": 80,
                "description": "兼容 MCP 契约；必须与当前 X-User-Id/context.user_id 一致",
            },
        },
        "required": ["title", "description"],
        "additionalProperties": False,
    },
    handler=_ticket_create,
    timeout_ms=6000,
    tags=("ticket", "mcp"),
)

register_tool_v2(
    "ticket_query",
    namespace="ticket",
    description=(
        "查询当前用户提交的工单。可按 ticket_id 查单张，或按 status 查列表；"
        "不传 ticket_id/status 时返回最近的工单。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "ticket_id": {"type": "string", "maxLength": 64},
            "requester_id": {
                "type": "string",
                "maxLength": 80,
                "description": "兼容 MCP 契约；必须与当前用户一致",
            },
            "status": {"type": "string", "enum": list(STATUSES)},
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 50,
                "default": 10,
            },
        },
        "additionalProperties": False,
    },
    handler=_ticket_query,
    timeout_ms=6000,
    tags=("ticket", "mcp"),
)
