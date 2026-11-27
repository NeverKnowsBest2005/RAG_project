"""可插拔的文档入库适配层（M2-03）。

成员四的 `ingest_document` 未落地时，本模块提供文本类文档的本地兜底：
md/txt/html 以及依赖可用时的 docx/pdf 会被切成 chunk 并写入
`data/chunks/{doc_id}.json`，供后续检索模块替换/复用。

边界：
- 这里不做 embedding，也不写 Chroma；向量化/入库仍由成员四负责；
- PDF/DOCX 可选依赖缺失时抛 `PARSER_NOT_AVAILABLE`，任务明确失败，不伪装 ready；
- 返回值中的 `embedding_model` 是 `local-chunker`，提醒调用方当前没有向量。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Callable

from .config import REPO_ROOT, get_upload_settings
from .filetypes import extract_text

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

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


def _write_chunks(doc_id: str, chunks: list[dict[str, Any]]) -> Path:
    settings = get_upload_settings()
    chunks_dir = settings.data_dir / "chunks"
    chunks_dir.mkdir(parents=True, exist_ok=True)
    target = chunks_dir / f"{doc_id}.json"
    tmp = target.with_suffix(".json.part")
    tmp.write_text(
        json.dumps(chunks, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp, target)
    return target


def ingest_document(
    document: dict[str, Any],
    path: Path,
    report: Report | None = None,
) -> dict[str, Any]:
    """切分一篇文档并写入 chunk 文件；失败抛 IngestError。"""
    from retrieval.chunker import split_document

    suffix = path.suffix.lower()
    doc_name = str(document["doc_name"])
    version = int(document.get("version") or 1)

    if report:
        report("parsing", 10)
    text = extract_text(path, suffix)
    if text is None:
        raise IngestError(
            "PARSER_NOT_AVAILABLE",
            f"{suffix} 解析器尚未接入，请由成员四提供 parse/ingest 实现",
        )
    if not text.strip():
        raise IngestError("EMPTY_CONTENT", "文档没有可提取的文本")

    if report:
        report("chunking", 55)
    raw_chunks = split_document(doc_name, text, _relative(path))
    if not raw_chunks:
        raise IngestError("EMPTY_CONTENT", "文档切分后没有有效片段")

    chunks: list[dict[str, Any]] = []
    for index, chunk in enumerate(raw_chunks):
        body = str(chunk.get("text") or "")
        start_line = int(chunk.get("start_line") or 1)
        end_line = start_line + body.count("\n")
        chunks.append(
            {
                **chunk,
                "doc_id": document["doc_id"],
                "version": version,
                "chunk_index": index,
                "chunk_id": f"{document['doc_id']}::v{version}::c{index:04d}",
                "start_line": start_line,
                "end_line": end_line,
                "page_no": None,
                "locator": {
                    "type": "line",
                    "start_line": start_line,
                    "end_line": end_line,
                },
                "text": body,
            }
        )

    if report:
        report("embedding", 75)
    chunks_path = _write_chunks(str(document["doc_id"]), chunks)

    if report:
        report("indexing", 90)
    return {
        "chunk_count": len(chunks),
        "embedding_model": "local-chunker",
        "chunks_path": _relative(chunks_path),
    }
