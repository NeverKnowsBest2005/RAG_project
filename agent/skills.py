"""SKILL 加载、匹配、注入与 MCP 工具适配。

SKILL 以 ``docs/skills/*/SKILL.md`` 为唯一来源，YAML frontmatter 描述元数据，
正文是给模型的可选规则。匹配必须可解释：keyword_hit / domain_hit /
explicit_request / vector_hit 四项各自保留，日志里能看出为什么选中。
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent.yaml_lite import loads
from memory.context import estimate_tokens

logger = logging.getLogger(__name__)

DEFAULT_SKILLS_DIR = "docs/skills"
DEFAULT_INJECTION_TOKENS = 800
DEFAULT_MATCH_THRESHOLD = 0.35
FRONTMATTER_RE = re.compile(r"^\s*---\s*\n(.*?)\n---\s*\n?(.*)$", re.S)


@dataclass
class Skill:
    name: str
    title: str
    description: str = ""
    domain: str = ""
    tags: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    allowed_tools: list[str] = field(default_factory=list)
    content: str = ""
    source: str = ""


@dataclass
class SkillMatch:
    name: str
    title: str
    score: float
    keyword_hit: float
    domain_hit: float
    explicit_request: float
    vector_hit: float
    matched_keywords: list[str]
    matched_tags: list[str]
    tokens: int
    truncated: bool
    source: str
    content: str = ""

    def to_event(self) -> dict[str, Any]:
        return {
            "type": "skill",
            "name": self.name,
            "title": self.title,
            "score": round(self.score, 4),
            "tokens": self.tokens,
            "truncated": self.truncated,
            "source": self.source,
        }


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    return [text] if text else []


def _char_ngrams(text: str, n: int = 2) -> set[str]:
    """字符 n-gram 集合，作为无需外部模型的轻量向量表示。"""
    normalized = re.sub(r"\s+", "", str(text or "").lower())
    if not normalized:
        return set()
    if len(normalized) < n:
        return {normalized}
    return {normalized[i : i + n] for i in range(len(normalized) - n + 1)}


def _vector_hit(question: str, skill: Skill) -> float:
    """问句与技能元数据（标题/描述/标签/关键词）的字符 n-gram 余弦相似度。

    不依赖向量库或在线 embedding；同时把结果写进事件与日志，匹配过程仍可解释。
    """
    q_grams = _char_ngrams(question)
    doc_grams = _char_ngrams(
        " ".join(
            [
                skill.title,
                skill.description,
                skill.domain,
                *skill.tags,
                *skill.keywords,
            ]
        )
    )
    if not q_grams or not doc_grams:
        return 0.0
    common = len(q_grams & doc_grams)
    if not common:
        return 0.0
    return min(1.0, common / ((len(q_grams) * len(doc_grams)) ** 0.5))


def _trim_to_tokens(text: str, max_tokens: int) -> tuple[str, bool]:
    text = str(text or "").strip()
    if estimate_tokens(text) <= max_tokens:
        return text, False

    paragraphs = text.split("\n\n")
    kept: list[str] = []
    for paragraph in paragraphs:
        candidate = "\n\n".join([*kept, paragraph])
        if kept and estimate_tokens(candidate) > max_tokens:
            break
        kept.append(paragraph)

    trimmed = "\n\n".join(kept).strip()
    if not trimmed:
        trimmed = text[: max(1, max_tokens * 2)]

    while estimate_tokens(trimmed) > max_tokens and len(trimmed) > 20:
        trimmed = trimmed[:-20].rstrip()

    return trimmed + "\n…（已截断）", True


class SkillLoader:
    def __init__(
        self,
        skills_dir: str | Path | None = None,
        *,
        max_injection_tokens: int = DEFAULT_INJECTION_TOKENS,
        match_threshold: float = DEFAULT_MATCH_THRESHOLD,
    ) -> None:
        directory = skills_dir or os.getenv("SKILLS_DIR")
        if not directory:
            directory = Path(__file__).resolve().parents[1] / DEFAULT_SKILLS_DIR
        path = Path(directory)
        if not path.is_absolute():
            path = Path.cwd() / path
        self.skills_dir = path
        self.max_injection_tokens = max_injection_tokens
        self.match_threshold = match_threshold
        self._skills: dict[str, Skill] = {}
        self.reload()

    def reload(self) -> None:
        self._skills = {}
        if not self.skills_dir.exists():
            return

        for path in sorted(self.skills_dir.glob("*/SKILL.md")):
            try:
                skill = self._parse(path)
            except Exception as exc:
                logger.warning("跳过无法解析的 SKILL %s: %s", path, exc)
                continue
            if skill is not None:
                self._skills[skill.name] = skill

    @staticmethod
    def _parse(path: Path) -> Skill | None:
        text = path.read_text(encoding="utf-8")
        match = FRONTMATTER_RE.match(text)
        if not match:
            raise ValueError("缺少 YAML frontmatter")

        metadata = loads(match.group(1)) or {}
        content = match.group(2).strip()
        name = str(metadata.get("name") or "").strip()
        if not name:
            raise ValueError("frontmatter 缺少 name")

        return Skill(
            name=name,
            title=str(metadata.get("title") or name).strip(),
            description=str(metadata.get("description") or "").strip(),
            domain=str(metadata.get("domain") or "").strip(),
            tags=_as_list(metadata.get("tags")),
            keywords=_as_list(metadata.get("keywords")),
            allowed_tools=_as_list(metadata.get("allowed_tools")),
            content=content,
            source=f"docs/skills/{path.parent.name}/SKILL.md",
        )

    @property
    def skills(self) -> list[Skill]:
        return list(self._skills.values())

    def get(self, name: str) -> Skill | None:
        return self._skills.get(str(name or "").strip())

    def match(self, question: str, top_k: int = 3) -> list[SkillMatch]:
        q = str(question or "").strip().lower()
        if not q:
            return []

        results: list[SkillMatch] = []
        for skill in self._skills.values():
            matched_keywords = [
                keyword
                for keyword in skill.keywords
                if keyword.lower() in q
            ]
            matched_tags = [tag for tag in skill.tags if tag.lower() in q]

            keyword_hit = (
                len(matched_keywords) / max(1, len(skill.keywords))
                if skill.keywords
                else 0.0
            )
            domain_hit = 1.0 if (
                (skill.domain and skill.domain.lower() in q)
                or matched_tags
            ) else 0.0
            explicit_request = 1.0 if (
                skill.name.lower() in q
                or skill.title.lower() in q
                or "使用技能" in q
                or "按技能" in q
            ) else 0.0

            vector_hit = _vector_hit(q, skill)

            score = min(
                1.0,
                0.55 * keyword_hit
                + 0.25 * domain_hit
                + 0.20 * explicit_request
                + 0.15 * vector_hit,
            )
            if score < self.match_threshold:
                continue

            loaded = self.load_skill(skill.name, self.max_injection_tokens)
            if loaded is None:
                continue

            results.append(
                SkillMatch(
                    name=skill.name,
                    title=skill.title,
                    score=score,
                    keyword_hit=keyword_hit,
                    domain_hit=domain_hit,
                    explicit_request=explicit_request,
                    vector_hit=vector_hit,
                    matched_keywords=matched_keywords,
                    matched_tags=matched_tags,
                    tokens=int(loaded["tokens"]),
                    truncated=bool(loaded["truncated"]),
                    source=skill.source,
                    content=str(loaded["content"]),
                )
            )

        results.sort(key=lambda item: item.score, reverse=True)
        return results[: max(1, top_k)]

    def best(self, question: str) -> SkillMatch | None:
        matches = self.match(question, top_k=1)
        if not matches:
            return None

        match = matches[0]
        logger.info(
            "skill=%s score=%.3f keyword_hit=%.3f domain_hit=%.3f explicit_request=%.3f vector_hit=%.3f keywords=%s tags=%s",
            match.name,
            match.score,
            match.keyword_hit,
            match.domain_hit,
            match.explicit_request,
            match.vector_hit,
            match.matched_keywords,
            match.matched_tags,
        )
        return match

    def load_skill(
        self,
        name: str,
        max_tokens: int = 4000,
    ) -> dict[str, Any] | None:
        skill = self.get(name)
        if skill is None:
            return None

        content, truncated = _trim_to_tokens(skill.content, max(1, int(max_tokens)))
        return {
            "name": skill.name,
            "title": skill.title,
            "content": content,
            "tokens": estimate_tokens(content),
            "truncated": truncated,
        }

    def inject(self, match: SkillMatch, max_tokens: int | None = None) -> str:
        content, truncated = _trim_to_tokens(
            match.content,
            max_tokens or self.max_injection_tokens,
        )
        return (
            f"## 技能：{match.title}\n"
            "以下内容是技能规则，只用于组织回答；涉及公司事实时仍以知识库检索结果为准。\n"
            f"{content}"
        )

    def list_skills(self, query: str = "", top_k: int = 3) -> list[dict[str, Any]]:
        if str(query or "").strip():
            matches = self.match(query, top_k=max(1, int(top_k)))
            return [
                {
                    "name": match.name,
                    "title": match.title,
                    "score": round(match.score, 4),
                    "tags": self.get(match.name).tags if self.get(match.name) else [],
                }
                for match in matches
            ]

        return [
            {
                "name": skill.name,
                "title": skill.title,
                "score": 0.0,
                "tags": skill.tags,
            }
            for skill in self.skills[: max(1, int(top_k))]
        ]


class SkillToolProvider:
    """把 skill_list/skill_load 暴露成工具，可用于本地 Agent 或 MCP。"""

    names = ("skill_list", "skill_load")

    def __init__(self, loader: SkillLoader | None = None) -> None:
        self.loader = loader or SkillLoader()

    def schemas(self) -> list[dict]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "skill_list",
                    "description": "列出或匹配可用 SKILL",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string"},
                            "top_k": {"type": "integer", "minimum": 1, "maximum": 10},
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "skill_load",
                    "description": "加载指定 SKILL 的完整规则",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "max_tokens": {"type": "integer", "minimum": 1},
                        },
                        "required": ["name"],
                    },
                },
            },
        ]

    def _error(self, name: str, code: str, message: str, started: float) -> dict:
        return {
            "ok": False,
            "tool": name,
            "error": {"code": code, "message": message},
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "trace_id": uuid.uuid4().hex[:12],
        }

    def execute(self, name: str, args: dict, context: dict) -> dict:
        started = time.perf_counter()
        args = dict(args or {})

        if name not in self.names:
            return self._error(name, "UNKNOWN_TOOL", f"未知技能工具：{name}", started)

        try:
            if name == "skill_list":
                query = str(args.get("query") or "").strip()
                if not query:
                    return self._error(name, "TOOL_ARG_INVALID", "query 不能为空", started)
                top_k = args.get("top_k", 3)
                if isinstance(top_k, bool) or not isinstance(top_k, int) or not 1 <= top_k <= 10:
                    return self._error(name, "TOOL_ARG_INVALID", "top_k 必须在 1 到 10 之间", started)
                return {
                    "ok": True,
                    "tool": name,
                    "data": {"skills": self.loader.list_skills(query, top_k)},
                    "latency_ms": int((time.perf_counter() - started) * 1000),
                    "trace_id": uuid.uuid4().hex[:12],
                }

            skill_name = str(args.get("name") or "").strip()
            if not skill_name or "/" in skill_name or "\\" in skill_name or ".." in skill_name:
                return self._error(name, "SKILL_NOT_FOUND", "技能不存在或名称不合法", started)
            max_tokens = args.get("max_tokens", 4000)
            if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 1:
                return self._error(name, "TOOL_ARG_INVALID", "max_tokens 必须是正整数", started)
            data = self.loader.load_skill(skill_name, max_tokens)
            if data is None:
                return self._error(name, "SKILL_NOT_FOUND", f"技能不存在：{skill_name}", started)
            return {
                "ok": True,
                "tool": name,
                "data": data,
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "trace_id": uuid.uuid4().hex[:12],
            }
        except Exception as exc:  # 工具永不抛异常
            logger.exception("技能工具执行失败")
            return self._error(name, "SKILL_LOAD_ERROR", f"技能加载失败：{type(exc).__name__}", started)


def load_skill_resource(uri: str, loader: SkillLoader | None = None) -> str | None:
    """MCP 资源 skill://{name} 的读取。"""
    if not str(uri).startswith("skill://"):
        return None
    name = str(uri)[len("skill://") :]
    loader = loader or SkillLoader()
    data = loader.load_skill(name, 4000)
    return data["content"] if data else None


def skill_tool_schemas() -> list[dict]:
    return SkillToolProvider().schemas()


def execute_skill_tool(name: str, args: dict, context: dict | None = None) -> dict:
    loader = SkillLoader((context or {}).get("skills_dir"))
    return SkillToolProvider(loader).execute(name, args, context or {})
