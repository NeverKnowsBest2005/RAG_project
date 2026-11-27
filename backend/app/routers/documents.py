from __future__ import annotations

import hashlib
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, File, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from ..config import REPO_ROOT, get_upload_settings
from ..db import (
    create_document_with_job,
    create_job,
    find_by_sha,
    get_document,
    get_latest_job,
    init_db,
    list_documents,
    now_iso,
    soft_delete_document,
    update_document,
)
from ..errors import error_body
from ..filetypes import (
    MIME_BY_SUFFIX,
    declared_mime_compatible,
    detect_mime,
    extract_pdf_pages,
    extract_text,
)
from ..jobs import enqueue_job

router = APIRouter(prefix="/api/documents", tags=["documents"])

READ_CHUNK = 1024 * 1024
_ILLEGAL = re.compile(r'[<>:"|?*\x00-\x1f]')
_CONTEXT_LINES = 8
_MAX_WINDOW_LINES = 200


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


def _payload(
    document: dict[str, Any],
    job: dict[str, Any] | None,
    *,
    dedupe: bool = False,
) -> dict[str, Any]:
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
        "dedupe": dedupe,
        "job": {
            "job_id": job["job_id"],
            "stage": job["stage"],
            "progress": job["progress"],
            "status": job["status"],
        }
        if job
        else None,
        "error": (
            {"code": document["error_code"], "message": document["error_message"]}
            if document.get("error_code")
            else None
        ),
    }


def _remove_doc_dir(doc_id: str) -> None:
    directory = get_upload_settings().upload_dir / doc_id
    if not directory.exists():
        return
    for path in directory.glob("*"):
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass
    try:
        directory.rmdir()
    except OSError:
        pass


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
    if not declared_mime_compatible(suffix, file.content_type):
        return _error(415, "MIME_MISMATCH", "客户端声明的 MIME 与扩展名不匹配")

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

        detected = detect_mime(Path(tmp_name), suffix)
        if detected is None:
            return _error(
                415,
                "MIME_MISMATCH",
                "文件内容与扩展名不匹配，或不是受支持的文本/PDF/DOCX",
            )

        sha256 = digest.hexdigest()
        existing = find_by_sha(kb_id, sha256)
        if existing is not None:
            job = get_latest_job(existing["doc_id"])
            return JSONResponse(
                status_code=200,
                content=_payload(existing, job, dedupe=True),
            )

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
            "mime": detected,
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

        try:
            create_document_with_job(document, job, file_path)
        except Exception as exc:
            # 并发上传同一文件时，唯一索引会让其中一个事务失败；
            # 此时把已落盘的文件清掉，回退成“去重命中”。
            _remove_doc_dir(doc_id)
            existing = find_by_sha(kb_id, sha256)
            if existing is not None:
                return JSONResponse(
                    status_code=200,
                    content=_payload(existing, get_latest_job(existing["doc_id"]), dedupe=True),
                )
            raise exc

        enqueue_job(job_id)
        return JSONResponse(status_code=202, content=_payload(document, job))

    except OverflowError:
        return _error(
            413, "FILE_TOO_LARGE", f"文件超过上限（{settings.max_file_mb} MB）"
        )
    finally:
        try:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        except OSError:
            pass


def _doc_or_404(doc_id: str) -> dict[str, Any] | JSONResponse:
    init_db()
    document = get_document(doc_id)
    if document is None or document["deleted_at"]:
        return _error(404, "DOC_NOT_FOUND", "文档不存在或已删除")
    return document


def _list_item(document: dict[str, Any]) -> dict[str, Any]:
    return _payload(document, get_latest_job(document["doc_id"]))


