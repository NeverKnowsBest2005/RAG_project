"""NPC 人设、答疑回写与未解决缺口。"""

from __future__ import annotations

import logging
import os
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from agent.yaml_lite import load_file
from npc.prompts_npc import NpcPersona, build_npc_prompt, is_out_of_scope
from npc.store import (
    InMemoryNpcStore,
    LocalGapStore,
    NpcGap,
    NpcInteraction,
    NpcStore,
)
from npc.tickets import create_npc_ticket

logger = logging.getLogger(__name__)

DEFAULT_PERSONA_PATH = Path(__file__).resolve().parent / "personas.yaml"


class NpcError(RuntimeError):
    def __init__(self, code: str, message: str, *, http_status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


@dataclass
class NpcWriteback:
    writeback_id: int
    resolved: bool
    ticket_no: str | None = None
    gap_path: str | None = None
    latency_ms: int = 0

    def to_event(self, persona: NpcPersona) -> dict[str, Any]:
        return {
            "type": "npc",
            "npc_id": persona.id,
            "npc_name": persona.name,
            "writeback_id": self.writeback_id,
            "resolved": self.resolved,
            "ticket_no": self.ticket_no,
            "latency_ms": self.latency_ms,
        }


def _list_value(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()] if str(value).strip() else []


class NpcService:
    def __init__(
        self,
        *,
        personas_path: str | Path = DEFAULT_PERSONA_PATH,
        store: NpcStore | None = None,
        gap_store: Any | None = None,
        ticket_creator: Callable[..., Any] | None = None,
    ) -> None:
        self.personas_path = Path(personas_path)
        self.store = store or InMemoryNpcStore()
        self.gap_store = gap_store or LocalGapStore()
        self.ticket_creator = ticket_creator or create_npc_ticket
        self._personas = self._load_personas()

    @classmethod
    def from_env(cls) -> "NpcService":
        requested_store = (os.getenv("NPC_STORE_BACKEND") or "").strip().lower()
        requested_gap = (os.getenv("GAP_STORE_BACKEND") or "").strip().lower()

        platform_db = "sqlite"
        platform_storage = "local"
        try:
            from backend.app.config import get_platform_settings

            platform = get_platform_settings()
            platform_db = platform.db_backend
            platform_storage = platform.storage_backend
        except Exception:
            pass

        # 未显式指定时跟随平台配置：MySQL 后端就用 MySQL，S3 后端缺口 JSON 就进 MinIO。
        store_backend = requested_store or (
            "mysql" if platform_db == "mysql" else "sqlite"
        )
        if store_backend == "mysql":
            from npc.store_mysql import MySQLNpcStore

            store: NpcStore = MySQLNpcStore.from_env()
        elif store_backend == "memory":
            store = InMemoryNpcStore()
        else:
            db_path = os.getenv("NPC_DB_PATH")
            if not db_path:
                try:
                    from backend.app.config import get_upload_settings

                    db_path = str(get_upload_settings().data_dir / "app.db")
                except Exception:
                    db_path = "data/app.db"
            from npc.store import SQLiteNpcStore

            store = SQLiteNpcStore(db_path)

        gap_backend = requested_gap or platform_storage
        if gap_backend == "s3":
            from npc.gap_store_s3 import MinIOGapStore

            gap_store = MinIOGapStore.from_env()
        else:
            gap_store = LocalGapStore(
                os.getenv("NPC_GAP_DIR") or "data/exports/npc-gaps"
            )

        return cls(
            personas_path=os.getenv("NPC_PERSONA_PATH") or DEFAULT_PERSONA_PATH,
            store=store,
            gap_store=gap_store,
        )

    def _load_personas(self) -> dict[str, NpcPersona]:
        data = load_file(self.personas_path) or []
        if isinstance(data, dict):
            data = [data]

        personas: dict[str, NpcPersona] = {}
        for item in data:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            persona = NpcPersona(
                id=str(item["id"]),
                name=str(item.get("name") or item["id"]),
                role=str(item.get("role") or ""),
                department=str(item.get("department") or ""),
                description=str(item.get("description") or ""),
                tone=str(item.get("tone") or "自然、清楚"),
                allowed_tools=_list_value(item.get("allowed_tools")),
                skill_tags=_list_value(item.get("skill_tags")),
                escalation_threshold=float(item.get("escalation_threshold", 0.35)),
                fallback=str(item.get("fallback") or ""),
                dept_scope=_list_value(item.get("dept_scope"))
                or ([str(item.get("department"))] if item.get("department") else []),
                greeting=str(item.get("greeting") or ""),
                system_prompt=str(item.get("system_prompt") or ""),
            )
            personas[persona.id] = persona
        return personas

    def list_personas(self) -> list[NpcPersona]:
        return list(self._personas.values())

    def get(self, npc_id: str) -> NpcPersona | None:
        return self._personas.get(str(npc_id or "").strip())

    def require(self, npc_id: str) -> NpcPersona:
        persona = self.get(npc_id)
        if persona is None:
            raise NpcError("NPC_NOT_FOUND", f"NPC 不存在：{npc_id}")
        return persona

    def system_prompt(self, npc_id: str) -> str:
        return "\n\n" + build_npc_prompt(self.require(npc_id))

    def is_out_of_scope(self, npc_id: str, question: str) -> bool:
        return is_out_of_scope(question, self.require(npc_id))

    def record(
        self,
        *,
        npc_id: str,
        session_id: str,
        user_id: str,
        question: str,
        answer: str,
        citations: list[dict[str, Any]] | None = None,
        resolved: bool,
        skill_used: str | None = None,
        reason: str = "ok",
        hit_count: int = 0,
        satisfaction: int | None = None,
    ) -> NpcWriteback:
        started = time.perf_counter()
        persona = self.require(npc_id)
        citations = list(citations or [])

        interaction = NpcInteraction(
            npc_id=persona.id,
            session_id=session_id,
            user_id=user_id,
            question=question,
            answer=answer,
            citations=citations,
            resolved=resolved,
            skill_used=skill_used,
            satisfaction=satisfaction,
        )

        ticket_no: str | None = None
        gap_path: str | None = None

        if not resolved:
            try:
                ticket = self.ticket_creator(question, user_id, persona.id)
            except TypeError:
                ticket = self.ticket_creator(question)
            except Exception:
                logger.exception("NPC 未解决时创建工单失败")
                ticket = None
            if isinstance(ticket, dict):
                ticket_no = str(
                    ticket.get("ticket_no")
                    or ticket.get("ticket_id")
                    or ""
                ) or None
            elif isinstance(ticket, str):
                ticket_no = ticket or None

            gap = NpcGap(
                npc_id=persona.id,
                session_id=session_id,
                question=question,
                reason=reason,
                hit_count=hit_count,
                top_hits=citations,
            )
            try:
                self.store.record_gap(gap)
                gap_path = self.gap_store.put(gap)
            except Exception:
                logger.exception("writeback_error npc gap write failed")

        interaction.ticket_no = ticket_no
        try:
            writeback_id = self.store.record_interaction(interaction)
        except Exception:
            logger.exception("writeback_error npc interaction write failed")
            raise

        return NpcWriteback(
            writeback_id=writeback_id,
            resolved=resolved,
            ticket_no=ticket_no,
            gap_path=gap_path,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
