"""对象存储抽象（S2-04）：同一套接口，两种后端。

- ``STORAGE_BACKEND=local``：直接读写 ``data/uploads``，行为与 v2.0 完全一致，
  既有测试（断言 ``data/uploads/{doc_id}`` 存在）不需要改。
- ``STORAGE_BACKEND=s3``：写 MinIO / 任意 S3 兼容服务，key 布局与本地一致
  （``{doc_id}/original.{ext}``），所以迁移时只要把目录搬进 bucket 即可。

为什么上传走对象存储、下载仍走 backend 代理：
契约 §7.4 要求鉴权与部门可见性在 backend 判定，浏览器直连 MinIO 会绕过
这一层。等阶段四有了网关再考虑预签名 URL。
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator, Protocol

from .config import get_platform_settings, get_upload_settings

logger = logging.getLogger(__name__)

CHUNK = 1024 * 1024


class StorageError(RuntimeError):
    """存储层错误。``code`` 直接映射成契约错误码。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ObjectStat:
    key: str
    size: int
    etag: str = ""
    last_modified: str = ""


class ObjectStore(Protocol):
    backend: str

    def put_file(self, key: str, source: Path) -> ObjectStat: ...
    def put_bytes(self, key: str, data: bytes) -> ObjectStat: ...
    def get_bytes(self, key: str) -> bytes: ...
    def open_stream(self, key: str) -> Iterator[bytes]: ...
    def stat(self, key: str) -> ObjectStat | None: ...
    def delete(self, key: str) -> bool: ...
    def delete_prefix(self, prefix: str) -> int: ...
    def list(self, prefix: str = "") -> list[ObjectStat]: ...
    def local_path(self, key: str) -> Path | None: ...
    def materialize(self, key: str) -> tuple[Path, bool]: ...
    def health(self) -> str: ...


def _safe_key(key: str) -> str:
    """禁止 ``..`` 跳出根目录；对象 key 只允许相对路径。"""
    normalized = key.replace("\\", "/").lstrip("/")
    parts = [part for part in normalized.split("/") if part not in {"", "."}]
    if any(part == ".." for part in parts):
        raise StorageError("OBJECT_KEY_INVALID", f"非法对象 key：{key!r}")
    return "/".join(parts)


