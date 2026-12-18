from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from .. import db_factory as db
from ..auth.deps import current_user
from ..errors import error_body

router = APIRouter(
    prefix="/api/jobs",
    tags=["jobs"],
    dependencies=[Depends(current_user)],
)


def _payload(job: dict[str, Any]) -> dict[str, Any]:
    return {
        "job_id": job["job_id"],
        "doc_id": job["doc_id"],
        "status": job["status"],
        "stage": job["stage"],
        "progress": job["progress"],
        "attempts": job["attempts"],
        "error": (
            {"code": job["error_code"], "message": job["error_message"]}
            if job.get("error_code")
            else None
        ),
        "created_at": job["created_at"],
        "updated_at": job["updated_at"],
    }


@router.get("/{job_id}")
async def get_job_by_id(job_id: str) -> JSONResponse:
    db.init_db()
    job = db.get_job(job_id)
    if job is None:
        return JSONResponse(
            status_code=404,
            content=error_body("JOB_NOT_FOUND", "任务不存在"),
        )
    return JSONResponse(status_code=200, content=_payload(job))
