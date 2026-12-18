"""NPC 交互、缺口与本地导出存储。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class NpcInteraction:
    id: int = 0
    npc_id: str = ""
    session_id: str = ""
    user_id: str = ""
    question: str = ""
    answer: str = ""
    citations: list[dict[str, Any]] = field(default_factory=list)
    resolved: bool = False
    skill_used: str | None = None
    ticket_no: str | None = None
    satisfaction: int | None = None
    created_at: str = field(default_factory=_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "npc_id": self.npc_id,
            "session_id": self.session_id,
            "user_id": self.user_id,
            "question": self.question,
            "answer": self.answer,
            "refs": self.citations,
            "resolved": self.resolved,
            "skill_used": self.skill_used,
            "ticket_no": self.ticket_no,
            "satisfaction": self.satisfaction,
            "created_at": self.created_at,
        }


@dataclass
class NpcGap:
    id: int = 0
    npc_id: str = ""
    session_id: str = ""
    question: str = ""
    reason: str = ""
    hit_count: int = 0
    top_hits: list[dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "npc_id": self.npc_id,
            "session_id": self.session_id,
            "question": self.question,
            "reason": self.reason,
            "hit_count": self.hit_count,
            "top_hits": self.top_hits,
            "citations": self.top_hits,
            "created_at": self.created_at,
        }


class NpcStore(Protocol):
    def record_interaction(self, interaction: NpcInteraction) -> int: ...
    def record_gap(self, gap: NpcGap) -> int: ...
    def list_interactions(self, npc_id: str | None = None) -> list[dict]: ...
    def list_gaps(self, npc_id: str | None = None) -> list[dict]: ...


class InMemoryNpcStore:
    def __init__(self) -> None:
        self.interactions: list[dict[str, Any]] = []
        self.gaps: list[dict[str, Any]] = []
        self._next_interaction_id = 0
        self._next_gap_id = 0

    def record_interaction(self, interaction: NpcInteraction) -> int:
        if not interaction.id:
            self._next_interaction_id += 1
            interaction.id = self._next_interaction_id
        else:
            self._next_interaction_id = max(self._next_interaction_id, interaction.id)
        self.interactions.append(interaction.to_dict())
        return interaction.id

    def record_gap(self, gap: NpcGap) -> int:
        if not gap.id:
            self._next_gap_id += 1
            gap.id = self._next_gap_id
        else:
            self._next_gap_id = max(self._next_gap_id, gap.id)
        self.gaps.append(gap.to_dict())
        return gap.id

    def list_interactions(self, npc_id: str | None = None) -> list[dict]:
        if npc_id is None:
            return list(self.interactions)
        return [item for item in self.interactions if item["npc_id"] == npc_id]

    def list_gaps(self, npc_id: str | None = None) -> list[dict]:
        if npc_id is None:
            return list(self.gaps)
        return [item for item in self.gaps if item["npc_id"] == npc_id]


class SQLiteNpcStore:
    """SQLite 实现；MySQL 实现可按 NpcStore 接口替换。"""

    def __init__(self, path: str | Path = "data/app.db") -> None:
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS npc_interactions (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    npc_id       TEXT NOT NULL,
                    session_id   TEXT NOT NULL DEFAULT '',
                    user_id      TEXT NOT NULL DEFAULT '',
                    question     TEXT NOT NULL,
                    answer       TEXT,
                    refs_json    TEXT,
                    resolved     INTEGER NOT NULL DEFAULT 0,
                    skill_used   TEXT,
                    ticket_no    TEXT,
                    satisfaction INTEGER,
                    created_at   TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS npc_gaps (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    npc_id        TEXT NOT NULL,
                    session_id    TEXT NOT NULL DEFAULT '',
                    question      TEXT NOT NULL,
                    reason        TEXT,
                    hit_count     INTEGER NOT NULL DEFAULT 0,
                    top_hits_json TEXT,
                    created_at    TEXT NOT NULL
                );
                """
            )

    def record_interaction(self, interaction: NpcInteraction) -> int:
        with closing(self._connect()) as conn, conn:
            if interaction.id:
                conn.execute(
                    """INSERT OR REPLACE INTO npc_interactions
                    (id, npc_id, session_id, user_id, question, answer, refs_json,
                     resolved, skill_used, ticket_no, satisfaction, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        interaction.id,
                        interaction.npc_id,
                        interaction.session_id,
                        interaction.user_id,
                        interaction.question,
                        interaction.answer,
                        json.dumps(interaction.citations, ensure_ascii=False),
                        1 if interaction.resolved else 0,
                        interaction.skill_used,
                        interaction.ticket_no,
                        interaction.satisfaction,
                        interaction.created_at,
                    ),
                )
                return interaction.id

            cur = conn.execute(
                """INSERT INTO npc_interactions
                (npc_id, session_id, user_id, question, answer, refs_json,
                 resolved, skill_used, ticket_no, satisfaction, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    interaction.npc_id,
                    interaction.session_id,
                    interaction.user_id,
                    interaction.question,
                    interaction.answer,
                    json.dumps(interaction.citations, ensure_ascii=False),
                    1 if interaction.resolved else 0,
                    interaction.skill_used,
                    interaction.ticket_no,
                    interaction.satisfaction,
                    interaction.created_at,
                ),
            )
            interaction.id = int(cur.lastrowid or 0)
            return interaction.id

    def record_gap(self, gap: NpcGap) -> int:
        with closing(self._connect()) as conn, conn:
            if gap.id:
                conn.execute(
                    """INSERT OR REPLACE INTO npc_gaps
                    (id, npc_id, session_id, question, reason, hit_count,
                     top_hits_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        gap.id,
                        gap.npc_id,
                        gap.session_id,
                        gap.question,
                        gap.reason,
                        gap.hit_count,
                        json.dumps(gap.top_hits, ensure_ascii=False),
                        gap.created_at,
                    ),
                )
                return gap.id

            cur = conn.execute(
                """INSERT INTO npc_gaps
                (npc_id, session_id, question, reason, hit_count, top_hits_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    gap.npc_id,
                    gap.session_id,
                    gap.question,
                    gap.reason,
                    gap.hit_count,
                    json.dumps(gap.top_hits, ensure_ascii=False),
                    gap.created_at,
                ),
            )
            gap.id = int(cur.lastrowid or 0)
            return gap.id

    def _rows(self, table: str, npc_id: str | None = None) -> list[dict]:
        with closing(self._connect()) as conn:
            if npc_id is None:
                rows = conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
            else:
                rows = conn.execute(
                    f"SELECT * FROM {table} WHERE npc_id = ? ORDER BY id",
                    (npc_id,),
                ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            for source, target in (
                ("refs_json", "refs"),
                ("top_hits_json", "top_hits"),
            ):
                if source in item:
                    try:
                        item[target] = json.loads(item.pop(source) or "[]")
                    except json.JSONDecodeError:
                        item[target] = []
            if "resolved" in item:
                item["resolved"] = bool(item["resolved"])
            result.append(item)
        return result

    def list_interactions(self, npc_id: str | None = None) -> list[dict]:
        return self._rows("npc_interactions", npc_id)

    def list_gaps(self, npc_id: str | None = None) -> list[dict]:
        return self._rows("npc_gaps", npc_id)


class LocalGapStore:
    """本地 JSON 缺口导出；生产环境可替换为 MinIO 实现。"""

    def __init__(self, root: str | Path = "data/exports/npc-gaps") -> None:
        self.root = Path(root)

    def put(self, gap: NpcGap) -> str:
        day = gap.created_at[:10].replace("-", "")
        stamp = gap.created_at[11:19].replace(":", "")
        directory = self.root / day
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"gap_{stamp}_{gap.id or uuid.uuid4().hex[:8]}.json"
        path.write_text(
            json.dumps(gap.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return str(path).replace("\\", "/")
