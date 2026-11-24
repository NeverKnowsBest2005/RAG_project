from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .config import KBConfig, ensure_dirs, get_kb_config
from .errors import KBCode, KBError
from .models import DocStatus, DocumentRecord

logger = logging.getLogger(__name__)

MANIFEST_VERSION = 1
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.RLock:
    key = str(path)
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
        return lock


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class KBStore:
    def __init__(self, cfg: KBConfig | None = None) -> None:
        self.cfg = ensure_dirs(cfg or get_kb_config())
        self._lock = _lock_for(self.cfg.manifest_path)

    def _empty(self) -> dict[str, Any]:
        return {"version": MANIFEST_VERSION, "updated_at": now_iso(), "documents": {}}

    def _load(self) -> dict[str, Any]:
        path = self.cfg.manifest_path
        if not path.is_file():
            return self._empty()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.exception("manifest 读取失败，尝试备份恢复")
            backup = path.with_suffix(".json.bak")
            if backup.is_file():
                try:
                    return self._coerce(json.loads(backup.read_text(encoding="utf-8")))
                except (OSError, json.JSONDecodeError):
                    logger.exception("备份也不可用，按空清单启动")
            return self._empty()
        return self._coerce(data)

    @staticmethod
    def _coerce(data: Any) -> dict[str, Any]:
        if not isinstance(data, dict) or not isinstance(data.get("documents"), dict):
            return {"version": MANIFEST_VERSION, "updated_at": now_iso(), "documents": {}}
        data.setdefault("version", MANIFEST_VERSION)
        return data

    def _save(self, data: dict[str, Any]) -> None:
        path = self.cfg.manifest_path
        path.parent.mkdir(parents=True, exist_ok=True)
        data["version"] = MANIFEST_VERSION
        data["updated_at"] = now_iso()

        if path.is_file():
            try:
                shutil.copy2(path, path.with_suffix(".json.bak"))
            except OSError:
                logger.warning("manifest 备份失败，继续写入")

        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".manifest-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, path)
        except OSError as exc:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise KBError(KBCode.KB_VECTOR_WRITE_FAILED, "文档清单写入失败") from exc

    def save_record(self, record: DocumentRecord) -> DocumentRecord:
        with self._lock:
            data = self._load()
            data["documents"][record.doc_id] = record.model_dump(mode="json")
            self._save(data)
        return record

    def update_record(self, doc_id: str, **fields: Any) -> DocumentRecord | None:
        with self._lock:
            data = self._load()
            raw = data["documents"].get(doc_id)
            if raw is None:
                return None
            raw.update(fields)
            raw["updated_at"] = now_iso()
            try:
                record = DocumentRecord(**raw)
            except Exception:  # noqa: BLE001
                logger.exception("记录字段非法 doc_id=%s", doc_id)
                return None
            data["documents"][doc_id] = record.model_dump(mode="json")
            self._save(data)
        return record

    def get(self, doc_id: str) -> DocumentRecord | None:
        with self._lock:
            raw = self._load()["documents"].get(doc_id)
        return self._to_record(raw)

    def get_by_name(self, doc_name: str) -> DocumentRecord | None:
        needle = doc_name.casefold()
        with self._lock:
            raws = list(self._load()["documents"].values())
        for raw in raws:
            if isinstance(raw, dict) and str(raw.get("doc_name", "")).casefold() == needle:
                return self._to_record(raw)
        return None

    @staticmethod
    def _to_record(raw: Any) -> DocumentRecord | None:
        if not isinstance(raw, dict):
            return None
        try:
            return DocumentRecord(**raw)
        except Exception:  # noqa: BLE001
            logger.exception("manifest 记录损坏 doc_id=%s", raw.get("doc_id"))
            return None

    def list(
        self, *, status: DocStatus | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[list[DocumentRecord], int, dict[str, int]]:
        with self._lock:
            raws: Iterable[Any] = list(self._load()["documents"].values())

        records: list[DocumentRecord] = []
        counts = {item.value: 0 for item in DocStatus}
        for raw in raws:
            record = self._to_record(raw)
            if record is None:
                continue
            counts[record.status.value] = counts.get(record.status.value, 0) + 1
            if status is None or record.status is status:
                records.append(record)

        records.sort(key=lambda item: item.updated_at or item.created_at, reverse=True)
        return records[offset : offset + limit], len(records), counts

    def delete_record(self, doc_id: str) -> DocumentRecord | None:
        with self._lock:
            data = self._load()
            raw = data["documents"].pop(doc_id, None)
            if raw is None:
                return None
            self._save(data)
        return self._to_record(raw)

    def counts(self) -> dict[str, int]:
        with self._lock:
            raws = list(self._load()["documents"].values())
        counts = {item.value: 0 for item in DocStatus}
        for raw in raws:
            value = str(raw.get("status", DocStatus.PENDING.value)) if isinstance(raw, dict) else ""
            counts[value] = counts.get(value, 0) + 1
        counts["total"] = len(raws)
        return counts

    def file_path(self, doc_name: str) -> Path:
        return self.cfg.upload_dir / doc_name

    def write_file(self, doc_name: str, data: bytes) -> Path:
        target = self.file_path(doc_name)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=".upload-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, target)
        except OSError as exc:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise KBError(KBCode.KB_VECTOR_WRITE_FAILED, "文件保存失败，请检查磁盘空间") from exc
        return target

    def read_file(self, doc_name: str) -> bytes:
        path = self.file_path(doc_name)
        if not path.is_file():
            raise KBError(KBCode.KB_SOURCE_MISSING, "原始文件已不存在，请重新上传")
        try:
            return path.read_bytes()
        except OSError as exc:
            raise KBError(KBCode.KB_SOURCE_MISSING, "原始文件读取失败，请重新上传") from exc

    def delete_file(self, doc_name: str) -> bool:
        path = self.file_path(doc_name)
        try:
            if path.is_file():
                path.unlink()
                return True
        except OSError:
            logger.warning("删除原始文件失败：%s", path)
        return False
