from __future__ import annotations

import time

import pytest

from app.config import get_settings, get_upload_settings
from app.sse import parse_sse_frames


@pytest.fixture()
def v2_env(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("UPLOAD_MAX_MB", "1")
    get_settings.cache_clear()
    get_upload_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()
    get_upload_settings.cache_clear()


def _upload(
    client,
    name: str = "制度.md",
    content: bytes = b"# t\n\nline2\nline3",
    content_type: str = "text/markdown",
):
    return client.post(
        "/api/documents", files={"file": (name, content, content_type)}
    )


def _wait_status(client, doc_id: str, expected: tuple[str, ...] = ("ready",), timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = client.get(f"/api/documents/{doc_id}").json()
        if last["status"] in expected:
            return last
        time.sleep(0.05)
    raise AssertionError(f"document {doc_id} did not reach {expected}, last={last}")


def _wait_path_gone(path, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not path.exists():
            return True
        time.sleep(0.05)
    return not path.exists()


def test_upload_then_document_apis(client, v2_env) -> None:
    created = _upload(client)
    assert created.status_code == 202
    body = created.json()
    doc_id = body["doc_id"]
    assert body["status"] == "queued"
    assert body["job"]["stage"] == "queued"

    assert client.get("/api/documents").json()["total"] == 1
    assert client.get("/api/documents", params={"q": "制度"}).json()["total"] == 1

    detail = client.get(f"/api/documents/{doc_id}").json()
    assert detail["doc_name"] == "制度.md"
    assert detail["job"]["job_id"] == body["job"]["job_id"]

    ready = _wait_status(client, doc_id)
    assert ready["status"] == "ready"
    assert ready["chunk_count"] >= 1
    assert ready["error"] is None

    content = client.get(f"/api/documents/{doc_id}/content").json()
    assert content["start_line"] == 1
    assert "line2" in content["text"]

    around = client.get(f"/api/documents/{doc_id}/content", params={"around_line": 3}).json()
    assert around["start_line"] == 1 and around["end_line"] >= 3

    # 文本类文档只用于引用回查，不提供原文件内嵌预览。
    file_resp = client.get(f"/api/documents/{doc_id}/file")
    assert file_resp.status_code == 415
    assert file_resp.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"


def test_dedupe_returns_existing(client, v2_env) -> None:
    first = _upload(client)
    assert first.status_code == 202
    second = _upload(client)
    assert second.status_code == 200
    assert second.json()["doc_id"] == first.json()["doc_id"]
    assert second.json()["dedupe"] is True


def test_reject_bad_type_and_size(client, v2_env) -> None:
    assert _upload(client, "x.exe", b"MZ").status_code == 415
    big = _upload(client, "big.md", b"a" * (1024 * 1024 + 10))
    assert big.status_code == 413
    assert big.json()["error"]["code"] == "FILE_TOO_LARGE"


def test_reject_magic_and_declared_mime_mismatch(client, v2_env) -> None:
    # 扩展名是 .md，但内容是 PDF：不能只看 Content-Type。
    fake_md = _upload(client, "fake.md", b"%PDF-1.4\nnot a markdown")
    assert fake_md.status_code == 415
    assert fake_md.json()["error"]["code"] == "MIME_MISMATCH"

    # 扩展名是 .pdf，但客户端声明 text/html：声明与扩展名不匹配。
    fake_pdf = _upload(client, "fake.pdf", b"%PDF-1.4\n", content_type="text/html")
    assert fake_pdf.status_code == 415
    assert fake_pdf.json()["error"]["code"] == "MIME_MISMATCH"


def test_content_and_file_require_ready(client, v2_env) -> None:
    # 假 PDF 在成员四解析器接入前会以 PARSER_NOT_AVAILABLE 失败，始终不是 ready。
    created = _upload(client, "scan.pdf", b"%PDF-1.4\n%fake\n", content_type="application/pdf")
    assert created.status_code == 202
    doc_id = created.json()["doc_id"]

    content = client.get(f"/api/documents/{doc_id}/content")
    assert content.status_code == 409
    assert content.json()["error"]["code"] == "DOC_NOT_READY"

    file_resp = client.get(f"/api/documents/{doc_id}/file")
    assert file_resp.status_code == 409
    assert file_resp.json()["error"]["code"] == "DOC_NOT_READY"

    failed = _wait_status(client, doc_id, expected=("failed", "ready"))
    assert failed["status"] in {"failed", "ready"}


def test_delete_async_cleans_file(client, v2_env) -> None:
    doc_id = _upload(client).json()["doc_id"]
    _wait_status(client, doc_id)
    upload_dir = v2_env / "data" / "uploads" / doc_id
    assert upload_dir.exists()

    deleted = client.delete(f"/api/documents/{doc_id}")
    assert deleted.status_code == 202
    assert deleted.json()["status"] == "deleted"

    assert client.get("/api/documents").json()["total"] == 0
    assert client.get(f"/api/documents/{doc_id}").status_code == 404
    assert client.delete(f"/api/documents/{doc_id}").status_code == 404
    assert client.post(f"/api/documents/{doc_id}/reindex").status_code == 404
    assert _wait_path_gone(upload_dir), "异步删除任务应在后台清理上传目录"


def test_reindex_creates_job_and_requeues(client, v2_env) -> None:
    doc_id = _upload(client).json()["doc_id"]
    _wait_status(client, doc_id)

    response = client.post(f"/api/documents/{doc_id}/reindex")
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    job = client.get(f"/api/jobs/{job_id}")
    assert job.status_code == 200
    assert job.json()["doc_id"] == doc_id

    ready = _wait_status(client, doc_id)
    assert ready["status"] == "ready"
    assert ready["chunk_count"] >= 1


def test_job_not_found(client, v2_env) -> None:
    response = client.get("/api/jobs/job_NOPE")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "JOB_NOT_FOUND"


def test_sessions_crud(client, v2_env) -> None:
    created = client.post("/api/sessions", json={"title": "报销问题"})
    assert created.status_code == 201
    session_id = created.json()["session_id"]
    assert created.json()["user_id"] == "demo-user"

    listed = client.get("/api/sessions").json()
    assert listed["total"] == 1
    assert listed["items"][0]["message_count"] == 0

    renamed = client.patch(f"/api/sessions/{session_id}", json={"title": "差旅报销"})
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "差旅报销"

    messages = client.get(f"/api/sessions/{session_id}/messages").json()
    assert messages["total"] == 0

    assert client.delete(f"/api/sessions/{session_id}").status_code == 200
    assert client.get("/api/sessions").json()["total"] == 0
    assert client.get(f"/api/sessions/{session_id}/messages").status_code == 404


def test_session_isolation(client, v2_env) -> None:
    session_id = client.post("/api/sessions", json={"title": "a"}).json()["session_id"]
    other = client.get("/api/sessions", headers={"X-User-Id": "u_other"}).json()
    assert other["total"] == 0
    assert (
        client.get(
            f"/api/sessions/{session_id}/messages", headers={"X-User-Id": "u_other"}
        ).status_code
        == 404
    )


def test_preferences_crud(client, v2_env) -> None:
    put = client.put("/api/users/u_demo/preferences/answer_style", json={"value": "表格"})
    assert put.status_code == 200
    assert put.json()["value"] == "表格"

    items = client.get("/api/users/u_demo/preferences").json()
    assert items["total"] == 1
    assert items["items"][0]["key"] == "answer_style"

    bad = client.put("/api/users/u_demo/preferences/unknown_key", json={"value": "x"})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "PREFERENCE_INVALID"

    too_long = client.put(
        "/api/users/u_demo/preferences/format", json={"value": "x" * 201}
    )
    assert too_long.status_code == 400

    assert client.delete("/api/users/u_demo/preferences/answer_style").status_code == 200
    assert client.get("/api/users/u_demo/preferences").json()["total"] == 0


def test_health_reports_subsystems(client, v2_env) -> None:
    created = _upload(client)
    # 等后台入库跑完再结束用例：否则下一个用例切 APP_DATA_DIR 后，
    # 仍在运行的入库任务可能把 chunk 写进新用例的目录，导致检索用例偶发无引用。
    _wait_status(client, created.json()["doc_id"])
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["vector_store"] in {"chroma", "json", "unavailable"}
    assert body["mcp"] == "disabled"
    assert body["min_client_version"] == "2.1"
    assert body["documents"]["total"] == 1
    assert body["documents"]["processing"] >= 0


def test_chat_v2_sse_and_message_persistence(client, v2_env) -> None:
    session_id = client.post("/api/sessions", json={"title": "多轮"}).json()["session_id"]

    # 先走非流式，种下一轮历史，验证 session/message 落库。
    first = client.post(
        "/api/chat",
        json={"question": "员工年假有多少天？", "session_id": session_id, "stream": False},
    )
    assert first.status_code == 200
    assert first.json()["session_id"] == session_id
    assert first.json()["user_id"] == "demo-user"

    messages = client.get(f"/api/sessions/{session_id}/messages").json()
    assert messages["total"] == 2
    assert [item["role"] for item in messages["items"]] == ["user", "assistant"]
    assert messages["items"][1]["refs"]

    # 第二轮流式：start(2.0) → memory → ... → citation → token → done。
    with client.stream(
        "POST",
        "/api/chat",
        json={"question": "那差旅住宿标准呢？", "session_id": session_id, "stream": True},
    ) as response:
        assert response.status_code == 200
        text = "".join(response.iter_text())

    frames = parse_sse_frames(text)
    names = [event for event, _ in frames]
    data = dict(frames)
    assert names[0] == "start"
    assert data["start"]["contract_version"] == "3.0"
    assert data["start"]["session_id"] == session_id
    assert "memory" in names
    assert names[-1] == "done"
    assert data["done"]["session_id"] == session_id
    assert data["done"]["message_id"] == data["start"]["message_id"]
    if "citation" in names:
        assert names.index("citation") < names.index("token")

    messages = client.get(f"/api/sessions/{session_id}/messages").json()
    assert messages["total"] == 4
    assert messages["items"][-1]["role"] == "assistant"
    assert messages["items"][-1]["refs"]


def test_chat_rejects_session_of_another_user(client, v2_env) -> None:
    session_id = client.post("/api/sessions", json={"title": "mine"}).json()["session_id"]
    response = client.post(
        "/api/chat",
        json={
            "question": "你好",
            "session_id": session_id,
            "user_id": "u_other",
            "stream": False,
        },
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "SESSION_NOT_FOUND"
