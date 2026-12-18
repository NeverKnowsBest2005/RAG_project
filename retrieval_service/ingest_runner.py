"""检索服务内入库任务执行器（S3-03）。

把「解析 → 分块 → embedding → 写入 Chroma」的执行过程集中在检索服务进程内：
调用方（``jobs.JobManager``）只负责准备临时工作目录、维护任务状态和清理，
真正的入库步骤复用第二阶段的 ``ingestion.pipeline.ingest_document``。
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Callable

from ingestion.embedding import get_embedding_provider
from ingestion.pipeline import IngestResult, ingest_document

from .config import Settings

Progress = Callable[[str, int], None]


def run_ingest(
    settings: Settings,
    *,
    doc_id: str,
    doc_name: str,
    path: Path,
    version: int,
    source_path: str,
    kb_id: str,
    mime: str = "",
    data_dir: Path,
    department: str = "public",
    progress: Progress | None = None,
    ingest_fn: Callable[..., Any] | None = None,
) -> IngestResult:
    """在服务进程内执行一次入库；工作目录由调用方创建与清理。

    ``ingest_fn`` 默认是第二阶段的 ``ingest_document``，仅用于单元测试替换，
    生产路径不需要传。
    """
    provider = get_embedding_provider(
        settings.embedding_provider, dimension=settings.embedding_dim
    )
    target = ingest_fn or ingest_document
    return target(
        doc_id=doc_id,
        doc_name=doc_name,
        path=path,
        version=version,
        source_path=source_path,
        kb_id=kb_id,
        mime=mime,
        data_dir=data_dir,
        progress=progress,
        embedding_provider=provider,
        vector_backend="chroma",
        department=department,
    )


def cleanup_work_dir(path: Path | None) -> None:
    """删除本次任务的 /tmp 工作目录（失败也不向外抛）。"""
    if path is not None:
        shutil.rmtree(path, ignore_errors=True)


def describe_runner(settings: Settings) -> dict[str, Any]:
    """健康/诊断用：只暴露与执行器相关的非敏感配置。"""
    return {
        "embedding": settings.embedding_name,
        "chroma_mode": settings.chroma_mode,
        "work_dir": str(settings.work_dir),
        "max_ingest_workers": settings.max_ingest_workers,
    }
