from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..db import (
    create_session,
    get_session,
    init_db,
    list_messages,
    list_sessions,
    rename_session,
    soft_delete_session,
)
from ..errors import error_body

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


class SessionCreate(BaseModel):
    title: str = Field(default="", max_length=100)


class SessionRename(BaseModel):
    title: str = Field(min_length=1, max_length=100)


def _session_payload(session: dict[str, Any], message_count: int = 0) -> dict[str, Any]:
    return {
        "session_id": session["session_id"],
        "user_id": session["user_id"],
        "title": session["title"],
        "status": session["status"],
        "message_count": message_count,
        "created_at": session["created_at"],
        "updated_at": session["updated_at"],
    }


def _owned(session_id: str, user_id: str) -> dict[str, Any] | None:
    session = get_session(session_id)
    if session is None or session["deleted_at"] or session["user_id"] != user_id:
        return None
    return session


@router.get("")
async def get_sessions(
    x_user_id: str = Header("demo-user", alias="X-User-Id"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> JSONResponse:
    init_db()
    items, total = list_sessions(x_user_id, limit=limit, offset=offset)
    return JSONResponse(
        status_code=200,
        content={
            "items": [
                _session_payload(item, int(item.get("message_count") or 0)) for item in items
            ],
            "total": total,
            "limit": limit,
            "offset": offset,
        },
    )


@router.post("", status_code=201)
async def create_new_session(
    body: SessionCreate | None = None,
    x_user_id: str = Header("demo-user", alias="X-User-Id"),
) -> JSONResponse:
    init_db()
    session = create_session(x_user_id, (body.title if body else "").strip())
    return JSONResponse(status_code=201, content=_session_payload(session))


@router.patch("/{session_id}")
async def rename_existing_session(
    session_id: str,
    body: SessionRename,
    x_user_id: str = Header("demo-user", alias="X-User-Id"),
) -> JSONResponse:
    init_db()
    if _owned(session_id, x_user_id) is None:
        return JSONResponse(
            status_code=404, content=error_body("SESSION_NOT_FOUND", "会话不存在")
        )
    session = rename_session(session_id, body.title.strip())
    if session is None:
        return JSONResponse(
            status_code=404, content=error_body("SESSION_NOT_FOUND", "会话不存在")
        )
    return JSONResponse(status_code=200, content=_session_payload(session))


@router.delete("/{session_id}")
async def delete_existing_session(
    session_id: str,
    x_user_id: str = Header("demo-user", alias="X-User-Id"),
) -> JSONResponse:
    init_db()
    if _owned(session_id, x_user_id) is None or not soft_delete_session(session_id):
        return JSONResponse(
            status_code=404, content=error_body("SESSION_NOT_FOUND", "会话不存在")
        )
    return JSONResponse(status_code=200, content={"session_id": session_id, "deleted": True})


@router.get("/{session_id}/messages")
async def get_session_messages(
    session_id: str,
    x_user_id: str = Header("demo-user", alias="X-User-Id"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> JSONResponse:
    init_db()
    if _owned(session_id, x_user_id) is None:
        return JSONResponse(
            status_code=404, content=error_body("SESSION_NOT_FOUND", "会话不存在")
        )
    items, total = list_messages(session_id, limit=limit, offset=offset)
    return JSONResponse(
        status_code=200,
        content={
            "session_id": session_id,
            "items": [
                {
                    "message_id": item["message_id"],
                    "role": item["role"],
                    "content": item["content"],
                    "refs": item.get("refs", []),
                    "created_at": item["created_at"],
                }
                for item in items
            ],
            "total": total,
            "limit": limit,
            "offset": offset,
        },
    )
