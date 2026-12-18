"""参数校验与接口暴露测试（v1.1：参数错误 400 + 契约错误码；/health 必须存在）。"""

from __future__ import annotations

EMPTY_PAYLOADS = [
    {},
    {"question": ""},
    {"question": "   "},
]

TOO_LONG_PAYLOADS = [
    {"question": "x" * 2001},
]

INVALID_PARAM_PAYLOADS = [
    {"question": "你好", "stream": "not-a-bool"},
    {"question": "你好", "history": "not-a-list"},
    {"question": "你好", "history": [{"role": "robot", "content": "x"}]},
    {"question": "你好", "top_k": 0},
    {"question": "你好", "top_k": 21},
]


def _assert_error(client, payload, code: str) -> None:
    response = client.post("/api/chat", json=payload)
    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == code
    assert body["error"]["message"]


def test_empty_question_returns_400_empty_question(client):
    for payload in EMPTY_PAYLOADS:
        _assert_error(client, payload, "EMPTY_QUESTION")


def test_too_long_question_returns_400_question_too_long(client):
    for payload in TOO_LONG_PAYLOADS:
        _assert_error(client, payload, "QUESTION_TOO_LONG")


def test_other_invalid_params_return_400_invalid_params(client):
    for payload in INVALID_PARAM_PAYLOADS:
        _assert_error(client, payload, "INVALID_PARAMS")


def test_health_route(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["contract_version"] == "3.0"
    assert body["min_client_version"] == "2.1"
    assert isinstance(body["kb_loaded"], bool)
    assert isinstance(body["llm_reachable"], bool)


def test_docs_routes_are_closed(client):
    """框架自带的文档端点仍然关闭；只有 /health 是契约允许的额外 GET。"""
    for path in ("/", "/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404, f"{path} 不应被暴露"
