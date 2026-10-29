"""非流式接口测试（v1.1：可选调试接口）。"""

from __future__ import annotations


def test_nonstream_returns_json(client):
    response = client.post("/api/chat", json={"question": "年假有几天？", "stream": False})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")

    body = response.json()
    assert isinstance(body["answer"], str) and body["answer"].strip()
    assert isinstance(body["refs"], list) and body["refs"]
    assert isinstance(body["refs"][0]["doc_name"], str)
    assert body["message_id"].startswith("m-")
    assert body["session_id"]


def test_nonstream_accepts_history(client):
    payload = {
        "question": "那病假呢？",
        "stream": False,
        "history": [
            {"role": "user", "content": "年假有几天？"},
            {"role": "assistant", "content": "5 天。"},
        ],
    }
    response = client.post("/api/chat", json=payload)

    assert response.status_code == 200
    assert response.json()["answer"]
