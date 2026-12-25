from __future__ import annotations

import hashlib
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

from .. import db_factory as db
from ..auth.deps import AuthUser, current_user, require_role
from ..auth.errors import AUTH_FORBIDDEN, AuthError
from ..config import get_upload_settings
from ..object_store import StorageError, get_storage, original_key
from ..errors import error_body
from ..filetypes import (
    MIME_BY_SUFFIX,
    declared_mime_compatible,
    detect_mime,
    extract_pdf_pages,
    extract_text,
)
from ..jobs import enqueue_job

router = APIRouter(
    prefix="/api/documents",
    tags=["documents"],
    dependencies=[Depends(current_user)],
)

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
        "department": document.get("department") or "public",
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
    try:
        get_storage().delete_prefix(doc_id)
    except StorageError:  # 清理失败不能掩盖原始异常
        pass


@router.post(
    "",
    status_code=202,
    dependencies=[Depends(require_role("editor", "kb_admin"))],
)
async def upload_document(
    file: UploadFile = File(...),
    kb_id: str = Query("default", max_length=64),
    department: str | None = Form(None, max_length=32),
    user: AuthUser = Depends(current_user),
) -> JSONResponse:
    department = (department or "").strip() or (user.department or "public")
    if user.role not in ("admin", "kb_admin") and department != user.department:
        raise AuthError(403, AUTH_FORBIDDEN, "只能上传到本部门")
    settings = get_upload_settings()
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    db.init_db()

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
        existing = db.find_by_sha(kb_id, sha256)
        if existing is not None:
            job = db.get_latest_job(existing["doc_id"])
            return JSONResponse(
                status_code=200,
                content=_payload(existing, job, dedupe=True),
            )

        doc_id = f"doc_{uuid.uuid4().hex[:10].upper()}"
        job_id = f"job_{uuid.uuid4().hex[:10].upper()}"
        object_key = f"{doc_id}/original{suffix}"
        # 先落对象存储再写元数据：元数据一旦可见，原文就必须可取。
        try:
            get_storage().put_file(object_key, Path(tmp_name))
        except StorageError as exc:
            return _error(503, exc.code, exc.message)

        stamp = db.now_iso()
        document = {
            "doc_id": doc_id,
            "kb_id": kb_id,
            "department": department,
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
        # 逻辑路径而不是绝对路径：换 S3 后端后本机路径没有意义，
        # 迁移脚本按同一份 key 布局搬运即可。
        file_path = f"uploads/{object_key}"

        try:
            db.create_document_with_job(document, job, file_path)
        except Exception as exc:
            # 并发上传同一文件时，唯一索引会让其中一个事务失败；
            # 此时把已落盘的文件清掉，回退成“去重命中”。
            _remove_doc_dir(doc_id)
            existing = db.find_by_sha(kb_id, sha256)
            if existing is not None:
                return JSONResponse(
                    status_code=200,
                    content=_payload(existing, db.get_latest_job(existing["doc_id"]), dedupe=True),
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


def _can_see(user: AuthUser, document: dict[str, Any]) -> bool:
    if user.role in ("admin", "kb_admin"):
        return True
    return (document.get("department") or "public") in {
        user.department or "public",
        "public",
    }


def _doc_or_404(doc_id: str, user: AuthUser, *, read_only: bool = False) -> dict[str, Any] | JSONResponse:
    db.init_db()
    from ..sample_docs import resolve_document
    document = resolve_document(doc_id) if read_only else db.get_document(doc_id)
    if (
        document is None
        or document["deleted_at"]
        or not _can_see(user, document)
    ):
        # 跨部门一律 404，避免通过 403 枚举 doc_id（契约 §7.4）。
        return _error(404, "DOC_NOT_FOUND", "文档不存在或已删除")
    return document


def _list_item(document: dict[str, Any]) -> dict[str, Any]:
    return _payload(document, db.get_latest_job(document["doc_id"]))


@router.get("")
async def list_documents_api(
    kb_id: str | None = Query(None, max_length=64),
    status: str | None = Query(None, max_length=16),
    q: str | None = Query(None, max_length=100),
    department: str | None = Query(None, max_length=32),
    user: AuthUser = Depends(current_user),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> JSONResponse:
    db.init_db()
    if user.role in ("admin", "kb_admin"):
        departments = None
    else:
        departments = list(dict.fromkeys([user.department or "public", "public"]))
    items, total = db.list_documents(
        kb_id=kb_id,
        status=status,
        q=q,
        department=department,
        departments=departments,
        limit=limit,
        offset=offset,
    )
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
async def get_document_api(
    doc_id: str, user: AuthUser = Depends(current_user)
) -> JSONResponse:
    document = _doc_or_404(doc_id, user, read_only=True)
    if isinstance(document, JSONResponse):
        return document
    doc_id = document["doc_id"]
    job = db.get_latest_job(doc_id)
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


@router.delete(
    "/{doc_id}",
    status_code=202,
    dependencies=[Depends(require_role("editor", "kb_admin"))],
)
async def delete_document_api(
    doc_id: str, user: AuthUser = Depends(current_user)
) -> JSONResponse:
    document = _doc_or_404(doc_id, user)
    if isinstance(document, JSONResponse):
        return document

    deleted = db.soft_delete_document(doc_id)
    if deleted is None:
        return _error(404, "DOC_NOT_FOUND", "文档不存在或已删除")

    # 元数据先软删，文件/chunk/向量由 deleting 任务异步清理。
    job = db.create_job(doc_id, stage="deleting", status="queued")
    enqueue_job(job["job_id"])
    return JSONResponse(
        status_code=202,
        content={"doc_id": doc_id, "status": "deleted", "job_id": job["job_id"]},
    )


@router.post(
    "/{doc_id}/reindex",
    status_code=202,
    dependencies=[Depends(require_role("editor", "kb_admin"))],
)
async def reindex_document_api(
    doc_id: str, user: AuthUser = Depends(current_user)
) -> JSONResponse:
    document = _doc_or_404(doc_id, user)
    if isinstance(document, JSONResponse):
        return document
    if original_key(doc_id) is None:
        return _error(404, "DOC_NOT_FOUND", "原文不存在，请重新上传")

    db.update_document(doc_id, status="queued", error_code=None, error_message=None)
    job = db.create_job(doc_id, stage="queued")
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
    user: AuthUser = Depends(current_user),
) -> JSONResponse:
    document = _doc_or_404(doc_id, user, read_only=True)
    if isinstance(document, JSONResponse):
        return document
    doc_id = document["doc_id"]
    if document["status"] != "ready":
        return _error(409, "DOC_NOT_READY", "文档尚未完成入库，暂不能读取原文")

    key = original_key(doc_id)
    if key is None:
        return _error(404, "DOC_NOT_FOUND", "原文已不存在")

    path, is_temp = get_storage().materialize(key)
    try:
        return _render_content(doc_id, document, path, around_line, page)
    finally:
        if is_temp:
            path.unlink(missing_ok=True)


def _render_content(
    doc_id: str,
    document: dict[str, Any],
    path: Path,
    around_line: int | None,
    page: int | None,
) -> Response:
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
async def get_document_file(
    doc_id: str, user: AuthUser = Depends(current_user)
) -> Response:
    document = _doc_or_404(doc_id, user, read_only=True)
    if isinstance(document, JSONResponse):
        return document
    doc_id = document["doc_id"]
    if document["status"] != "ready":
        return _error(409, "DOC_NOT_READY", "文档尚未完成入库，暂不能预览原文件")

    key = original_key(doc_id)
    if key is None:
        return _error(404, "DOC_NOT_FOUND", "原文已不存在")
    if Path(key).suffix.lower() != ".pdf" or document["mime"] != MIME_BY_SUFFIX[".pdf"]:
        return _error(415, "UNSUPPORTED_FILE_TYPE", "内嵌预览仅支持 PDF")

    filename = quote(document["doc_name"])
    headers = {
        "Content-Disposition": f"inline; filename*=UTF-8''{filename}",
        "X-Content-Type-Options": "nosniff",
    }
    local = get_storage().local_path(key)
    if local is not None:
        return FileResponse(local, media_type=MIME_BY_SUFFIX[".pdf"], headers=headers)
    # S3 后端不暴露预签名 URL：鉴权必须留在 backend（契约 §7.4）。
    return StreamingResponse(
        get_storage().open_stream(key),
        media_type=MIME_BY_SUFFIX[".pdf"],
        headers=headers,
    )
