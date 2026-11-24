"""入库流水线：校验 → 解析 → 切块 → 向量化 → 写 Chroma → 更新状态。

执行顺序是刻意设计的，别随意调换
--------------------------------
```
解析 → 切块 → 向量化 → 落盘原文 → 删除旧向量 → 写入新向量 → ready
```

* **解析放在最前面**：坏文件在这一步就失败，此时磁盘上的旧版本原文和旧向量
  都还没动，索引不受污染（验收要求："坏文件不会污染已有索引"）。
* **向量化在落盘之前**：embedding 是最容易失败的一步（网络/额度/鉴权），
  失败时同样不破坏旧版本。
* **删除旧向量在写入之前**：同名重传后片段数量可能变少，不删就会残留
  "幽灵片段"，检索时引用的内容在新文件里已经不存在。
* 写入中途失败 → 把本次可能写了一半的向量删干净，状态记 `failed`，
  宁可暂时搜不到，也不让半成品进检索结果。
"""

from __future__ import annotations

import hashlib
import logging
import time
from typing import Any

from .chunker import Chunk, chunk_document
from .config import KBConfig, get_kb_config
from .embedding import describe_embedding, embed_in_batches, get_embedder
from .errors import KBCode, KBError
from .models import (
    DeleteResponse,
    DocStatus,
    DocumentRecord,
    KBStatsResponse,
    UploadResponse,
)
from .parser import parse_bytes
from .safety import (
    check_size,
    check_type_allowed,
    detect_type,
    doc_id_for,
    repo_relative,
    resolve_upload_path,
    sanitize_filename,
)
from .store import KBStore, now_iso
from .vectorstore import ChromaStore

logger = logging.getLogger(__name__)


