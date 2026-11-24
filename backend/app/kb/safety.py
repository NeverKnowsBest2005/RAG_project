from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .config import ALL_SUFFIXES, REPO_ROOT, KBConfig
from .errors import KBCode, KBError

_RESERVED_STEMS = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {
    f"lpt{i}" for i in range(1, 10)
}
_ILLEGAL = re.compile(r'[<>:"|?*\x00-\x1f]')
_MAX_STEM = 80


def detect_type(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix not in ALL_SUFFIXES:
        raise KBError(
            KBCode.KB_UNSUPPORTED_TYPE,
            f"不支持的文件类型 {suffix or '(无扩展名)'}，仅支持：{', '.join(ALL_SUFFIXES)}",
        )
    return suffix.lstrip(".")


def sanitize_filename(raw: str | None) -> str:
    if not raw or not str(raw).strip():
        raise KBError(KBCode.KB_INVALID_PARAMS, "缺少文件名")

    name = str(raw).strip().replace("\\", "/").split("/")[-1]
    name = _ILLEGAL.sub("_", name).strip().strip(".").strip()
    if not name:
        raise KBError(KBCode.KB_INVALID_PARAMS, "文件名清洗后为空，请重命名后再上传")

    suffix = Path(name).suffix.lower()
    stem = name[: len(name) - len(suffix)] if suffix else name
    stem = stem.strip().strip(".") or "document"
    if stem.lower() in _RESERVED_STEMS:
        stem = f"_{stem}"
    stem = stem[:_MAX_STEM]

    cleaned = f"{stem}{suffix}" if suffix else stem
    if "/" in cleaned or "\\" in cleaned or cleaned in {".", ".."}:
        raise KBError(KBCode.KB_INVALID_PARAMS, "文件名不合法")
    return cleaned


def doc_id_for(doc_name: str) -> str:
    digest = hashlib.sha256(doc_name.casefold().encode("utf-8")).hexdigest()
    return f"d-{digest[:12]}"


def resolve_upload_path(cfg: KBConfig, doc_name: str) -> Path:
    base = cfg.upload_dir.resolve()
    target = (base / doc_name).resolve()
    if not target.is_relative_to(base) or target.parent != base:
        raise KBError(KBCode.KB_INVALID_PARAMS, "非法的文件路径")
    return target


def check_size(size: int, cfg: KBConfig) -> None:
    if size <= 0:
        raise KBError(KBCode.KB_EMPTY_FILE, "文件内容为空")
    if size > cfg.max_file_bytes:
        raise KBError(KBCode.KB_FILE_TOO_LARGE, f"文件超过大小上限（{cfg.max_file_mb} MB）")


def check_type_allowed(file_type: str, cfg: KBConfig) -> None:
    if f".{file_type}" not in cfg.allowed_ext:
        raise KBError(
            KBCode.KB_UNSUPPORTED_TYPE,
            f"当前配置不允许上传 .{file_type}（KB_ALLOWED_EXT={','.join(cfg.allowed_ext)}）",
        )


def repo_relative(path: Path) -> str:
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return resolved.as_posix()
