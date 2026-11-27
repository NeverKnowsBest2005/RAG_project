"""用户偏好记忆：白名单、显式偏好、低风险推断与注入。"""

from __future__ import annotations

import re
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Protocol


PREFERENCE_KEYS = frozenset(
    {
        "answer_style",
        "format",
        "language",
        "detail_level",
        "department",
    }
)

ALLOWED_VALUES: dict[str, set[str]] = {
    "answer_style": {"formal", "conversational", "concise"},
    "format": {"table", "bullet", "paragraph", "markdown"},
    "language": {"zh", "en", "zh-en"},
    "detail_level": {"brief", "normal", "detailed"},
}

VALUE_ALIASES: dict[str, dict[str, str]] = {
    "format": {
        "表格": "table",
        "列表": "bullet",
        "要点": "bullet",
        "段落": "paragraph",
    },
    "language": {
        "中文": "zh",
        "英文": "en",
        "中英": "zh-en",
    },
    "detail_level": {
        "简洁": "brief",
        "简短": "brief",
        "精简": "brief",
        "正常": "normal",
        "详细": "detailed",
        "展开": "detailed",
    },
    "answer_style": {
        "正式": "formal",
        "口语": "conversational",
        "轻松": "conversational",
        "简洁": "concise",
    },
}

MAX_VALUE_LEN = 200
MAX_PREFERENCES = 20
MAX_INJECTED = 5
MIN_INFERRED_CONFIDENCE = 0.8

SENSITIVE_TERMS = (
    "健康",
    "疾病",
    "民族",
    "宗教",
    "政治",
    "性取向",
    "工会",
    "身份证",
    "银行卡",
)


class PreferenceError(ValueError):
    code = "PREFERENCE_INVALID"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Preference:
    key: str
    value: str
    source: str = "explicit"
    confidence: float = 1.0
    updated_at: str = field(default_factory=_now)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict) -> "Preference":
        return cls(
            key=str(payload.get("key", "")),
            value=str(payload.get("value", "")),
            source=str(payload.get("source", "explicit")),
            confidence=float(payload.get("confidence", 1.0)),
            updated_at=str(payload.get("updated_at") or _now()),
        )


def normalize_preference(key: str, value: str) -> Preference:
    key = str(key or "").strip()
    value = str(value or "").strip()

    if key not in PREFERENCE_KEYS:
        raise PreferenceError(f"不支持的偏好项：{key}")
    if not value:
        raise PreferenceError("偏好值不能为空")
    if len(value) > MAX_VALUE_LEN:
        raise PreferenceError(
            f"偏好值长度不能超过 {MAX_VALUE_LEN} 字符"
        )
    if any(term in value for term in SENSITIVE_TERMS):
        raise PreferenceError("偏好值包含不允许推断的敏感信息")

    aliases = VALUE_ALIASES.get(key, {})
    value = aliases.get(value, value)

    allowed = ALLOWED_VALUES.get(key)
    if allowed is not None and value not in allowed:
        raise PreferenceError(
            f"{key} 的取值必须是 {sorted(allowed)} 之一"
        )

    return Preference(key=key, value=value)


class PreferenceStore(Protocol):
    def list(self, user_id: str) -> list[Preference]: ...
    def upsert(self, user_id: str, pref: Preference) -> Preference: ...
    def delete(self, user_id: str, key: str) -> bool: ...
    def clear(self, user_id: str) -> None: ...
    def set_inference_enabled(self, user_id: str, enabled: bool) -> None: ...
    def inference_enabled(self, user_id: str) -> bool: ...


class InMemoryPreferenceStore:
    """测试与本地演示用的内存实现；生产由 backend 提供 SQLite 实现。"""

    def __init__(self) -> None:
        self._data: dict[str, dict[str, Preference]] = {}
        self._inference: dict[str, bool] = {}
        self._lock = threading.Lock()

    def list(self, user_id: str) -> list[Preference]:
        with self._lock:
            return list(self._data.get(user_id, {}).values())

    def upsert(self, user_id: str, pref: Preference) -> Preference:
        with self._lock:
            bucket = self._data.setdefault(user_id, {})
            existing = bucket.get(pref.key)

            if existing and existing.source == "explicit" and pref.source != "explicit":
                return existing

            if not existing and len(bucket) >= MAX_PREFERENCES:
                raise PreferenceError(
                    f"偏好数量不能超过 {MAX_PREFERENCES} 条"
                )

            bucket[pref.key] = pref
            return pref

    def delete(self, user_id: str, key: str) -> bool:
        with self._lock:
            bucket = self._data.get(user_id, {})
            return bucket.pop(key, None) is not None

    def clear(self, user_id: str) -> None:
        with self._lock:
            self._data[user_id] = {}

    def set_inference_enabled(self, user_id: str, enabled: bool) -> None:
        with self._lock:
            self._inference[user_id] = bool(enabled)

    def inference_enabled(self, user_id: str) -> bool:
        with self._lock:
            return self._inference.get(user_id, True)


