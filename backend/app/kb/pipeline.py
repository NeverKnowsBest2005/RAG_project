from __future__ import annotations

import hashlib
import logging
import time

from .chunker import chunk_document
from .config import KBConfig, get_kb_config
from .embedding import describe_embedding, embed_in_batches, get_embedder
from .errors import KBCode, KBError
from .models import DeleteResponse, DocStatus, DocumentRecord, KBStatsResponse, UploadResponse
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
    def __init__(self, cfg: KBConfig | None = None) -> None:
        self.cfg = cfg or get_kb_config()
        self.store = KBStore(self.cfg)
        self.vectors = ChromaStore(self.cfg)

    def prepare_upload(
        self, *, filename: str | None, data: bytes, overwrite: bool = False
    ) -> tuple[DocumentRecord, bool]:
        if not data:
            raise KBError(KBCode.KB_EMPTY_FILE, "文件内容为空")

        file_type = detect_type(filename or "")
        check_type_allowed(file_type, self.cfg)
        doc_name = sanitize_filename(filename)
        check_size(len(data), self.cfg)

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
                return existing, True
            if existing.status is DocStatus.READY and not overwrite:
                raise KBError(
                    KBCode.KB_DOCUMENT_EXISTS,
                    f"已存在同名文档《{doc_name}》，如需替换请传 overwrite=true",
                )
            if existing.sha256 == digest:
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

    def ingest(self, doc_id: str, data: bytes | None = None) -> DocumentRecord:
        record = self.store.get(doc_id)
        if record is None:
            raise KBError(KBCode.KB_DOCUMENT_NOT_FOUND, "文档不存在或已被删除")

        started = time.perf_counter()
        record = self.store.update_record(doc_id, status=DocStatus.INDEXING, error=None) or record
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

            self.store.write_file(record.doc_name, payload)
            self.vectors.delete_doc(record.doc_id)
            wrote_vectors = True
            written = self.vectors.upsert(chunks, vectors)

            record = self.store.update_record(
                doc_id,
                status=DocStatus.READY,
                chunk_count=written,
                error=None,
                embedding_provider=embedder.provider,
                embedding_model=embedder.model,
                embedding_dim=len(vectors[0]) if vectors else 0,
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            ) or record
        except KBError as exc:
            if wrote_vectors:
                self.vectors.delete_doc(record.doc_id)
            logger.warning("入库失败 doc=%s code=%s", record.doc_name, exc.code.value)
            record = self.store.update_record(
                doc_id,
                status=DocStatus.FAILED,
                chunk_count=0,
                error=exc.to_record(),
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            ) or record
        except Exception:  # noqa: BLE001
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

    def upload(
        self,
        *,
        filename: str | None,
        data: bytes,
        overwrite: bool = False,
        sync: bool = False,
    ) -> tuple[UploadResponse, DocumentRecord, bytes | None]:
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
            return self._to_response(record, duplicate=False), record, None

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
        return DeleteResponse(
            doc_id=record.doc_id,
            doc_name=record.doc_name,
            deleted_chunks=deleted_chunks,
            deleted_file=deleted_file,
        )

    def stats(self) -> KBStatsResponse:
        info = describe_embedding(self.cfg)
        chunks = self.vectors.count()
        ok, _reason = self.vectors.ready()
        return KBStatsResponse(
            collection=self.cfg.collection,
            embedding=info,
            documents=self.store.counts(),
            chunks_in_store=max(0, chunks),
            data_dir=str(self.cfg.data_dir),
            vector_store="chroma" if ok else "unavailable",
        )

    @staticmethod
    def _to_response(record: DocumentRecord, *, duplicate: bool) -> UploadResponse:
        return UploadResponse(
            doc_id=record.doc_id,
            doc_name=record.doc_name,
            status=record.status,
            duplicate=duplicate,
            chunk_count=record.chunk_count,
            source_path=record.source_path,
            message="入库完成"
            if record.status is DocStatus.READY
            else (record.error.message if record.error else ""),
        )
