"""入库原文获取：bind 路径或 MinIO 对象 → 检索服务可读的临时文件。

路径分支只允许读取配置的根目录，避免一个已授权的服务请求变成任意文件读取。
object_key 分支把对象下载到 ``RETRIEVAL_WORK_DIR`` 下的独立临时目录，任务结束
（成功或失败）都会在 finally 中删除，符合“中间文件只落 /tmp 并清理”。
"""

from __future__ import annotations

import hashlib
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .config import Settings
from .schemas import IngestRequest

_SAFE_NAME_RE = re.compile(r"[^\w.\-()\u4e00-\u9fff]+", re.UNICODE)


class SourceError(RuntimeError):
    def __init__(self, code: str, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass
class PreparedSource:
    path: Path
    display_path: str
    sha256: str
    filename: str
    temp_dir: Path | None = None

    def cleanup(self) -> None:
        if self.temp_dir is not None:
            shutil.rmtree(self.temp_dir, ignore_errors=True)
            self.temp_dir = None


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _is_allowed(path: Path, settings: Settings) -> bool:
    for root in settings.allowed_roots:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def _resolve_local(raw: str, settings: Settings) -> tuple[Path, str]:
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = settings.source_root / candidate
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise SourceError("SOURCE_NOT_FOUND", f"原文不存在或不可读：{raw}：{exc}") from exc
    if not resolved.is_file():
        raise SourceError("SOURCE_NOT_FOUND", f"原文不是普通文件：{raw}")
    if not _is_allowed(resolved, settings):
        roots = ", ".join(str(item) for item in settings.allowed_roots)
        raise SourceError("SOURCE_OUTSIDE_ALLOWED_ROOTS", f"原文路径不在允许的根目录内：{roots}")
    try:
        display = resolved.relative_to(settings.source_root).as_posix()
    except ValueError:
        display = resolved.as_posix()
    return resolved, display


def _safe_filename(req: IngestRequest) -> str:
    raw = req.filename or req.object_key or "original.bin"
    name = Path(raw).name.replace("\x00", "")
    name = _SAFE_NAME_RE.sub("_", name).strip(" .")
    if not name:
        name = "original.bin"
    return name[:200]


def _minio_client(settings: Settings):
    try:
        from minio import Minio  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SourceError(
            "OBJECT_STORE_UNAVAILABLE",
            "未安装 minio SDK，无法读取 object_key；请安装 requirements-retrieval.txt 或改用 path 分支",
            status_code=503,
        ) from exc
    endpoint = settings.minio_endpoint
    if not endpoint:
        raise SourceError(
            "OBJECT_STORE_UNAVAILABLE",
            "未配置 MINIO_ENDPOINT，无法读取 object_key",
            status_code=503,
        )
    secure = settings.minio_secure
    if "://" in endpoint:
        parsed = urlsplit(endpoint)
        endpoint = parsed.netloc
        secure = parsed.scheme == "https"
    return Minio(
        endpoint,
        access_key=settings.minio_access_key or None,
        secret_key=settings.minio_secret_key or None,
        secure=secure,
    )


def _download_object(req: IngestRequest, settings: Settings) -> tuple[Path, Path]:
    settings.work_dir.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(tempfile.mkdtemp(prefix="retrieval-source-", dir=str(settings.work_dir)))
    filename = _safe_filename(req)
    target = temp_dir / filename
    try:
        client = _minio_client(settings)
        client.fget_object(settings.minio_bucket, str(req.object_key), str(target))
    except SourceError:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise SourceError(
            "OBJECT_FETCH_FAILED",
            f"从 MinIO 读取对象失败（bucket={settings.minio_bucket}, key={req.object_key}）：{type(exc).__name__}: {exc}",
            status_code=503,
        ) from exc
    if not target.is_file() or target.stat().st_size == 0:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise SourceError("SOURCE_NOT_FOUND", f"MinIO 对象为空：{req.object_key}", status_code=400)
    return target, temp_dir


def materialize_source(req: IngestRequest, settings: Settings) -> PreparedSource:
    """把请求中的来源解析成真实本地文件并把 sha256 算好。"""
    if req.object_key:
        path, temp_dir = _download_object(req, settings)
        display = (
            req.source_path.strip()
            if req.source_path
            else f"minio://{settings.minio_bucket}/{req.object_key}"
        )
        return PreparedSource(
            path=path,
            display_path=display,
            sha256=file_sha256(path),
            filename=path.name,
            temp_dir=temp_dir,
        )

    raw = req.path_value
    assert raw is not None
    path, display = _resolve_local(raw, settings)
    return PreparedSource(
        path=path,
        display_path=display,
        sha256=file_sha256(path),
        filename=path.name,
    )
