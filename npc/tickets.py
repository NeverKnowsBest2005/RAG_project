"""NPC 未解决时的工单创建适配。"""

from __future__ import annotations

from typing import Any


def create_npc_ticket(question: str, user_id: str, npc_id: str = "") -> dict[str, Any]:
    from services.ticket_service import create_ticket

    title = f"NPC 未解决问题（{npc_id or 'general'}）"[:120]
    ticket, deduped = create_ticket(
        user_id=user_id or "demo-user",
        title=title,
        description=question[:4000],
        category="npc_gap",
        priority="normal",
        request_id=None,
    )
    return {
        "ticket_no": ticket.get("ticket_id") or ticket.get("ticket_no"),
        "status": ticket.get("status"),
        "deduped": bool(deduped),
    }
