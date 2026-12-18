"""把成员五的偏好存储接口落到 backend 数据层。

`memory.preferences.PreferenceService` 只依赖一个 `PreferenceStore` 协议；
这里通过 `db_factory` 门面落到当前后端（sqlite / mysql），避免生产环境
继续使用进程内字典。历史类名 `SqlitePreferenceStore` 保留，避免破坏引用。
"""

from __future__ import annotations

import threading
from typing import Any

from memory.preferences import (
    MAX_PREFERENCES,
    Preference,
    PreferenceError,
    PreferenceService,
    PreferenceStore,
)

from . import db_factory as db


class SqlitePreferenceStore(PreferenceStore):
    def __init__(self) -> None:
        self._lock = threading.Lock()

    def list(self, user_id: str) -> list[Preference]:
        return [
            Preference(
                key=str(item["key"]),
                value=str(item["value"]),
                source=str(item.get("source") or "explicit"),
                confidence=float(item.get("confidence", 1.0)),
                updated_at=str(item.get("updated_at") or ""),
            )
            for item in db.list_preferences(user_id)
        ]

    def upsert(self, user_id: str, pref: Preference) -> Preference:
        with self._lock:
            current = db.get_preference(user_id, pref.key)
            if current is not None:
                if (
                    str(current.get("source") or "explicit") == "explicit"
                    and pref.source != "explicit"
                ):
                    return Preference.from_dict(current)
            else:
                existing = db.list_preferences(user_id)
                if len(existing) >= MAX_PREFERENCES:
                    raise PreferenceError(
                        f"偏好数量不能超过 {MAX_PREFERENCES} 条"
                    )

            saved = db.upsert_preference(
                user_id,
                pref.key,
                pref.value,
                source=pref.source,
                confidence=pref.confidence,
            )
            return Preference.from_dict(saved)

    def delete(self, user_id: str, key: str) -> bool:
        return db.delete_preference(user_id, key)

    def clear(self, user_id: str) -> None:
        # 后端当前没有“清空全部”接口；保留协议方法，逐项删除。
        for item in db.list_preferences(user_id):
            db.delete_preference(user_id, str(item["key"]))

    def set_inference_enabled(self, user_id: str, enabled: bool) -> None:
        db.set_memory_settings(user_id, inference_enabled=bool(enabled))

    def inference_enabled(self, user_id: str) -> bool:
        return bool(db.get_memory_settings(user_id)["inference_enabled"])


def build_preference_service() -> PreferenceService:
    return PreferenceService(store=SqlitePreferenceStore())


def preference_payload(items: list[Preference]) -> list[dict[str, Any]]:
    return [item.to_dict() for item in items]


__all__ = [
    "SqlitePreferenceStore",
    "build_preference_service",
    "preference_payload",
]
