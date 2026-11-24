"""知识库入库层配置（v2 · 成员二）。

设计原则与 `backend/app/config.py` 保持一致：
- 全项目只有这一处读取 KB_* 环境变量；
- 相对路径一律按**仓库根目录**解析，不依赖进程 cwd
  （v1 踩过 cwd=backend 导致 knowledge_base/sample 找不到的坑）；
- 非法值给警告并回落到安全默认值，不让服务因为一个环境变量起不来。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

#: backend/app/kb/config.py → 仓库根目录
REPO_ROOT = Path(__file__).resolve().parents[3]

#: 默认数据目录（仓库相对），已被 .gitignore 忽略
DEFAULT_DATA_DIR = "data/kb"

#: 支持的后缀：md/txt 必做；pdf/docx 依赖可选库，缺库时按「不支持」处理
CORE_SUFFIXES = (".md", ".txt")
OPTIONAL_SUFFIXES = (".pdf", ".docx")
ALL_SUFFIXES = CORE_SUFFIXES + OPTIONAL_SUFFIXES

DEFAULT_COLLECTION = "kb_chunks"


def _warn(message: str) -> None:
    print(f"[知识库配置警告] {message}")


def _raw(name: str) -> str | None:
    value = os.getenv(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _raw_int(name: str, default: int, *, minimum: int | None = None) -> int:
    raw = _raw(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        _warn(f"{name}={raw!r} 不是合法整数，已使用默认值 {default}")
        return default
    if minimum is not None and value < minimum:
        _warn(f"{name}={value} 小于下限 {minimum}，已使用默认值 {default}")
        return default
    return value


def _raw_float(name: str, default: float, *, positive: bool = True) -> float:
    raw = _raw(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        _warn(f"{name}={raw!r} 不是合法数字，已使用默认值 {default}")
        return default
    if positive and value <= 0:
        _warn(f"{name}={value} 必须大于 0，已使用默认值 {default}")
        return default
    return value


def _resolve_dir(raw: str) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = REPO_ROOT / path
    return path.resolve()


def _parse_exts(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ALL_SUFFIXES
    items = [item.strip().lower() for item in raw.replace(";", ",").split(",") if item.strip()]
    normalized: list[str] = []
    for item in items:
        suffix = item if item.startswith(".") else f".{item}"
        if suffix not in ALL_SUFFIXES:
            _warn(f"KB_ALLOWED_EXT 里的 {suffix!r} 不在支持范围 {ALL_SUFFIXES}，已忽略")
            continue
        if suffix not in normalized:
            normalized.append(suffix)
    if not normalized:
        _warn("KB_ALLOWED_EXT 全部无效，已回落到 .md/.txt")
        return CORE_SUFFIXES
    return tuple(normalized)


@dataclass(frozen=True)
class KBConfig:
    """入库模块的一次性配置。"""

    data_dir: Path
    upload_dir: Path
    chroma_dir: Path
    manifest_path: Path
    collection: str
    max_file_mb: int
    chunk_size: int
    chunk_overlap: int
    allowed_ext: tuple[str, ...]
    embedding_provider: str
    embedding_base_url: str
    embedding_model: str
    embedding_api_key: str
    embedding_batch: int
    embedding_timeout: float
    hash_dim: int
    keep_versions: int = 1
    extra_warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def max_file_bytes(self) -> int:
        return self.max_file_mb * 1024 * 1024

    @property
    def uploads_rel(self) -> str:
        """上传目录的仓库相对路径（正斜杠），用于 source_path 前缀。"""
        try:
            return self.upload_dir.relative_to(REPO_ROOT).as_posix()
        except ValueError:
            return self.upload_dir.as_posix()


def build_config() -> KBConfig:
    warnings: list[str] = []

    data_dir = _resolve_dir(_raw("KB_DATA_DIR") or DEFAULT_DATA_DIR)
    upload_dir = data_dir / "uploads"
    chroma_dir = data_dir / "chroma"
    manifest_path = data_dir / "manifest.json"

    collection = _raw("KB_COLLECTION") or DEFAULT_COLLECTION
    # Chroma 集合名约束：3~63 字符，只允许 [a-zA-Z0-9._-]，首尾必须是字母或数字
    if not (3 <= len(collection) <= 63) or not collection[0].isalnum() or not collection[-1].isalnum():
        warnings.append(f"KB_COLLECTION={collection!r} 不满足 Chroma 命名规则，已回落到 {DEFAULT_COLLECTION}")
        collection = DEFAULT_COLLECTION

    chunk_size = _raw_int("KB_CHUNK_SIZE", 500, minimum=80)
    chunk_overlap = _raw_int("KB_CHUNK_OVERLAP", 80, minimum=0)
    if chunk_overlap >= chunk_size:
        fallback = max(0, chunk_size // 5)
        warnings.append(
            f"KB_CHUNK_OVERLAP={chunk_overlap} 必须小于 KB_CHUNK_SIZE={chunk_size}，已回落到 {fallback}"
        )
        chunk_overlap = fallback

    provider = (_raw("KB_EMBEDDING_PROVIDER") or "auto").lower()
    if provider not in {"auto", "openai", "hash"}:
        warnings.append(f"KB_EMBEDDING_PROVIDER={provider!r} 不支持，已按 auto 处理")
        provider = "auto"

    api_key = (
        _raw("KB_EMBEDDING_API_KEY")
        or _raw("LLM_API_KEY")
        or _raw("DASHSCOPE_API_KEY")
        or _raw("OPENAI_API_KEY")
        or ""
    )
    base_url = _raw("KB_EMBEDDING_BASE_URL") or ""
    model = _raw("KB_EMBEDDING_MODEL") or ""

    if provider == "auto":
        provider = "openai" if (api_key and base_url and model) else "hash"
    if provider == "openai":
        if not base_url or not model:
            warnings.append(
                "KB_EMBEDDING_PROVIDER=openai 但缺少 KB_EMBEDDING_BASE_URL / KB_EMBEDDING_MODEL，已回落到 hash"
            )
            provider = "hash"
        elif not api_key:
            warnings.append("未配置 embedding 密钥，已回落到 hash")

    batch = _raw_int("KB_EMBEDDING_BATCH", 16, minimum=1)
    timeout = _raw_float("KB_EMBEDDING_TIMEOUT", 30.0)
    hash_dim = _raw_int("KB_HASH_DIM", 512, minimum=64)

    return KBConfig(
        data_dir=data_dir,
        upload_dir=upload_dir,
        chroma_dir=chroma_dir,
        manifest_path=manifest_path,
        collection=collection,
        max_file_mb=_raw_int("KB_MAX_FILE_MB", 20, minimum=1),
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        allowed_ext=_parse_exts(_raw("KB_ALLOWED_EXT")),
        embedding_provider=provider,
        embedding_base_url=base_url.rstrip("/"),
        embedding_model=model or "text-embedding-v3",
        embedding_api_key=api_key,
        embedding_batch=batch,
        embedding_timeout=timeout,
        hash_dim=hash_dim,
        extra_warnings=tuple(warnings),
    )


@lru_cache(maxsize=1)
def get_kb_config() -> KBConfig:
    """全局单例。测试里改完环境变量要调用 `reset_kb_config()`。"""
    return build_config()


def reset_kb_config() -> None:
    get_kb_config.cache_clear()


def ensure_dirs(cfg: KBConfig | None = None) -> KBConfig:
    """建好数据目录；返回配置，方便链式调用。"""
    conf = cfg or get_kb_config()
    for directory in (conf.data_dir, conf.upload_dir, conf.chroma_dir):
        directory.mkdir(parents=True, exist_ok=True)
    return conf
