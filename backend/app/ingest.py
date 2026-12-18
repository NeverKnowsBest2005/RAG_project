"""Backend adapter around the member-4 ingestion pipeline (M2-03/M4-05)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Callable

from .config import REPO_ROOT, get_upload_settings

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from ingestion.pipeline import IngestionError, ingest_document as run_pipeline  # noqa: E402

Report = Callable[[str, int], None]


class IngestError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


def _relative(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


def ingest_document(
    document: dict[str, Any],
    path: Path,
    report: Report | None = None,
) -> dict[str, Any]:
    """Parse, chunk, embed and upsert one uploaded document."""
    settings = get_upload_settings()
    try:
        result = run_pipeline(
            doc_id=str(document["doc_id"]),
            doc_name=str(document["doc_name"]),
            path=path,
            version=int(document.get("version") or 1),
            source_path=_relative(path),
            data_dir=settings.data_dir,
            kb_id=str(document.get("kb_id") or "default"),
            mime=str(document.get("mime") or ""),
            department=str(document.get("department") or "public"),
            progress=report,
        )
    except IngestionError as exc:
        raise IngestError(exc.code, exc.message, retryable=exc.retryable) from exc
    return result.to_dict()
