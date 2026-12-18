from __future__ import annotations

from dataclasses import replace

import httpx
import pytest

from backend.app import retrieval_client as rc
from backend.app.config import get_settings


def _remote_settings():
    return replace(
        get_settings(),
        retrieval_backend="http",
        retrieval_service_url="http://retrieval.test",
        retrieval_service_token="unit-token",
        retrieval_timeout_seconds=10.0,
        retrieval_retries=2,
    )


def test_search_retries_transient_failures_and_sends_token():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) < 3:
            return httpx.Response(503, json={"detail": "starting"})
        return httpx.Response(200, json={"hits": [], "total": 0, "mode": "hybrid", "took_ms": 1})

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as http_client:
        client = rc.RetrievalClient(
            "http://retrieval.test",
            "unit-token",
            timeout=10.0,
            retries=2,
            client=http_client,
            sleep=lambda _: None,
        )
        result = client.search("年假", top_k=3, kb_id="sample_kb", filters={"department": ["hr"]})
    assert len(calls) == 3
    assert str(calls[0].url) == "http://retrieval.test/search"
    assert calls[0].headers["X-Retrieval-Token"] == "unit-token"
    assert result["total"] == 0


def test_client_does_not_retry_401():
    calls = []

    def handler(request: httpx.Request):
        calls.append(1)
        return httpx.Response(
            401,
            json={"error": {"code": "RETRIEVAL_AUTH_REQUIRED", "message": "bad token"}},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = rc.RetrievalClient("http://retrieval.test", "bad", client=http_client, sleep=lambda _: None)
        with pytest.raises(rc.RetrievalServiceError) as exc_info:
            client.search("x")
    assert len(calls) == 1
    assert exc_info.value.code == "RETRIEVAL_AUTH_REQUIRED"
    assert exc_info.value.status_code == 401


def test_search_falls_back_to_local_and_marks_degraded(monkeypatch):
    cfg = _remote_settings()
    monkeypatch.setattr(rc, "get_settings", lambda: cfg)

    def boom(self, *args, **kwargs):
        raise rc.RetrievalServiceError("connection refused", code="RETRIEVAL_UNAVAILABLE")

    monkeypatch.setattr(rc.RetrievalClient, "search", boom)
    monkeypatch.setattr(rc, "_local_search", lambda q, k: {"hits": [{"chunk_id": "local"}], "total": 1})
    result = rc.search("年假", 5)
    assert result["hits"] == [{"chunk_id": "local"}]
    assert "connection refused" in result["degraded"]


def test_remote_disabled_when_backend_local_even_if_url_given():
    cfg = replace(_remote_settings(), retrieval_backend="local")
    assert rc.remote_enabled(cfg) is False
    assert rc.remote_enabled(replace(_remote_settings(), retrieval_service_url="")) is False
    assert rc.remote_enabled(_remote_settings()) is True


def test_wait_for_ingest_polls_to_terminal_state():
    class FakeClient:
        def __init__(self):
            self.responses = iter(
                [
                    {"job_id": "j1", "status": "queued", "stage": "queued", "progress": 0},
                    {"job_id": "j1", "status": "running", "stage": "embedding", "progress": 60},
                    {"job_id": "j1", "status": "succeeded", "stage": "ready", "progress": 100,
                     "chunk_count": 2},
                ]
            )

        def get_ingest_job(self, job_id):
            return next(self.responses)

    seen = []
    result = rc.wait_for_ingest(
        "j1",
        timeout=5,
        poll_interval=0.001,
        client=FakeClient(),
        progress_cb=lambda item: seen.append(item["stage"]),
    )
    assert result["status"] == "succeeded"
    assert seen == ["queued", "embedding", "ready"]
