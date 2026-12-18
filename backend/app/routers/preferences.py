from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import db_factory as db
from ..auth.deps import AuthUser, current_user
from ..auth.errors import AUTH_FORBIDDEN, AuthError
from ..errors import error_body

router = APIRouter(prefix="/api/users", tags=["preferences"])

PREFERENCE_KEYS = {
    "answer_style",
    "format",
    "language",
    "detail_level",
    "department",
}
MAX_VALUE_LEN = 200


class PreferenceValue(BaseModel):
    value: str = Field(min_length=1, max_length=MAX_VALUE_LEN)


class MemorySettingsValue(BaseModel):
    inference_enabled: bool


def _invalid(message: str) -> JSONResponse:
    return JSONResponse(status_code=400, content=error_body("PREFERENCE_INVALID", message))


def _require_owner(user: AuthUser, user_id: str) -> None:
    if user.role != "admin" and user.user_id != user_id:
        raise AuthError(403, AUTH_FORBIDDEN, "无权访问其他用户的偏好设置")


@router.get("/{user_id}/memory-settings")
async def get_memory_settings_api(
    user_id: str, user: AuthUser = Depends(current_user)
) -> JSONResponse:
    _require_owner(user, user_id)
    db.init_db()
    return JSONResponse(status_code=200, content=db.get_memory_settings(user_id))


@router.put("/{user_id}/memory-settings")
async def put_memory_settings_api(
    user_id: str,
    body: MemorySettingsValue,
    user: AuthUser = Depends(current_user),
) -> JSONResponse:
    _require_owner(user, user_id)
    db.init_db()
    return JSONResponse(
        status_code=200,
        content=db.set_memory_settings(
            user_id, inference_enabled=body.inference_enabled
        ),
    )


@router.get("/{user_id}/preferences")
async def get_preferences(
    user_id: str, user: AuthUser = Depends(current_user)
) -> JSONResponse:
    _require_owner(user, user_id)
    db.init_db()
    items = db.list_preferences(user_id)
    return JSONResponse(status_code=200, content={"items": items, "total": len(items)})


@router.put("/{user_id}/preferences/{key}")
async def put_preference(
    user_id: str,
    key: str,
    body: PreferenceValue,
    user: AuthUser = Depends(current_user),
) -> JSONResponse:
    _require_owner(user, user_id)
    db.init_db()
    if key not in PREFERENCE_KEYS:
        return _invalid(f"不支持的偏好 key，允许：{', '.join(sorted(PREFERENCE_KEYS))}")
    value = body.value.strip()
    if not value:
        return _invalid("偏好值不能为空")
    return JSONResponse(status_code=200, content=db.upsert_preference(user_id, key, value))


@router.delete("/{user_id}/preferences/{key}")
async def remove_preference(
    user_id: str, key: str, user: AuthUser = Depends(current_user)
) -> JSONResponse:
    _require_owner(user, user_id)
    db.init_db()
    if key not in PREFERENCE_KEYS:
        return _invalid(f"不支持的偏好 key，允许：{', '.join(sorted(PREFERENCE_KEYS))}")
    return JSONResponse(
        status_code=200,
        content={"key": key, "deleted": db.delete_preference(user_id, key)},
    )
