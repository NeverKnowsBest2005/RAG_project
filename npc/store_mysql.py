"""NPC 表的 MySQL 访问实现。

默认不启用；设置 ``NPC_STORE_BACKEND=mysql`` 后由 ``NpcService.from_env`` 使用。
DDL 见 ``npc/migrations/mysql_01_member4.sql``。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

from npc.store import NpcGap, NpcInteraction


def _to_db_timestamp(value: Any) -> Any:
    """把 NPC 的 ISO 时间串转换为 MySQL DATETIME 可接受的 UTC naive datetime。"""
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed
    return value


def _from_db_timestamp(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value.isoformat(timespec="seconds") + "+00:00"
    return value


class MySQLNpcStore:
    def __init__(
        self,
        *,
        host: str,
        port: int,
        user: str,
        password: str,
        database: str,
    ) -> None:
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.database = database

    @classmethod
    def from_env(cls) -> "MySQLNpcStore":
        return cls(
            host=os.getenv("NPC_MYSQL_HOST") or os.getenv("MYSQL_HOST") or "127.0.0.1",
            port=int(os.getenv("NPC_MYSQL_PORT") or os.getenv("MYSQL_PORT") or "3306"),
            user=os.getenv("NPC_MYSQL_USER") or os.getenv("MYSQL_USER") or "rag",
            password=os.getenv("NPC_MYSQL_PASSWORD") or os.getenv("MYSQL_PASSWORD") or "",
            database=os.getenv("NPC_MYSQL_DB") or os.getenv("MYSQL_DATABASE") or "rag",
        )

    def _connect(self):
        import pymysql

        return pymysql.connect(
            host=self.host,
            port=self.port,
            user=self.user,
            password=self.password,
            database=self.database,
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=False,
        )

    def record_interaction(self, interaction: NpcInteraction) -> int:
        conn = self._connect()
        try:
            with conn.cursor() as cursor:
                if interaction.id:
                    cursor.execute(
                        """INSERT INTO npc_interactions
                        (id, npc_id, session_id, user_id, question, answer, refs_json,
                         resolved, skill_used, ticket_no, satisfaction, created_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON DUPLICATE KEY UPDATE
                          npc_id=VALUES(npc_id), session_id=VALUES(session_id),
                          user_id=VALUES(user_id), question=VALUES(question),
                          answer=VALUES(answer), refs_json=VALUES(refs_json),
                          resolved=VALUES(resolved), skill_used=VALUES(skill_used),
                          ticket_no=VALUES(ticket_no), satisfaction=VALUES(satisfaction)""",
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
                            _to_db_timestamp(interaction.created_at),
                        ),
                    )
                    result_id = interaction.id
                else:
                    cursor.execute(
                        """INSERT INTO npc_interactions
                        (npc_id, session_id, user_id, question, answer, refs_json,
                         resolved, skill_used, ticket_no, satisfaction, created_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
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
                            _to_db_timestamp(interaction.created_at),
                        ),
                    )
                    result_id = int(cursor.lastrowid or 0)
            conn.commit()
            interaction.id = result_id
            return result_id
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def record_gap(self, gap: NpcGap) -> int:
        conn = self._connect()
        try:
            with conn.cursor() as cursor:
                if gap.id:
                    cursor.execute(
                        """INSERT INTO npc_gaps
                        (id, npc_id, session_id, question, reason, hit_count,
                         top_hits_json, created_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        ON DUPLICATE KEY UPDATE
                          npc_id=VALUES(npc_id), session_id=VALUES(session_id),
                          question=VALUES(question), reason=VALUES(reason),
                          hit_count=VALUES(hit_count), top_hits_json=VALUES(top_hits_json)""",
                        (
                            gap.id,
                            gap.npc_id,
                            gap.session_id,
                            gap.question,
                            gap.reason,
                            gap.hit_count,
                            json.dumps(gap.top_hits, ensure_ascii=False),
                            _to_db_timestamp(gap.created_at),
                        ),
                    )
                    result_id = gap.id
                else:
                    cursor.execute(
                        """INSERT INTO npc_gaps
                        (npc_id, session_id, question, reason, hit_count,
                         top_hits_json, created_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                        (
                            gap.npc_id,
                            gap.session_id,
                            gap.question,
                            gap.reason,
                            gap.hit_count,
                            json.dumps(gap.top_hits, ensure_ascii=False),
                            _to_db_timestamp(gap.created_at),
                        ),
                    )
                    result_id = int(cursor.lastrowid or 0)
            conn.commit()
            gap.id = result_id
            return result_id
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _rows(self, table: str, npc_id: str | None = None) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            with conn.cursor() as cursor:
                if npc_id is None:
                    cursor.execute(f"SELECT * FROM {table} ORDER BY id")
                else:
                    cursor.execute(
                        f"SELECT * FROM {table} WHERE npc_id = %s ORDER BY id",
                        (npc_id,),
                    )
                rows = cursor.fetchall()
        finally:
            conn.close()

        result = []
        for item in rows:
            item = dict(item)
            for source, target in (
                ("refs_json", "refs"),
                ("top_hits_json", "top_hits"),
            ):
                if source in item:
                    try:
                        item[target] = json.loads(item.pop(source) or "[]")
                    except (TypeError, json.JSONDecodeError):
                        item[target] = []
            if "resolved" in item:
                item["resolved"] = bool(item["resolved"])
            if "created_at" in item:
                item["created_at"] = _from_db_timestamp(item["created_at"])
            result.append(item)
        return result

    def list_interactions(self, npc_id: str | None = None) -> list[dict]:
        return self._rows("npc_interactions", npc_id)

    def list_gaps(self, npc_id: str | None = None) -> list[dict]:
        return self._rows("npc_gaps", npc_id)
