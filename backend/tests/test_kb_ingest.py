from __future__ import annotations

import io
import zipfile

import pytest

from app.kb.chunker import chunk_document, split_front_matter
from app.kb.config import reset_kb_config
from app.kb.errors import KBCode, KBError
from app.kb.parser import parse_bytes
from app.kb.safety import doc_id_for, sanitize_filename

SAMPLE_MD = """---
doc_id: HR-001
status: active
department: 人力资源部
---

# 年假制度

员工累计工作满 1 年不满 10 年的，享有带薪年假 5 个工作日。

员工累计工作满 10 年不满 20 年的，享有带薪年假 10 个工作日。
累计工作满 20 年的，享有带薪年假 15 个工作日。
"""


def _make_docx(paragraphs: list[str]) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs)
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../../etc/passwd", "passwd"),
        ("..\\..\\backend\\.env", "env"),
        ("C:\\Users\\x\\制度.md", "制度.md"),
        ("  a/b/差旅报销.txt  ", "差旅报销.txt"),
        ("con.md", "_con.md"),
        ('bad<>:"|?*.md', "bad_______.md"),
    ],
)
def test_sanitize_filename(raw: str, expected: str) -> None:
    assert sanitize_filename(raw) == expected


def test_sanitize_filename_rejects_empty() -> None:
    for bad in ("", "   ", "..."):
        with pytest.raises(KBError):
            sanitize_filename(bad)


def test_doc_id_stable() -> None:
    assert doc_id_for("制度.md") == doc_id_for("制度.md")
    assert doc_id_for("Policy.md") == doc_id_for("policy.md")
    assert doc_id_for("a.md") != doc_id_for("b.md")


def test_parse_gbk() -> None:
    parsed = parse_bytes("年假五天。".encode("gb18030"), "txt")
    assert "年假五天" in parsed.text


def test_parse_docx() -> None:
    parsed = parse_bytes(_make_docx(["第一条 目的", "第二条 范围"]), "docx")
    assert parsed.text.startswith("第一条 目的")
    assert "第二条 范围" in parsed.text


def test_parse_broken_docx() -> None:
    with pytest.raises(KBError) as excinfo:
        parse_bytes(b"not a real zip", "docx")
    assert excinfo.value.code is KBCode.KB_PARSE_FAILED


def test_chunker_deterministic_and_line_accurate() -> None:
    kwargs = dict(
        doc_id="d-test",
        doc_name="制度.md",
        source_path="data/kb/uploads/制度.md",
        chunk_size=120,
        chunk_overlap=24,
        file_type="md",
    )
    first = chunk_document(text=SAMPLE_MD, **kwargs)
    second = chunk_document(text=SAMPLE_MD, **kwargs)

    assert first
    assert [chunk.chunk_id for chunk in first] == [chunk.chunk_id for chunk in second]
    assert [chunk.text for chunk in first] == [chunk.text for chunk in second]
    assert all(chunk.chunk_id.startswith("制度.md::c") for chunk in first)
    assert [chunk.chunk_index for chunk in first] == list(range(len(first)))

    lines = SAMPLE_MD.split("\n")
    for chunk in first:
        span = "\n".join(lines[chunk.start_line - 1 : chunk.end_line])
        assert chunk.text in span
        assert len(chunk.text) <= 120
        assert chunk.status == "active"


def test_chunker_skips_front_matter() -> None:
    text = "---\nstatus: deprecated\n---\n\n旧版年假为 3 天。\n"
    status, offset = split_front_matter(text)
    assert status == "deprecated"
    assert offset > 0

    chunks = chunk_document(
        doc_id="d-old",
        doc_name="旧制度.md",
        text=text,
        source_path="data/kb/uploads/旧制度.md",
        chunk_size=100,
        chunk_overlap=10,
    )
    assert chunks
    assert all("status: deprecated" not in chunk.text for chunk in chunks)
    assert all(chunk.status == "deprecated" for chunk in chunks)


@pytest.fixture()
def kb_env(tmp_path, monkeypatch):
    monkeypatch.setenv("KB_DATA_DIR", str(tmp_path / "kb"))
    monkeypatch.setenv("KB_EMBEDDING_PROVIDER", "hash")
    monkeypatch.setenv("KB_COLLECTION", "kb_chunks_test")
    monkeypatch.setenv("KB_HASH_DIM", "256")
    monkeypatch.setenv("KB_CHUNK_SIZE", "160")
    monkeypatch.setenv("KB_CHUNK_OVERLAP", "40")
    reset_kb_config()
    yield tmp_path
    reset_kb_config()


def _upload(client, name: str, content: bytes, **params):
    return client.post(
        "/api/kb/documents",
        files={"file": (name, content, "application/octet-stream")},
        params={"sync": "true", **params},
    )


