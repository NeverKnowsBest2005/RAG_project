"""文档清单（manifest）与原始文件存储。

为什么用 JSON 清单而不是数据库
------------------------------
本轮只需要"文档 → 状态 → 块数 → 错误原因"这点元数据，量级是几十篇；
引入 SQLite/MySQL 会让组内多一套部署依赖。清单用**原子写**（临时文件 + `os.replace`）
保证进程被杀时不会留下半个 JSON，读坏了还能从 `.bak` 恢复。

并发
----
FastAPI 的同步 interface 跑在线程池里，后台入库任务也可能并发，
所以所有读写都在 `threading.RLock` 内完成；同一时刻只会有一个写者。
"""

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
from .models import DocStatus, DocumentError, DocumentRecord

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
    """清单 + 文件的一体化存储。"""

    def __init__(self, cfg: KBConfig | None = None) -> None:
        self.cfg = ensure_dirs(cfg or get_kb_config())
        self._lock = _lock_for(self.cfg.manifest_path)

    # ------------------------------------------------------------------ 清单
    def _empty(self) -> dict[str, Any]:
        return {"version": MANIFEST_VERSION, "updated_at": now_iso(), "documents": {}}

    def _load(self) -> dict[str, Any]:
        path = self.cfg.manifest_path
        if not path.is_file():
            return self._empty()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.exception("manifest 读取失败，尝试 .bak 恢复：%s", path)
            backup = path.with_suffix(".json.bak")
            if backup.is_file():
                try:
                    data = json.loads(backup.read_text(encoding="utf-8"))
                    logger.warning("已从备份恢复 manifest：%s", backup)
                    return self._coerce(data)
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

        # 先备份上一版，再原子替换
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

    # ------------------------------------------------------------- 记录读写
    def save_record(self, record: DocumentRecord) -> DocumentRecord:
        with self._lock:
            data = self._load()
            data["documents"][record.doc_id] = record.model_dump(mode="json")
            self._save(data)
        return record

    def update_record(self, doc_id: str, **fields: Any) -> DocumentRecord | None:
        """按字段更新；不存在的记录返回 None（不偷偷新建）。"""
        with self._lock:
            data = self._load()
            raw = data["documents"].get(doc_id)
            if raw is None:
                return None
            raw.update({key: value for key, value in fields.items() if value is not None})
            raw["updated_at"] = now_iso()
            try:
                record = DocumentRecord(**raw)
            except Exception:  # noqa: BLE001 - 脏数据不能让整个接口 500
                logger.exception("manifest 中的记录损坏，已跳过：%s", doc_id)
                return None
            data["documents"][doc_id] = record.model_dump(mode="json")
            self._save(data)
        return record

    def get(self, doc_id: str) -> DocumentRecord | None:
        with self._lock:
            raw = self._load()["documents"].get(doc_id)
            if raw is None:
                return None
            try:
                return DocumentRecord(**raw)
            except Exception:  # noqa: BLE001
                logger.exception("manifest 中的记录损坏：%s", doc_id)
                return None

    def get_by_name(self, doc_name: str) -> DocumentRecord | None:
        needle = doc_name.casefold()
        with self._lock:
            for raw in self._load()["documents"].values():
                if str(raw.get("doc_name", "")).casefold() == needle:
                    try:
                        return DocumentRecord(**raw)
                    except Exception:  # noqa: BLE001
                        logger.exception("manifest 中的记录损坏：%s", raw.get("doc_id"))
                        return None
        return None

    def list(
        self,
        *,
        status: DocStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[DocumentRecord], int, dict[str, int]]:
        with self._lock:
            raw_items: Iterable[dict[str, Any]] = self._load()["documents"].values()

        records: list[DocumentRecord] = []
        counts = {status.value: 0 for status in DocStatus}
        for raw in raw_items:
            try:
                record = DocumentRecord(**raw)
            except Exception:  # noqa: BLE001
                logger.warning("跳过损坏的文档记录：%r", raw.get("doc_id"))
                continue
            counts[record.status.value] = counts.get(record.status.value, 0) + 1
            if status is not None and record.status is not status:
                continue
            records.append(record)

        records.sort(key=lambda item: item.updated_at or item.created_at, reverse=True)
        total = len(records)
        return records[offset : offset + limit], total, counts

    def delete_record(self, doc_id: str) -> DocumentRecord | None:
        with self._lock:
            data = self._load()
            raw = data["documents"].pop(doc_id, None)
            if raw is None:
                return None
            self._save(data)
            try:
                return DocumentRecord(**raw)
            except Exception:  # noqa: BLE001
                return None

    def counts(self) -> dict[str, int]:
        with self._lock:
            raws = list(self._load()["documents"].values())
        counts = {status.value: 0 for status in DocStatus}
        for raw in raws:
            value = str(raw.get("status", DocStatus.PENDING.value))
            counts[value] = counts.get(value, 0) + 1
        counts["total"] = len(raws)
        return counts

    # --------------------------------------------------------------- 文件区
    def file_path(self, doc_name: str) -> Path:
        return self.cfg.upload_dir / doc_name

    def write_file(self, doc_name: str, data: bytes) -> Path:
        """原子落盘：先写同目录临时文件，再 replace，避免半截文件被索引。"""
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
            raise KBError(KBCode.KB_SOURCE_MISSING, "原始文件已不存在，无法重建索引，请重新上传")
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

    def file_size(self, doc_name: str) -> int:
        path = self.file_path(doc_name)
        return path.stat().st_size if path.is_file() else 0

    # ------------------------------------------------------------- 便捷构造
    @staticmethod
    def failed(code: KBCode, message: str) -> DocumentError:
        return DocumentError(code=code.value, message=message)
