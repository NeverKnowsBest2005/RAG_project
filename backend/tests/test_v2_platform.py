from __future__ import annotations

import pytest

from app.config import get_settings, get_upload_settings


@pytest.fixture()
def v2_env(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("UPLOAD_MAX_MB", "1")
    get_settings.cache_clear()
    get_upload_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()
    get_upload_settings.cache_clear()


def _upload(client, name: str = "制度.md", content: bytes = b"# t\n\nline2\nline3"):
    return client.post(
        "/api/documents", files={"file": (name, content, "text/markdown")}
    )


def test_upload_then_document_apis(client, v2_env) -> None:
    created = _upload(client)
    assert created.status_code == 202
    body = created.json()
    doc_id = body["doc_id"]
    assert body["status"] == "queued"
    assert body["job"]["stage"] == "queued"

    assert client.get("/api/documents").json()["total"] == 1
    assert client.get("/api/documents", params={"q": "制度"}).json()["total"] == 1
    assert client.get("/api/documents", params={"status": "ready"}).json()["total"] == 0

    detail = client.get(f"/api/documents/{doc_id}").json()
    assert detail["doc_name"] == "制度.md"
    assert detail["job"]["job_id"] == body["job"]["job_id"]

    content = client.get(f"/api/documents/{doc_id}/content").json()
    assert content["start_line"] == 1
    assert "line2" in content["text"]

    around = client.get(f"/api/documents/{doc_id}/content", params={"around_line": 3}).json()
    assert around["start_line"] == 1 and around["end_line"] == 4

    file_resp = client.get(f"/api/documents/{doc_id}/file")
    assert file_resp.status_code == 200
    assert file_resp.headers["content-disposition"].startswith("inline;")
    assert file_resp.content == b"# t\n\nline2\nline3"


def test_dedupe_returns_existing(client, v2_env) -> None:
    first = _upload(client).json()
    second = _upload(client)
    assert second.status_code == 200
    assert second.json()["doc_id"] == first["doc_id"]


def test_reject_bad_type_and_size(client, v2_env) -> None:
    assert _upload(client, "x.exe", b"MZ").status_code == 415
    big = _upload(client, "big.md", b"a" * (1024 * 1024 + 10))
    assert big.status_code == 413
    assert big.json()["error"]["code"] == "FILE_TOO_LARGE"


def test_delete_hides_document(client, v2_env) -> None:
    doc_id = _upload(client).json()["doc_id"]
    deleted = client.delete(f"/api/documents/{doc_id}")
    assert deleted.status_code == 202
    assert deleted.json()["status"] == "deleted"

    assert client.get("/api/documents").json()["total"] == 0
    assert client.get(f"/api/documents/{doc_id}").status_code == 404
    assert client.delete(f"/api/documents/{doc_id}").status_code == 404
    assert client.post(f"/api/documents/{doc_id}/reindex").status_code == 404


def test_reindex_creates_job(client, v2_env) -> None:
    doc_id = _upload(client).json()["doc_id"]
    response = client.post(f"/api/documents/{doc_id}/reindex")
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    job = client.get(f"/api/jobs/{job_id}")
    assert job.status_code == 200
    assert job.json()["stage"] == "queued"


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
    _upload(client)
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["vector_store"] == "disabled"
    assert body["mcp"] == "disabled"
    assert body["documents"]["total"] == 1
    assert body["documents"]["processing"] == 1