class LocalObjectStore:
    """文件系统实现：root 就是 ``data/uploads``。"""

    backend = "local"

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        return self.root / _safe_key(key)

    def put_file(self, key: str, source: Path) -> ObjectStat:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
        return ObjectStat(key=key, size=target.stat().st_size)

    def put_bytes(self, key: str, data: bytes) -> ObjectStat:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return ObjectStat(key=key, size=len(data))

    def get_bytes(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise StorageError("OBJECT_NOT_FOUND", f"对象不存在：{key}")
        return path.read_bytes()

    def open_stream(self, key: str) -> Iterator[bytes]:
        path = self._path(key)
        if not path.is_file():
            raise StorageError("OBJECT_NOT_FOUND", f"对象不存在：{key}")
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(CHUNK)
                if not chunk:
                    break
                yield chunk

    def stat(self, key: str) -> ObjectStat | None:
        path = self._path(key)
        if not path.is_file():
            return None
        return ObjectStat(key=key, size=path.stat().st_size)

    def delete(self, key: str) -> bool:
        path = self._path(key)
        if not path.is_file():
            return False
        path.unlink()
        return True

    def delete_prefix(self, prefix: str) -> int:
        directory = self._path(prefix)
        if not directory.exists():
            return 0
        removed = 0
        for path in directory.rglob("*"):
            if path.is_file():
                try:
                    path.unlink()
                    removed += 1
                except OSError:  # pragma: no cover - 文件被占用
                    logger.warning("删除对象失败：%s", path)
        for path in sorted(directory.rglob("*"), reverse=True):
            if path.is_dir():
                try:
                    path.rmdir()
                except OSError:  # pragma: no cover
                    pass
        try:
            directory.rmdir()
        except OSError:  # pragma: no cover
            pass
        return removed

    def list(self, prefix: str = "") -> list[ObjectStat]:
        base = self._path(prefix) if prefix else self.root
        if base.is_file():
            return [ObjectStat(key=prefix, size=base.stat().st_size)]
        if not base.exists():
            return []
        items: list[ObjectStat] = []
        for path in base.rglob("*"):
            if path.is_file():
                key = path.relative_to(self.root).as_posix()
                items.append(ObjectStat(key=key, size=path.stat().st_size))
        return items

    def local_path(self, key: str) -> Path | None:
        path = self._path(key)
        return path if path.is_file() else None

    def materialize(self, key: str) -> tuple[Path, bool]:
        path = self._path(key)
        if not path.is_file():
            raise StorageError("OBJECT_NOT_FOUND", f"对象不存在：{key}")
        return path, False

    def health(self) -> str:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            probe = self.root / ".health"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return "ok"
        except OSError as exc:  # pragma: no cover - 只读卷
            logger.warning("本地存储不可写：%s", exc)
            return "error"


class S3ObjectStore:
    """MinIO / S3 兼容实现（boto3）。"""

    backend = "s3"

    def __init__(self, endpoint: str, access_key: str, secret_key: str, bucket: str,
                 region: str = "us-east-1", secure: bool = False) -> None:
        import boto3
        from botocore.config import Config

        self.bucket = bucket
        scheme = "https" if secure else "http"
        base = endpoint if endpoint.startswith(("http://", "https://")) else f"{scheme}://{endpoint}"
        self._client = boto3.client(
            "s3",
            endpoint_url=base,
            aws_access_key_id=access_key or None,
            aws_secret_access_key=secret_key or None,
            region_name=region,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=2,
                read_timeout=10,
                retries={"max_attempts": 2},
            ),
        )
        self._bucket_ready = False

    # -- 内部 --
    def _ensure_bucket(self) -> None:
        if self._bucket_ready:
            return
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            self._client.head_bucket(Bucket=self.bucket)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"404", "NoSuchBucket", "NotFound"}:
                self._client.create_bucket(Bucket=self.bucket)
            else:  # pragma: no cover - 权限问题
                raise StorageError("STORAGE_UNAVAILABLE", f"bucket 不可用：{exc}") from exc
        except BotoCoreError as exc:
            raise StorageError("STORAGE_UNAVAILABLE", f"对象存储不可达：{exc}") from exc
        self._bucket_ready = True

    def _wrap(self, action, *, missing_ok: bool = False):
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            self._ensure_bucket()
            return action()
        except StorageError:
            raise
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"404", "NoSuchKey", "NotFound"} and missing_ok:
                return None
            raise StorageError("STORAGE_UNAVAILABLE", f"S3 操作失败：{exc}") from exc
        except BotoCoreError as exc:
            raise StorageError("STORAGE_UNAVAILABLE", f"对象存储不可达：{exc}") from exc

    # -- 接口 --
    def put_file(self, key: str, source: Path) -> ObjectStat:
        key = _safe_key(key)
        self._wrap(lambda: self._client.upload_file(str(source), self.bucket, key))
        size = source.stat().st_size
        try:
            source.unlink()
        except OSError:  # pragma: no cover
            pass
        return ObjectStat(key=key, size=size)

    def put_bytes(self, key: str, data: bytes) -> ObjectStat:
        key = _safe_key(key)
        self._wrap(
            lambda: self._client.put_object(Bucket=self.bucket, Key=key, Body=data)
        )
        return ObjectStat(key=key, size=len(data))

    def get_bytes(self, key: str) -> bytes:
        key = _safe_key(key)
        response = self._wrap(
            lambda: self._client.get_object(Bucket=self.bucket, Key=key), missing_ok=True
        )
        if response is None:
            raise StorageError("OBJECT_NOT_FOUND", f"对象不存在：{key}")
        return response["Body"].read()

    def open_stream(self, key: str) -> Iterator[bytes]:
        key = _safe_key(key)
        response = self._wrap(
            lambda: self._client.get_object(Bucket=self.bucket, Key=key), missing_ok=True
        )
        if response is None:
            raise StorageError("OBJECT_NOT_FOUND", f"对象不存在：{key}")
        body = response["Body"]
        try:
            for chunk in body.iter_chunks(CHUNK):
                yield chunk
        finally:
            body.close()

    def stat(self, key: str) -> ObjectStat | None:
        key = _safe_key(key)
        response = self._wrap(
            lambda: self._client.head_object(Bucket=self.bucket, Key=key),
            missing_ok=True,
        )
        if response is None:
            return None
        return ObjectStat(
            key=key,
            size=int(response.get("ContentLength", 0)),
            etag=str(response.get("ETag", "")).strip('"'),
            last_modified=str(response.get("LastModified", "")),
        )

    def delete(self, key: str) -> bool:
        key = _safe_key(key)
        if self.stat(key) is None:
            return False
        self._wrap(lambda: self._client.delete_object(Bucket=self.bucket, Key=key))
        return True

    def delete_prefix(self, prefix: str) -> int:
        prefix = _safe_key(prefix)
        items = self.list(prefix + "/" if not prefix.endswith("/") else prefix)
        if not items:
            return 0
        # 不用 delete_objects 批量删：MinIO 2023 版本要求请求带 Content-MD5，
        # boto3 的批量接口默认不带，会直接 400。逐条删在文档量级下足够快，
        # 也避免为了一个 header 自己拼 XML。
        for item in items:
            self._wrap(
                lambda key=item.key: self._client.delete_object(
                    Bucket=self.bucket, Key=key
                )
            )
        return len(items)

    def list(self, prefix: str = "") -> list[ObjectStat]:
        prefix = _safe_key(prefix) if prefix else ""
        paginator = self._client.get_paginator("list_objects_v2")
        items: list[ObjectStat] = []

        def _collect():
            for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
                for obj in page.get("Contents", []) or []:
                    items.append(
                        ObjectStat(
                            key=obj["Key"],
                            size=int(obj.get("Size", 0)),
                            etag=str(obj.get("ETag", "")).strip('"'),
                            last_modified=str(obj.get("LastModified", "")),
                        )
                    )
            return items

        return self._wrap(_collect) or []

    def local_path(self, key: str) -> Path | None:
        return None

    def materialize(self, key: str) -> tuple[Path, bool]:
        key = _safe_key(key)
        handle, name = tempfile.mkstemp(prefix="rag-s3-", suffix=Path(key).suffix)
        os.close(handle)
        target = Path(name)
        response = self._wrap(
            lambda: self._client.get_object(Bucket=self.bucket, Key=key), missing_ok=True
        )
        if response is None:
            target.unlink(missing_ok=True)
            raise StorageError("OBJECT_NOT_FOUND", f"对象不存在：{key}")
        with target.open("wb") as out:
            for chunk in response["Body"].iter_chunks(CHUNK):
                out.write(chunk)
        return target, True

    def health(self) -> str:
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            # 探服务而不是探 bucket：bucket 不存在时上传会自动创建，
            # 报 error 会让 /health 在首次部署时一直红着。
            self._client.list_buckets()
            return "ok"
        except (BotoCoreError, ClientError) as exc:
            logger.warning("对象存储健康检查失败：%s", exc)
            return "error"


