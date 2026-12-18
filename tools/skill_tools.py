"""SKILL 工具：注册到 v2 工具表，Agent / MCP 共用。"""

from __future__ import annotations

from typing import Any

from agent.skills import SkillLoader
from tools.registry_v2 import ToolError, register_tool_v2

_LOADER = SkillLoader()


def _skill_list(args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query") or "").strip()
    top_k = int(args.get("top_k") or 3)
    return {"skills": _LOADER.list_skills(query, top_k)}


def _skill_load(args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    name = str(args.get("name") or "").strip()
    max_tokens = int(args.get("max_tokens") or 4000)
    data = _LOADER.load_skill(name, max_tokens)
    if data is None:
        raise ToolError("SKILL_NOT_FOUND", f"技能不存在：{name}")
    return data


register_tool_v2(
    "skill_list",
    namespace="skill",
    description="列出或匹配可用 SKILL，返回 name/title/score/tags。",
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "用户问题或技能关键词",
            },
            "top_k": {
                "type": "integer",
                "description": "返回数量，默认 3，范围 1-10",
                "minimum": 1,
                "maximum": 10,
                "default": 3,
            },
        },
        "required": ["query"],
    },
    handler=_skill_list,
    tags=("skill",),
)

register_tool_v2(
    "skill_load",
    namespace="skill",
    description="加载指定 SKILL 的规则正文；max_tokens 超限按段落截断。",
    parameters={
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "SKILL 名称，例如 annual-leave",
            },
            "max_tokens": {
                "type": "integer",
                "description": "最大 token，默认 4000",
                "minimum": 1,
                "default": 4000,
            },
        },
        "required": ["name"],
    },
    handler=_skill_load,
    tags=("skill",),
)
