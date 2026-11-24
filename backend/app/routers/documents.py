from __future__ import annotations

import hashlib
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Query, UploadFile
from fastapi.responses import JSONResponse

from ..config import REPO_ROOT, get_upload_settings
from ..db import (
    create_document_with_job,
    find_by_sha,
    get_latest_job,
    init_db,
    now_iso,
)
from ..errors import error_body

router = APIRouter(prefix="/api/documents", tags=["documents"])

READ_CHUNK = 1024 * 1024
_ILLEGAL = re.compile(r'[<>:"|?*\x00-\x1f]')


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content=error_body(code, message))


def _safe_name(raw: str | None) -> str:
    if not raw or not raw.strip():
        raise ValueError("缺少文件名")
    name = raw.strip().replace("\\", "/").split("/")[-1]
    name = _ILLEGAL.sub("_", name).strip().strip(".").strip()
    if not name or len(name) > 120:
        raise ValueError("文件名不合法或过长")
    return name


def _payload(document: dict[str, Any], job: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "doc_id": document["doc_id"],
        "kb_id": document["kb_id"],
        "doc_name": document["doc_name"],
        "mime": document["mime"],
        "size_bytes": document["size_bytes"],
        "sha256": document["sha256"],
        "version": document["version"],
        "status": document["status"],
        "chunk_count": document["chunk_count"],
        "embedding_model": document["embedding_model"] or None,
        "created_at": document["created_at"],
        "updated_at": document["updated_at"],
        "job": {
            "job_id": job["job_id"],
            "stage": job["stage"],
            "progress": job["progress"],
        }
        if job
        else None,
        "error": (
            {"code": document["error_code"], "message": document["error_message"]}
            if document.get("error_code")
            else None
        ),
    }


@router.post("", status_code=202)
async def upload_document(
    file: UploadFile = File(...),
    kb_id: str = Query("default", max_length=64),
) -> JSONResponse:
    settings = get_upload_settings()
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    init_db()

    try:
        doc_name = _safe_name(file.filename)
    except ValueError as exc:
        return _error(400, "UNSUPPORTED_FILE_TYPE", str(exc))

    suffix = Path(doc_name).suffix.lower()
    if suffix not in settings.allowed_ext:
        return _error(
            415,
            "UNSUPPORTED_FILE_TYPE",
            f"不支持的文件类型 {suffix or '(无扩展名)'}，仅支持：{', '.join(settings.allowed_ext)}",
        )

    tmp_dir = settings.upload_dir / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(tmp_dir), prefix="upload-", suffix=".part")
    digest = hashlib.sha256()
    total = 0

    try:
        with os.fdopen(fd, "wb") as handle:
            while True:
                chunk = await file.read(READ_CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                if total > settings.max_file_bytes:
                    raise OverflowError
                digest.update(chunk)
                handle.write(chunk)

        if total == 0:
            return _error(400, "EMPTY_DOCUMENT", "文件内容为空")

        sha256 = digest.hexdigest()
        existing = find_by_sha(kb_id, sha256)
        if existing is not None:
            job = get_latest_job(existing["doc_id"])
            return JSONResponse(status_code=200, content=_payload(existing, job))

        doc_id = f"doc_{uuid.uuid4().hex[:10].upper()}"
        job_id = f"job_{uuid.uuid4().hex[:10].upper()}"
        target_dir = settings.upload_dir / doc_id
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / f"original{suffix}"
        os.replace(tmp_name, target)

        stamp = now_iso()
        document = {
            "doc_id": doc_id,
            "kb_id": kb_id,
            "doc_name": doc_name,
            "mime": file.content_type or "",
            "size_bytes": total,
            "sha256": sha256,
            "version": 1,
            "status": "queued",
            "chunk_count": 0,
            "embedding_model": "",
            "error_code": None,
            "error_message": None,
            "created_at": stamp,
            "updated_at": stamp,
        }
        job = {
            "job_id": job_id,
            "doc_id": doc_id,
            "status": "queued",
            "stage": "queued",
            "progress": 0,
            "attempts": 0,
            "error_code": None,
            "error_message": None,
            "created_at": stamp,
            "updated_at": stamp,
        }
        try:
            file_path = target.resolve().relative_to(REPO_ROOT).as_posix()
        except ValueError:
            file_path = str(target)
        create_document_with_job(document, job, file_path)
        return JSONResponse(status_code=202, content=_payload(document, job))

    except OverflowError:
        return _error(
            413, "FILE_TOO_LARGE", f"文件超过上限（{settings.max_file_mb} MB）"
        )
    finally:
        for leftover in (tmp_name,):
            try:
                if os.path.exists(leftover):
                    os.unlink(leftover)
            except OSError:
                pass
