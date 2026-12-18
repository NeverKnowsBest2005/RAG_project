"""NPC 人设提示词。人设只影响表达，不改变知识库事实。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class NpcPersona:
    id: str
    name: str
    role: str
    department: str
    description: str
    tone: str
    allowed_tools: list[str]
    skill_tags: list[str]
    escalation_threshold: float = 0.35
    fallback: str = ""
    dept_scope: list[str] = field(default_factory=list)
    greeting: str = ""
    system_prompt: str = ""


DEPT_KEYWORDS = {
    "hr": ("年假", "病假", "考勤", "入职", "离职", "社保", "公积金", "薪资", "请假"),
    "it": ("打印机", "网络", "账号", "密码", "权限", "电脑", "系统", "邮箱", "VPN"),
    "finance": ("报销", "发票", "差旅", "付款", "财务", "预算"),
    "admin": ("会议室", "门禁", "办公用品", "车辆", "行政", "工位"),
}


def is_out_of_scope(question: str, persona: NpcPersona) -> bool:
    """只做提示级越界判断，不直接拒答。"""
    if persona.id == "general" or persona.department == "general":
        return False
    q = str(question or "")
    own = DEPT_KEYWORDS.get(persona.department, ())
    if any(keyword in q for keyword in own):
        return False
    for department, keywords in DEPT_KEYWORDS.items():
        if department == persona.department:
            continue
        if any(keyword in q for keyword in keywords):
            return True
    return False


def scope_note(persona: NpcPersona, out_of_scope: bool) -> str:
    if not out_of_scope:
        return ""
    return (
        f"\n\n注意：用户的问题可能不属于{persona.department}领域。先说明你负责的是"
        f"{persona.role}，不要越权承诺；如果确实不属于你的范围，建议用户找对应 NPC 或转人工。"
    )


def build_npc_prompt(persona: NpcPersona) -> str:
    return (
        f"你现在扮演「{persona.name}」，岗位是{persona.role}，负责{persona.department}领域。\n"
        f"你的职责：{persona.description}\n"
        f"说话风格：{persona.tone}。\n"
        "注意：人设只影响语气和回答顺序，公司事实仍然只能来自知识库工具返回的资料；"
        "如果资料不足，就说明不足，不要编造，也不要冒充真人承诺处理结果。"
        f"必要时可以引导用户转人工，默认话术：{persona.fallback}"
        + (f"\n{persona.system_prompt}" if persona.system_prompt else "")
    )
