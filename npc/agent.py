"""NPC 问答包装：在普通 Agent 事件流上补 NPC 提示词、npc 事件和回写。"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from typing import Any

from agent.orchestrator_v2 import QaEvent, run_qa_v2
from npc.prompts_npc import scope_note
from npc.service import NpcService

logger = logging.getLogger(__name__)


def run_npc_qa(
    question: str,
    *,
    memory_context: dict | Any,
    npc_id: str | None = None,
    npc_service: NpcService | None = None,
    **kwargs: Any,
) -> Iterator[QaEvent]:
    """与 run_qa_v2 兼容，额外在 done 前发一个 npc 事件并回写。"""
    if os.getenv("NPC_ENABLED", "true").lower() in {"0", "false", "no", "off"}:
        yield from run_qa_v2(question, memory_context=memory_context, **kwargs)
        return

    # 契约 §7.5：只有显式指定 npc_id 才走 NPC 人设与回写；
    # 未指定时保持第二阶段旧行为，不默认落到 general。
    requested_npc_id = str(npc_id or "").strip()
    if not requested_npc_id:
        yield from run_qa_v2(question, memory_context=memory_context, **kwargs)
        return

    service = npc_service or NpcService.from_env()
    npc_id = requested_npc_id
    persona = service.require(npc_id)
    out_of_scope = service.is_out_of_scope(npc_id, question)

    kwargs = dict(kwargs)
    kwargs.pop("tool_allowlist", None)
    kwargs.pop("system_prompt_suffix", None)

    events = run_qa_v2(
        question,
        memory_context=memory_context,
        system_prompt_suffix=service.system_prompt(npc_id)
        + scope_note(persona, out_of_scope),
        tool_allowlist=tuple(persona.allowed_tools),
        **kwargs,
    )

    answer_parts: list[str] = []
    citations: list[dict[str, Any]] = []
    skill_used: str | None = None
    done: QaEvent | None = None
    ticket_ok = False
    kb_attempted = False
    hit_count = 0

    for event in events:
        if event.kind == "done":
            done = event
            break

        if event.kind == "token":
            answer_parts.append(str(event.data.get("delta", "")))
        elif event.kind == "citation":
            citations = list(event.data.get("refs", []) or [])
        elif event.kind == "skill":
            skill_used = str(event.data.get("name") or "") or None
        elif event.kind == "tool_result":
            if bool(event.data.get("ok")):
                if event.data.get("tool") == "kb_search":
                    kb_attempted = True
                hit_count = max(hit_count, int(event.data.get("hit_count", 0) or 0))
                if str(event.data.get("tool", "")).startswith("ticket_"):
                    ticket_ok = True

        yield event

    answer = "".join(answer_parts)
    resolved = bool(citations) or ticket_ok or not kb_attempted
    reason = "no_hit" if kb_attempted and hit_count == 0 else (
        "no_citation" if kb_attempted and not citations and not ticket_ok else "ok"
    )

    writeback = None
    if done is not None:
        context_dict = memory_context if isinstance(memory_context, dict) else {}
        session_id = context_dict.get("session_id") or getattr(
            memory_context, "session_id", ""
        )
        user_id = context_dict.get("user_id") or getattr(
            memory_context, "user_id", ""
        )
        try:
            writeback = service.record(
                npc_id=persona.id,
                session_id=str(session_id),
                user_id=str(user_id),
                question=question,
                answer=answer,
                citations=citations,
                resolved=resolved,
                skill_used=skill_used,
                reason=reason,
                hit_count=hit_count,
            )
        except Exception:
            logger.exception("writeback_error NPC 回写失败，不影响本轮回答")

        if writeback is not None:
            yield QaEvent("npc", writeback.to_event(persona))

        data = dict(done.data)
        data["npc_id"] = persona.id
        yield QaEvent("done", data)