def test_upload_ready_and_listed(client, kb_env) -> None:
    response = _upload(client, "年假制度.md", SAMPLE_MD.encode("utf-8"))
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "ready"
    assert body["chunk_count"] > 0
    assert body["duplicate"] is False

    listed = client.get("/api/kb/documents").json()
    assert listed["total"] == 1
    assert listed["counts"]["ready"] == 1
    item = listed["items"][0]
    assert item["doc_name"] == "年假制度.md"
    assert item["source_path"].endswith("uploads/年假制度.md")
    assert item["embedding_provider"] == "hash"

    stats = client.get("/api/kb/stats").json()
    assert stats["vector_store"] == "chroma"
    assert stats["chunks_in_store"] == body["chunk_count"]
    assert stats["embedding"]["dim"] == 256


def test_duplicate_upload(client, kb_env) -> None:
    content = "# 差旅\n\n住宿标准 300 元。".encode("utf-8")
    first = _upload(client, "差旅.md", content).json()
    second = _upload(client, "差旅.md", content).json()
    assert second["duplicate"] is True
    assert second["doc_id"] == first["doc_id"]
    assert second["chunk_count"] == first["chunk_count"]


def test_same_name_requires_overwrite(client, kb_env) -> None:
    _upload(client, "制度.md", b"v1 content about annual leave.")
    conflict = _upload(client, "制度.md", b"v2 content changed entirely.")
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "KB_DOCUMENT_EXISTS"

    replaced = _upload(client, "制度.md", b"v2 content changed entirely.", overwrite="true")
    assert replaced.status_code == 202
    assert replaced.json()["status"] == "ready"
    detail = client.get(f"/api/kb/documents/{replaced.json()['doc_id']}").json()
    assert detail["version"] == 2


def test_reject_unsupported_type(client, kb_env) -> None:
    response = _upload(client, "恶意.exe", b"MZ....")
    assert response.status_code == 415
    assert response.json()["error"]["code"] == "KB_UNSUPPORTED_TYPE"


def test_reject_empty_and_oversized(client, kb_env, monkeypatch) -> None:
    empty = _upload(client, "空.md", b"")
    assert empty.status_code == 400
    assert empty.json()["error"]["code"] == "KB_EMPTY_FILE"

    monkeypatch.setenv("KB_MAX_FILE_MB", "1")
    reset_kb_config()
    big = _upload(client, "大.md", b"a" * (1024 * 1024 + 10))
    assert big.status_code == 413
    assert big.json()["error"]["code"] == "KB_FILE_TOO_LARGE"


def test_path_traversal(client, kb_env) -> None:
    response = _upload(client, "../../evil.md", b"# evil\n\nsome text")
    assert response.status_code == 202
    record = client.get(f"/api/kb/documents/{response.json()['doc_id']}").json()
    assert record["doc_name"] == "evil.md"

    upload_dir = (kb_env / "kb" / "uploads").resolve()
    assert not (kb_env.parent / "evil.md").exists()
    assert (upload_dir / "evil.md").is_file()


def test_broken_file_keeps_index_clean(client, kb_env) -> None:
    good = _upload(client, "好文档.md", SAMPLE_MD.encode("utf-8")).json()
    chunks_before = client.get("/api/kb/stats").json()["chunks_in_store"]

    broken = _upload(client, "坏文档.docx", b"this is not a zip at all")
    assert broken.status_code == 202
    detail = client.get(f"/api/kb/documents/{broken.json()['doc_id']}").json()
    assert detail["status"] == "failed"
    assert detail["error"]["code"] == "KB_PARSE_FAILED"
    assert detail["chunk_count"] == 0

    assert client.get("/api/kb/stats").json()["chunks_in_store"] == chunks_before
    assert client.get(f"/api/kb/documents/{good['doc_id']}").json()["status"] == "ready"


def test_reindex_and_delete(client, kb_env) -> None:
    uploaded = _upload(client, "考勤.md", "# 考勤\n\n每天 9 点上班。".encode("utf-8")).json()
    doc_id = uploaded["doc_id"]

    reindexed = client.post(f"/api/kb/documents/{doc_id}/reindex", params={"sync": "true"})
    assert reindexed.status_code == 202
    assert reindexed.json()["status"] == "ready"

    deleted = client.delete(f"/api/kb/documents/{doc_id}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted_chunks"] > 0
    assert client.get(f"/api/kb/documents/{doc_id}").status_code == 404

    again = client.post(f"/api/kb/documents/{doc_id}/reindex", params={"sync": "true"})
    assert again.status_code == 404
    assert again.json()["error"]["code"] == "KB_DOCUMENT_NOT_FOUND"


def test_upload_async(client, kb_env) -> None:
    response = client.post(
        "/api/kb/documents",
        files={"file": ("异步.md", b"# async\n\ncontent for background ingest.", "text/markdown")},
    )
    assert response.status_code == 202
    body = response.json()
    assert body["status"] in {"pending", "indexing", "ready"}
    detail = client.get(f"/api/kb/documents/{body['doc_id']}")
    assert detail.status_code == 200