@router.get("")
async def list_documents_api(
    kb_id: str | None = Query(None, max_length=64),
    status: str | None = Query(None, max_length=16),
    q: str | None = Query(None, max_length=100),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> JSONResponse:
    init_db()
    items, total = list_documents(kb_id=kb_id, status=status, q=q, limit=limit, offset=offset)
    return JSONResponse(
        status_code=200,
        content={
            "items": [_list_item(item) for item in items],
            "total": total,
            "limit": limit,
            "offset": offset,
        },
    )


@router.get("/{doc_id}")
async def get_document_api(doc_id: str) -> JSONResponse:
    document = _doc_or_404(doc_id)
    if isinstance(document, JSONResponse):
        return document
    job = get_latest_job(doc_id)
    payload = _payload(document, job)
    if job is not None:
        payload["job"] = {
            "job_id": job["job_id"],
            "stage": job["stage"],
            "progress": job["progress"],
            "status": job["status"],
            "attempts": job["attempts"],
            "error": (
                {"code": job["error_code"], "message": job["error_message"]}
                if job["error_code"]
                else None
            ),
        }
    return JSONResponse(status_code=200, content=payload)


@router.delete("/{doc_id}", status_code=202)
async def delete_document_api(doc_id: str) -> JSONResponse:
    document = _doc_or_404(doc_id)
    if isinstance(document, JSONResponse):
        return document

    deleted = soft_delete_document(doc_id)
    if deleted is None:
        return _error(404, "DOC_NOT_FOUND", "文档不存在或已删除")

    # 元数据先软删，文件/chunk/向量由 deleting 任务异步清理。
    job = create_job(doc_id, stage="deleting", status="queued")
    enqueue_job(job["job_id"])
    return JSONResponse(
        status_code=202,
        content={"doc_id": doc_id, "status": "deleted", "job_id": job["job_id"]},
    )


@router.post("/{doc_id}/reindex", status_code=202)
async def reindex_document_api(doc_id: str) -> JSONResponse:
    document = _doc_or_404(doc_id)
    if isinstance(document, JSONResponse):
        return document
    if not list(get_upload_settings().upload_dir.glob(f"{doc_id}/original.*")):
        return _error(404, "DOC_NOT_FOUND", "原文不存在，请重新上传")

    update_document(doc_id, status="queued", error_code=None, error_message=None)
    job = create_job(doc_id, stage="queued")
    enqueue_job(job["job_id"])
    return JSONResponse(
        status_code=202,
        content={"doc_id": doc_id, "status": "queued", "job_id": job["job_id"]},
    )


@router.get("/{doc_id}/content")
async def get_document_content(
    doc_id: str,
    around_line: int | None = Query(None, ge=1),
    page: int | None = Query(None, ge=1),
) -> JSONResponse:
    document = _doc_or_404(doc_id)
    if isinstance(document, JSONResponse):
        return document
    if document["status"] != "ready":
        return _error(409, "DOC_NOT_READY", "文档尚未完成入库，暂不能读取原文")

    settings = get_upload_settings()
    matches = list(settings.upload_dir.glob(f"{doc_id}/original.*"))
    if not matches:
        return _error(404, "DOC_NOT_FOUND", "原文已不存在")

    path = matches[0]
    suffix = path.suffix.lower()
    if page is not None:
        if suffix != ".pdf":
            return _error(400, "INVALID_PARAMS", "page 只对 PDF 有效")
        pages = extract_pdf_pages(path)
        if pages is None:
            return _error(409, "CONTENT_UNAVAILABLE", "PDF 解析器不可用，无法读取指定页")
        if page > len(pages):
            return _error(400, "INVALID_PARAMS", f"page 超出范围（共 {len(pages)} 页）")
        return JSONResponse(
            status_code=200,
            content={
                "doc_id": doc_id,
                "doc_name": document["doc_name"],
                "page_no": page,
                "total_pages": len(pages),
                "start_line": None,
                "end_line": None,
                "locator": {"type": "page", "page_no": page},
                "text": pages[page - 1],
            },
        )

    text = extract_text(path, suffix)
    if text is None:
        return _error(
            409,
            "CONTENT_UNAVAILABLE",
            "该格式的文本提取器尚未接入，请由成员四提供解析器",
        )
    lines = text.splitlines()
    total = len(lines)

    if around_line is None:
        start, end = 1, min(total, _MAX_WINDOW_LINES)
    else:
        start = max(1, around_line - _CONTEXT_LINES)
        end = min(total, around_line + _CONTEXT_LINES)
        if end - start + 1 > _MAX_WINDOW_LINES:
            end = start + _MAX_WINDOW_LINES - 1

    return JSONResponse(
        status_code=200,
        content={
            "doc_id": doc_id,
            "doc_name": document["doc_name"],
            "start_line": start,
            "end_line": end,
            "total_lines": total,
            "truncated": end < total,
            "locator": {"type": "line", "start_line": start, "end_line": end},
            "text": "\n".join(lines[start - 1 : end]),
        },
    )


@router.get("/{doc_id}/file")
async def get_document_file(doc_id: str) -> Response:
    document = _doc_or_404(doc_id)
    if isinstance(document, JSONResponse):
        return document
    if document["status"] != "ready":
        return _error(409, "DOC_NOT_READY", "文档尚未完成入库，暂不能预览原文件")

    settings = get_upload_settings()
    matches = list(settings.upload_dir.glob(f"{doc_id}/original.*"))
    if not matches:
        return _error(404, "DOC_NOT_FOUND", "原文已不存在")
    path = matches[0]
    if path.suffix.lower() != ".pdf" or document["mime"] != MIME_BY_SUFFIX[".pdf"]:
        return _error(415, "UNSUPPORTED_FILE_TYPE", "内嵌预览仅支持 PDF")

    filename = quote(document["doc_name"])
    return FileResponse(
        path,
        media_type=MIME_BY_SUFFIX[".pdf"],
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{filename}",
            "X-Content-Type-Options": "nosniff",
        },
    )
