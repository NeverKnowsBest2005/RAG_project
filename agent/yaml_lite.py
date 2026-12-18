"""最小 YAML 读取：优先用 PyYAML，没有时用只支持本项目的简化解析。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

try:  # PyYAML 可选，项目主依赖不强制
    import yaml as _yaml
except Exception:  # pragma: no cover - 环境有 PyYAML 时不会走这里
    _yaml = None


def _scalar(text: str) -> Any:
    text = text.strip()
    if not text:
        return ""
    if text.lower() in {"true", "false"}:
        return text.lower() == "true"
    if text.lower() in {"null", "none", "~"}:
        return None
    if (text.startswith('"') and text.endswith('"')) or (
        text.startswith("'") and text.endswith("'")
    ):
        return text[1:-1]
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_scalar(part) for part in inner.split(",")]
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        pass
    return text


def _fallback_load(text: str) -> Any:
    lines = [
        line.rstrip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not lines:
        return {}

    if lines[0].lstrip().startswith("- "):
        items: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("- "):
                if current is not None:
                    items.append(current)
                current = {}
                stripped = stripped[2:].strip()
            if current is None:
                current = {}
            if ":" in stripped:
                key, value = stripped.split(":", 1)
                current[key.strip()] = _scalar(value)
        if current is not None:
            items.append(current)
        return items

    result: dict[str, Any] = {}
    for line in lines:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        result[key.strip()] = _scalar(value)
    return result


def loads(text: str) -> Any:
    if _yaml is not None:
        try:
            return _yaml.safe_load(text)
        except Exception:
            return _fallback_load(text)
    return _fallback_load(text)


def load_file(path: str | Path) -> Any:
    return loads(Path(path).read_text(encoding="utf-8"))
