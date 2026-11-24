"""上传安全：文件名清洗、路径穿越防护、大小与类型校验。

这里的每一条都不是"防御性编程的仪式感"，而是验收要求里明确写的：

| 要求 | 对应实现 |
|---|---|
| 文件类型校验 | `detect_type()`：只认白名单后缀，且后缀来自清洗后的文件名 |
| 文件名校验 | `sanitize_filename()`：去掉路径、控制字符、Windows 非法字符、保留设备名 |
| 路径穿越 | 落盘名只取 basename；`resolve_upload_path()` 再断言目标在 upload_dir 内 |
| 大小限制 | `check_size()`：默认 20 MB，可配 |
| 空文件 | `check_size()`：0 字节直接拒绝 |

注意：**落盘路径永远由清洗后的文件名 + 受控目录拼接**，绝不直接用请求里的
`file.filename` 拼 `os.path.join` —— 否则 `../../backend/.env` 就能覆盖配置文件。
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from .config import ALL_SUFFIXES, KBConfig
from .errors import KBCode, KBError

#: Windows 设备名，作为文件名会直接写失败
_RESERVED_STEMS = {"con", "prn", "aux", "nul"} | {
    f"com{i}" for i in range(1, 10)
} | {f"lpt{i}" for i in range(1, 10)}

_ILLEGAL = re.compile(r'[<>:"|?*\x00-\x1f]')
_MAX_STEM = 80


def detect_type(filename: str) -> str:
    """返回不带点的文件类型（md/txt/pdf/docx），不支持时抛 415。"""
    suffix = Path(filename).suffix.lower()
    if suffix not in ALL_SUFFIXES:
        raise KBError(
            KBCode.KB_UNSUPPORTED_TYPE,
            f"不支持的文件类型 {suffix or '(无扩展名)'}，仅支持：{', '.join(ALL_SUFFIXES)}",
        )
    return suffix.lstrip(".")


def sanitize_filename(raw: str | None) -> str:
    """把用户提供的文件名收敛成可安全落盘的 basename。

    只保留最后一段（同时兼容 `/` 与 `\\`），再逐个剔除危险字符。
    任何清洗后为空的输入都视为非法参数。
    """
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
    if len(stem) > _MAX_STEM:
        stem = stem[:_MAX_STEM]

    cleaned = f"{stem}{suffix}" if suffix else stem
    # 二次确认：清洗后的名字不能再包含任何路径分隔符
    if "/" in cleaned or "\\" in cleaned or cleaned in {".", ".."}:
        raise KBError(KBCode.KB_INVALID_PARAMS, "文件名不合法")
    return cleaned


def doc_id_for(doc_name: str) -> str:
    """文档稳定 ID：只由文件名决定。

    这样"重传新版本"不会换 ID：向量库能按 `doc_id` 精确删除旧版本，
    前端也不必因为换版本而丢掉选中的文档。
    """
    digest = hashlib.sha256(doc_name.casefold().encode("utf-8")).hexdigest()
    return f"d-{digest[:12]}"


def resolve_upload_path(cfg: KBConfig, doc_name: str) -> Path:
    """拼出落盘路径，并断言它确实在 upload_dir 之内（防路径穿越的最后一道闸）。"""
    base = cfg.upload_dir.resolve()
    target = (base / doc_name).resolve()
    if not target.is_relative_to(base):
        raise KBError(KBCode.KB_INVALID_PARAMS, "非法的文件路径")
    if target.parent != base:
        raise KBError(KBCode.KB_INVALID_PARAMS, "只允许上传单层文件，不允许子目录")
    return target


def check_size(size: int, cfg: KBConfig) -> None:
    if size <= 0:
        raise KBError(KBCode.KB_EMPTY_FILE, "文件内容为空")
    if size > cfg.max_file_bytes:
        raise KBError(
            KBCode.KB_FILE_TOO_LARGE,
            f"文件超过大小上限（{cfg.max_file_mb} MB）",
        )


def check_type_allowed(file_type: str, cfg: KBConfig) -> None:
    if f".{file_type}" not in cfg.allowed_ext:
        raise KBError(
            KBCode.KB_UNSUPPORTED_TYPE,
            f"当前配置不允许上传 .{file_type}（KB_ALLOWED_EXT={','.join(cfg.allowed_ext)}）",
        )


def repo_relative(path: Path) -> str:
    """仓库相对路径（正斜杠）；不在仓库内时退回绝对路径，至少不会编造。"""
    from .config import REPO_ROOT

    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return resolved.as_posix()


def human_size(size: int) -> str:
    units = ("B", "KB", "MB", "GB")
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def safe_stem(path: Path) -> str:
    return os.path.splitext(path.name)[0]