class PreferenceService:
    """偏好的增删查、推断与提示词注入。"""

    def __init__(self, store: PreferenceStore | None = None) -> None:
        self.store = store or InMemoryPreferenceStore()

    # ---------- 显式 CRUD ----------

    def set_explicit(self, user_id: str, key: str, value: str) -> Preference:
        pref = normalize_preference(key, value)
        pref.source = "explicit"
        pref.confidence = 1.0
        pref.updated_at = _now()
        return self.store.upsert(user_id, pref)

    def delete(self, user_id: str, key: str) -> bool:
        return self.store.delete(user_id, key)

    def clear(self, user_id: str) -> None:
        self.store.clear(user_id)

    def list(self, user_id: str) -> list[Preference]:
        return self.store.list(user_id)

    def set_inference_enabled(self, user_id: str, enabled: bool) -> None:
        self.store.set_inference_enabled(user_id, enabled)

    # ---------- 低风险推断 ----------

    def infer_from_text(self, user_id: str, text: str) -> list[Preference]:
        """只从明确的偏好表达中推断，敏感属性一律不入库。"""
        if not self.store.inference_enabled(user_id):
            return []

        text = str(text or "")
        found: list[Preference] = []

        rules: list[tuple[str, str, str, float]] = [
            (
                "format",
                "table",
                r"(以后|始终|请始终|我习惯|回答时|回答请|尽量|希望|回答|输出).{0,8}(用|使用)?表格",
                0.95,
            ),
            (
                "format",
                "table",
                r"(用|使用)表格(回答|输出)",
                0.9,
            ),
            (
                "format",
                "bullet",
                r"(以后|始终|请始终|我习惯|回答时|回答请|尽量|希望|回答|输出).{0,8}(用|使用)?(列表|要点)",
                0.9,
            ),
            (
                "detail_level",
                "brief",
                r"(以后|始终|请始终|我习惯|回答时|回答请|尽量|回答|输出).{0,8}(简洁|简短|精简)",
                0.9,
            ),
            (
                "detail_level",
                "detailed",
                r"(以后|始终|请始终|我习惯|回答时|回答请|尽量|回答|输出).{0,8}(详细|展开)",
                0.85,
            ),
            (
                "language",
                "en",
                r"(以后|始终|请始终|我习惯|回答时|回答请|尽量|回答|输出).{0,8}(用|使用)?英文",
                0.95,
            ),
            (
                "language",
                "en",
                r"(用|使用)英文(回答|输出)",
                0.9,
            ),
            (
                "language",
                "zh",
                r"(以后|始终|请始终|我习惯|回答时|回答请|尽量|回答|输出).{0,8}(用|使用)?中文",
                0.9,
            ),
            (
                "answer_style",
                "formal",
                r"(以后|始终|请始终|我习惯|回答时|回答请|尽量).{0,8}(正式|严肃)",
                0.85,
            ),
            (
                "answer_style",
                "conversational",
                r"(以后|始终|请始终|我习惯|回答时|回答请|尽量).{0,8}(口语|轻松)",
                0.8,
            ),
        ]

        for key, value, pattern, confidence in rules:
            if confidence < MIN_INFERRED_CONFIDENCE:
                continue
            if not re.search(pattern, text):
                continue

            try:
                pref = normalize_preference(key, value)
            except PreferenceError:
                continue

            pref.source = "inferred"
            pref.confidence = confidence
            pref.updated_at = _now()

            try:
                saved = self.store.upsert(user_id, pref)
            except PreferenceError:
                break

            if saved.source == "inferred":
                found.append(saved)

        return found

    # ---------- 注入 ----------

    def applied(self, user_id: str) -> list[Preference]:
        prefs = self.store.list(user_id)
        prefs.sort(
            key=lambda p: (
                0 if p.source == "explicit" else 1,
                -p.confidence,
                p.key,
            )
        )
        return prefs[:MAX_INJECTED]

    def prompt_block(self, user_id: str) -> tuple[str, list[str]]:
        return build_preference_block(self.applied(user_id))


def build_preference_block(
    preferences: Iterable[Preference | dict],
) -> tuple[str, list[str]]:
    """把最多 5 条偏好转成 system prompt 片段，返回 (block, keys)。"""
    items: list[Preference] = []
    seen: set[str] = set()

    for item in preferences or []:
        try:
            pref = item if isinstance(item, Preference) else Preference.from_dict(item)
            validate = normalize_preference(pref.key, pref.value)
        except (PreferenceError, TypeError, ValueError):
            continue

        if validate.key in seen:
            continue
        seen.add(validate.key)
        pref.value = validate.value
        items.append(pref)

    items.sort(
        key=lambda p: (
            0 if p.source == "explicit" else 1,
            -p.confidence,
            p.key,
        )
    )
    items = items[:MAX_INJECTED]

    if not items:
        return "", []

    lines = [
        "用户偏好（仅在不与当前问题、事实和安全规则冲突时遵守）："
    ]
    for pref in items:
        lines.append(f"- {pref.key}: {pref.value}")

    return "\n".join(lines), [pref.key for pref in items]