@lru_cache(maxsize=4)
def _build(backend: str, endpoint: str, bucket: str, root: str) -> ObjectStore:
    if backend == "s3":
        cfg = get_platform_settings()
        return S3ObjectStore(
            endpoint=endpoint,
            access_key=cfg.s3_access_key,
            secret_key=cfg.s3_secret_key,
            bucket=bucket,
            region=cfg.s3_region,
            secure=cfg.s3_secure,
        )
    return LocalObjectStore(Path(root))


def get_storage() -> ObjectStore:
    """按 ``STORAGE_BACKEND`` 返回单例。配置变了要 ``get_storage.cache_clear()``。"""
    cfg = get_platform_settings()
    root = str(get_upload_settings().upload_dir)
    return _build(cfg.storage_backend, cfg.s3_endpoint, cfg.s3_bucket, root)


def reset_storage_cache() -> None:
    """测试或热切换配置后调用；生产不需要（进程重启即重建）。"""
    _build.cache_clear()


def storage_health() -> str:
    try:
        return get_storage().health()
    except Exception as exc:  # noqa: BLE001 - 健康检查不能抛
        logger.warning("存储健康检查异常：%s", exc)
        return "unavailable"


def original_key(doc_id: str) -> str | None:
    """找到某文档的原文件 key（扩展名不定，靠列举）。"""
    prefix = f"{doc_id}/"
    for item in get_storage().list(prefix):
        if Path(item.key).name.startswith("original."):
            return item.key
    return None
