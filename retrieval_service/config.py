"""检索服务配置：全部来自环境变量，启动后视为只读。"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

HASH_PROVIDER = "hash"
HASH_DIM = 256


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _int_env(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _bool_env(name: str, default: bool = False) -> bool:
    raw = _env(name)
    if not raw:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    log_level: str

    # Chroma
    chroma_mode: str
    chroma_host: str
    chroma_port: int
    chroma_ssl: bool
    chroma_persist_dir: Path
    collection_name: str | None
    # 官方镜像的 HTTP /api/v2/version 返回的是 API 版本（不是 pip 包版本）。
    # 因此把“部署约定/镜像 tag”显式写进环境变量，在启动自检中与客户端包版本核对。
    chroma_server_version: str

    # Embedding
    embedding_provider: str
    embedding_dim: int
    embedding_cache_path: Path

    # 鉴权
    service_token: str

    # 文件来源：只允许读取这些根目录下的文件
    source_root: Path
    allowed_roots: tuple[Path, ...]

    # MinIO / S3 兼容对象存储（object_key 分支）
    minio_endpoint: str
    minio_access_key: str
    minio_secret_key: str
    minio_bucket: str
    minio_secure: bool

    work_dir: Path
    max_ingest_workers: int

    @property
    def embedding_name(self) -> str:
        return f"{self.embedding_provider}-{self.embedding_dim}"


def _split_roots(raw: str) -> tuple[Path, ...]:
    return tuple(Path(item).expanduser().resolve() for item in raw.split(os.pathsep) if item.strip())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """读取一次环境变量；测试可调用 ``get_settings.cache_clear()``。"""
    source_root = Path(_env("RETRIEVAL_SOURCE_ROOT") or _env("KB_DIR") or Path.cwd()).expanduser().resolve()
    upload_root = Path(_env("RETRIEVAL_UPLOADS_DIR") or (source_root / "data" / "uploads")).expanduser().resolve()
    extra = _split_roots(_env("RETRIEVAL_ALLOWED_ROOTS"))
    allowed = tuple(dict.fromkeys((source_root, upload_root, *extra)))

    work_dir = Path(_env("RETRIEVAL_WORK_DIR") or (Path(tempfile.gettempdir()) / "rag-retrieval"))
    cache_path = Path(_env("RETRIEVAL_EMBEDDING_CACHE") or (work_dir / "embedding_cache.sqlite"))
    persist_dir = Path(
        _env("CHROMA_PERSIST_DIR")
        or (Path(_env("RETRIEVAL_PERSIST_DIR") or "data/vector_store/default"))
    ).expanduser()

    provider = _env("EMBEDDING_PROVIDER", HASH_PROVIDER).lower()
    dim = _int_env("EMBEDDING_DIM", HASH_DIM)

    return Settings(
        host=_env("RETRIEVAL_HOST", "0.0.0.0"),
        port=_int_env("RETRIEVAL_PORT", _int_env("PORT", 8100)),
        log_level=_env("LOG_LEVEL", "INFO").upper(),
        chroma_mode=_env("CHROMA_MODE", "server").lower(),
        chroma_host=_env("CHROMA_HOST", "localhost"),
        chroma_port=_int_env("CHROMA_PORT", 8000),
        chroma_ssl=_bool_env("CHROMA_SSL", False),
        chroma_persist_dir=persist_dir,
        collection_name=_env("CHROMA_COLLECTION") or None,
        chroma_server_version=_env("CHROMA_SERVER_VERSION", "1.5.9"),
        embedding_provider=provider,
        embedding_dim=dim,
        embedding_cache_path=cache_path,
        service_token=_env("RETRIEVAL_SERVICE_TOKEN"),
        source_root=source_root,
        allowed_roots=allowed,
        minio_endpoint=_env("MINIO_ENDPOINT"),
        minio_access_key=_env("MINIO_ACCESS_KEY") or _env("MINIO_ROOT_USER"),
        minio_secret_key=_env("MINIO_SECRET_KEY") or _env("MINIO_ROOT_PASSWORD"),
        minio_bucket=_env("MINIO_BUCKET", "rag-uploads"),
        minio_secure=_bool_env("MINIO_SECURE", False),
        work_dir=work_dir,
        max_ingest_workers=max(1, _int_env("RETRIEVAL_MAX_INGEST_WORKERS", 2)),
    )
