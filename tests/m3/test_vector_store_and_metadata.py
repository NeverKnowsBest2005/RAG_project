from __future__ import annotations

from unittest import mock

import pytest

from ingestion.embedding import HashEmbeddingProvider
from ingestion.pipeline import ingest_document
from retrieval.hybrid import _matches
from retrieval.vector_store import ChromaVectorStore, collection_name, get_vector_store
from retrieval_service.index import public_hit


class _FakeCollection:
    def __init__(self):
        self.last_query = None

    def count(self):
        return 3

    def query(self, **kwargs):
        self.last_query = kwargs
        return {
            "ids": [["d1::v1::c0001"]],
            "documents": [["年假为 5 个工作日"]],
            "metadatas": [[{"doc_id": "d1", "doc_name": "员工手册.md", "chunk_index": 0,
                            "department": "hr", "source_path": "x.md", "start_line": 1, "end_line": 1,
                            "locator": '{"type":"line","start_line":1,"end_line":1}'}]],
            "distances": [[0.2]],
        }


class _FakeHttpClient:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.name = None
        self._collection = _FakeCollection()

    def heartbeat(self):
        return 12345

    def get_or_create_collection(self, name, metadata=None):
        self.name = name
        return self._collection

    def get_version(self):
        return "1.0.0"  # Chroma HTTP API version, not pip package version

    def list_collections(self):
        return [self._collection]

    def close(self):
        return None


def test_server_mode_uses_http_client_and_keeps_collection_name():
    fake = _FakeHttpClient()
    with mock.patch("chromadb.HttpClient", return_value=fake) as http_client:
        store = ChromaVectorStore(
            "/unused/local/path",
            collection_name("kb", "hash-256"),
            dimension=256,
            mode="server",
            host="chroma.internal",
            port=8000,
            ssl=False,
        )
    assert store.mode == "server"
    assert store.collection_name == "kb-hash-256"
    assert fake.name == store.collection_name
    assert http_client.call_args.kwargs["host"] == "chroma.internal"
    # 服务端模式不应在本地创建目录
    assert not __import__("pathlib").Path("/unused/local/path").exists()


def test_query_translates_contract_filters_to_chroma_where():
    fake = _FakeHttpClient()
    with mock.patch("chromadb.HttpClient", return_value=fake):
        store = ChromaVectorStore("unused", "kb-hash-256", dimension=256, mode="server")
        hits = store.query(
            [0.1] * 256,
            filters={"kb_id": "k", "department": ["hr", "public"], "doc_ids": ["d1", "d2"]},
        )
    where = fake._collection.last_query["where"]
    assert where == {
        "$and": [
            {"kb_id": "k"},
            {"department": {"$in": ["hr", "public"]}},
            {"doc_id": {"$in": ["d1", "d2"]}},
        ]
    }
    assert hits[0]["chunk_id"] == "d1::v1::c0001"
    assert hits[0]["score"] == 0.8


def test_invalid_chroma_mode_is_rejected():
    with pytest.raises(ValueError, match="CHROMA_MODE"):
        ChromaVectorStore("unused", "x", dimension=8, mode="ftp")


def test_matches_filter_supports_doc_ids_alias_and_department_list():
    chunk = {"doc_id": "d1", "department": "hr", "kb_id": "k"}
    assert _matches(chunk, {"kb_id": "k", "department": ["hr", "public"], "doc_ids": ["d1", "d2"]})
    assert not _matches(chunk, {"doc_ids": ["d2"]})
    assert not _matches(chunk, {"department": ["finance"]})


def test_public_hit_maps_search_v2_result_to_contract_fields():
    raw = {
        "chunk_id": "d1::v1::c0002",
        "doc_id": "d1",
        "doc_name": "员工手册.md",
        "chunk_index": 2,
        "score": 0.8123,
        "source_path": "data/uploads/d1/original.md",
        "start_line": 17,
        "end_line": 22,
        "page_no": None,
        "locator": '{"type":"line","start_line":17,"end_line":22}',
        "text": "年假为 5 个工作日",
        "kb_id": "sample_kb",
    }
    hit = public_hit(raw)
    assert set(hit) == {
        "chunk_id", "doc_id", "doc_name", "chunk_index", "score", "source_path",
        "start_line", "end_line", "page_no", "locator", "text",
    }
    assert hit["doc_name"] == "员工手册.md"
    assert hit["chunk_index"] == 2
    assert hit["locator"] == {"type": "line", "start_line": 17, "end_line": 22}
    assert hit["score"] == 0.8123


class _CaptureStore:
    fallback_reason = ""

    def __init__(self):
        self.deleted = []
        self.records = []

    def delete_document(self, doc_id):
        self.deleted.append(doc_id)
        return 0

    def upsert(self, records):
        self.records = list(records)
        return len(records)

    def close(self):
        return None


def test_pipeline_writes_v3_metadata_when_given_department(tmp_path):
    source = tmp_path / "leave.md"
    source.write_text("---\ndoc_id: D-LEAVE\n---\n# 年假\n员工享有带薪年假 5 个工作日。\n", encoding="utf-8")
    store = _CaptureStore()
    with mock.patch("ingestion.pipeline.get_vector_store", return_value=store):
        result = ingest_document(
            doc_id="D-LEAVE",
            doc_name="leave.md",
            path=source,
            version=2,
            source_path="data/uploads/D-LEAVE/original.md",
            data_dir=tmp_path / "data",
            kb_id="kb1",
            embedding_provider=HashEmbeddingProvider(256),
            vector_backend="chroma",
            department="hr",
        )
    assert result.chunk_count >= 1 and result.vector_count == result.chunk_count
    assert result.embedding_model == "hash-256"
    assert result.collection == collection_name("kb", "hash-256")
    assert store.records
    metadata = store.records[0]["metadata"]
    assert metadata["department"] == "hr"
    assert metadata["source_path"] == "data/uploads/D-LEAVE/original.md"
    assert metadata["doc_id"] == "D-LEAVE"
    assert metadata["locator"].startswith("{")