class IngestPipeline:
    """一次请求内可复用的流水线。构造开销很小（向量库是懒加载的）。"""

    def __init__(self, cfg: KBConfig | None = None) -> None:
        self.cfg = cfg or get_kb_config()
        self.store = KBStore(self.cfg)
        self.vectors = ChromaStore(self.cfg)

    # ------------------------------------------------------------- 上传准备
    def prepare_upload(
        self,
        *,
        filename: str | None,
        data: bytes,
        overwrite: bool = False,
    ) -> tuple[DocumentRecord, bool]:
        """校验并把文档登记为 `pending`。返回 `(记录, 是否为重复上传)`。

        重复上传策略（三条，前端照此提示即可）：
        1. 同名 + 内容摘要一致 + 已 `ready` → 幂等返回，不重跑流水线；
        2. 同名 + 内容不同 + 已 `ready` → 需显式 `overwrite=true`，否则 409；
        3. 同名 + 之前是 `failed`/`pending` → 允许直接重试（没有可用索引需要保护）。
        """
        if not data:
            raise KBError(KBCode.KB_EMPTY_FILE, "文件内容为空")

        file_type = detect_type(filename or "")
        check_type_allowed(file_type, self.cfg)
        doc_name = sanitize_filename(filename)
        check_size(len(data), self.cfg)

        # 落盘路径在这里就校验一次：路径穿越在这一步就会被拒
        target = resolve_upload_path(self.cfg, doc_name)
        doc_id = doc_id_for(doc_name)
        digest = hashlib.sha256(data).hexdigest()

        existing = self.store.get_by_name(doc_name)
        version = 1
        created_at = now_iso()
        if existing is not None:
            version = existing.version + 1
            created_at = existing.created_at or created_at
            if existing.sha256 == digest and existing.status is DocStatus.READY:
                logger.info("重复上传且内容未变，直接复用：%s", doc_name)
                return existing, True
            if existing.status is DocStatus.READY and not overwrite:
                raise KBError(
                    KBCode.KB_DOCUMENT_EXISTS,
                    f"已存在同名且已入库的文档《{doc_name}》，如需替换请传 overwrite=true",
                )
            if existing.sha256 == digest:
                # 内容相同但上次失败了 → 重试，不递增版本
                version = existing.version

        summary = describe_embedding(self.cfg)
        record = DocumentRecord(
            doc_id=doc_id,
            doc_name=doc_name,
            file_type=file_type,
            size_bytes=len(data),
            sha256=digest,
            status=DocStatus.PENDING,
            chunk_count=0,
            error=None,
            source_path=repo_relative(target),
            collection=self.cfg.collection,
            embedding_provider=summary.provider,
            embedding_model=summary.model,
            embedding_dim=summary.dim,
            elapsed_ms=0,
            version=version,
            created_at=created_at,
            updated_at=now_iso(),
        )
        self.store.save_record(record)
        return record, False

    # --------------------------------------------------------------- 主流程
    def ingest(self, doc_id: str, data: bytes | None = None) -> DocumentRecord:
        """同步执行一次入库。**不抛异常**，失败体现在返回记录的状态里。"""
        record = self.store.get(doc_id)
        if record is None:
            raise KBError(KBCode.KB_DOCUMENT_NOT_FOUND, "文档不存在或已被删除")

        started = time.perf_counter()
        updated = self.store.update_record(doc_id, status=DocStatus.INDEXING, error=None)
        record = updated or record

        wrote_vectors = False
        try:
            payload = data if data is not None else self.store.read_file(record.doc_name)
            parsed = parse_bytes(payload, record.file_type)
            chunks = chunk_document(
                doc_id=record.doc_id,
                doc_name=record.doc_name,
                text=parsed.text,
                source_path=record.source_path,
                chunk_size=self.cfg.chunk_size,
                chunk_overlap=self.cfg.chunk_overlap,
                page_starts=parsed.page_starts,
                file_type=parsed.file_type,
            )
            if not chunks:
                raise KBError(KBCode.KB_PARSE_FAILED, "切分后没有可索引的有效片段")

            embedder = get_embedder(self.cfg)
            vectors = embed_in_batches(
                embedder, [chunk.text for chunk in chunks], self.cfg.embedding_batch
            )

            # 原文必须落盘后再让向量可见：citation 的 source_path 指向它
            self.store.write_file(record.doc_name, payload)

            self.vectors.delete_doc(record.doc_id)
            wrote_vectors = True
            written = self.vectors.upsert(chunks, vectors)

            dim = len(vectors[0]) if vectors else 0
            record = self.store.update_record(
                doc_id,
                status=DocStatus.READY,
                chunk_count=written,
                error=None,
                embedding_provider=embedder.provider,
                embedding_model=embedder.model,
                embedding_dim=dim,
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            ) or record
            logger.info(
                "入库完成 doc=%s chunks=%d provider=%s", record.doc_name, written, embedder.provider
            )
        except KBError as exc:
            if wrote_vectors:
                self.vectors.delete_doc(record.doc_id)
            logger.warning("入库失败 doc=%s code=%s message=%s", record.doc_name, exc.code.value, exc.message)
            record = self.store.update_record(
                doc_id,
                status=DocStatus.FAILED,
                chunk_count=0,
                error=exc.to_record(),
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            ) or record
        except Exception:  # noqa: BLE001 - 兜底：不能让后台线程静默死掉
            if wrote_vectors:
                self.vectors.delete_doc(record.doc_id)
            logger.exception("入库出现未预期异常 doc=%s", record.doc_name)
            record = self.store.update_record(
                doc_id,
                status=DocStatus.FAILED,
                chunk_count=0,
                error={
                    "code": KBCode.KB_PARSE_FAILED.value,
                    "message": "入库过程中出现未预期错误，请查看后端日志",
                },
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            ) or record

        return record

    # --------------------------------------------------------------- 对外动作
    def upload(
        self,
        *,
        filename: str | None,
        data: bytes,
        overwrite: bool = False,
        sync: bool = False,
    ) -> tuple[UploadResponse, DocumentRecord, bytes | None]:
        """上传入口。返回 `(响应体, 记录, 待入库字节)`。

        `sync=False` 时第三个元素非空，调用方把它交给后台任务；
        `sync=True` 时已经执行完毕，第三个元素是 None。
        """
        record, duplicate = self.prepare_upload(filename=filename, data=data, overwrite=overwrite)

        if duplicate:
            return (
                UploadResponse(
                    doc_id=record.doc_id,
                    doc_name=record.doc_name,
                    status=record.status,
                    duplicate=True,
                    chunk_count=record.chunk_count,
                    source_path=record.source_path,
                    message="内容与已有版本一致，已复用现有索引",
                ),
                record,
                None,
            )

        if sync:
            record = self.ingest(record.doc_id, data=data)
            return (
                self._to_response(record, duplicate=False),
                record,
                None,
            )

        return (
            UploadResponse(
                doc_id=record.doc_id,
                doc_name=record.doc_name,
                status=DocStatus.PENDING,
                duplicate=False,
                chunk_count=0,
                source_path=record.source_path,
                message="已接收，正在后台解析与向量化，请轮询状态",
            ),
            record,
            data,
        )

    def reindex(self, doc_id: str, *, sync: bool = False) -> tuple[DocumentRecord, bytes | None]:
        """用磁盘上的原文重建索引。文件丢了就没有可信数据源，直接 409。"""
        record = self.store.get(doc_id)
        if record is None:
            raise KBError(KBCode.KB_DOCUMENT_NOT_FOUND, "文档不存在或已被删除")
        payload = self.store.read_file(record.doc_name)

        if sync:
            return self.ingest(doc_id), None
        self.store.update_record(doc_id, status=DocStatus.PENDING, error=None)
        return self.store.get(doc_id) or record, payload

    def delete(self, doc_id: str, *, purge_file: bool = True) -> DeleteResponse:
        record = self.store.get(doc_id)
        if record is None:
            raise KBError(KBCode.KB_DOCUMENT_NOT_FOUND, "文档不存在或已被删除")

        deleted_chunks = self.vectors.delete_doc(doc_id)
        deleted_file = self.store.delete_file(record.doc_name) if purge_file else False
        self.store.delete_record(doc_id)
        logger.info("已删除文档 doc=%s chunks=%d", record.doc_name, deleted_chunks)
        return DeleteResponse(
            doc_id=record.doc_id,
            doc_name=record.doc_name,
            deleted_chunks=deleted_chunks,
            deleted_file=deleted_file,
        )

    # ------------------------------------------------------------------ 统计
    def stats(self) -> KBStatsResponse:
        summary = describe_embedding(self.cfg)
        counts = self.store.counts()
        chunks = self.vectors.count()
        ok, _reason = self.vectors.ready()
        return KBStatsResponse(
            collection=self.cfg.collection,
            embedding=summary.info(),
            documents=counts,
            chunks_in_store=max(0, chunks),
            data_dir=str(self.cfg.data_dir),
            vector_store="chroma" if ok else "unavailable",
        )

    # --------------------------------------------------------------- 内部工具
    @staticmethod
    def _to_response(record: DocumentRecord, *, duplicate: bool) -> UploadResponse:
        return UploadResponse(
            doc_id=record.doc_id,
            doc_name=record.doc_name,
            status=record.status,
            duplicate=duplicate,
            chunk_count=record.chunk_count,
            source_path=record.source_path,
            message="入库完成" if record.status is DocStatus.READY else (record.error.message if record.error else ""),
        )


def ingest_file_path(path: str, *, overwrite: bool = True) -> DocumentRecord:
    """给脚本用的便捷入口：把本地文件直接入库。"""
    from pathlib import Path

    pipeline = IngestPipeline()
    file_path = Path(path)
    data = file_path.read_bytes()
    record, duplicate = pipeline.prepare_upload(
        filename=file_path.name, data=data, overwrite=overwrite
    )
    if duplicate:
        return record
    return pipeline.ingest(record.doc_id, data=data)


def describe_pipeline(cfg: KBConfig | None = None) -> dict[str, Any]:
    """启动自检用的一行摘要。"""
    conf = cfg or get_kb_config()
    summary = describe_embedding(conf)
    return {
        "数据目录": str(conf.data_dir),
        "集合": conf.collection,
        "切块": f"{conf.chunk_size} 字 / 重叠 {conf.chunk_overlap} 字",
        "向量化": f"{summary.provider}:{summary.model}",
        "大小上限": f"{conf.max_file_mb} MB",
        "支持类型": ", ".join(conf.allowed_ext),
    }
