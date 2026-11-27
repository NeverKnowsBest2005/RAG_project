from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..db import (
    delete_preference,
    get_memory_settings,
    init_db,
    list_preferences,
    set_memory_settings,
    upsert_preference,
)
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


@router.get("/{user_id}/memory-settings")
async def get_memory_settings_api(user_id: str) -> JSONResponse:
    init_db()
    return JSONResponse(status_code=200, content=get_memory_settings(user_id))


@router.put("/{user_id}/memory-settings")
async def put_memory_settings_api(
    user_id: str, body: MemorySettingsValue
) -> JSONResponse:
    init_db()
    return JSONResponse(
        status_code=200,
        content=set_memory_settings(
            user_id, inference_enabled=body.inference_enabled
        ),
    )


@router.get("/{user_id}/preferences")
async def get_preferences(user_id: str) -> JSONResponse:
    init_db()
    items = list_preferences(user_id)
    return JSONResponse(status_code=200, content={"items": items, "total": len(items)})


@router.put("/{user_id}/preferences/{key}")
async def put_preference(user_id: str, key: str, body: PreferenceValue) -> JSONResponse:
    init_db()
    if key not in PREFERENCE_KEYS:
        return _invalid(f"不支持的偏好 key，允许：{', '.join(sorted(PREFERENCE_KEYS))}")
    value = body.value.strip()
    if not value:
        return _invalid("偏好值不能为空")
    return JSONResponse(status_code=200, content=upsert_preference(user_id, key, value))


@router.delete("/{user_id}/preferences/{key}")
async def remove_preference(user_id: str, key: str) -> JSONResponse:
    init_db()
    if key not in PREFERENCE_KEYS:
        return _invalid(f"不支持的偏好 key，允许：{', '.join(sorted(PREFERENCE_KEYS))}")
    return JSONResponse(
        status_code=200,
        content={"key": key, "deleted": delete_preference(user_id, key)},
    )
