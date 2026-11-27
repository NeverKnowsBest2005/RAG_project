"""记忆服务接入 /api/chat 的回归测试。"""

from __future__ import annotations

import pytest

from app import db
from app.config import get_settings, get_upload_settings
from app.main import _finish_turn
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


def _new_session(client) -> str:
    return client.post("/api/sessions", json={"title": "memory"}).json()["session_id"]


def _prefs(client) -> dict[str, dict]:
    return {
        item["key"]: item
        for item in client.get("/api/users/demo-user/preferences").json()["items"]
    }


def test_inferred_preference_is_persisted_without_overwriting_explicit(client, v2_env) -> None:
    session_id = _new_session(client)

    first = client.post(
        "/api/chat",
        json={
            "question": "以后请用表格回答",
            "session_id": session_id,
            "stream": False,
        },
    )
    assert first.status_code == 200
    inferred = _prefs(client)["format"]
    assert inferred["value"] == "table"
    assert inferred["source"] == "inferred"
    assert inferred["confidence"] > 0

    # 显式设置优先；后续同样的自动推断不能把它改回 inferred。
    explicit = client.put(
        "/api/users/demo-user/preferences/format",
        json={"value": "bullet"},
    )
    assert explicit.status_code == 200
    second = client.post(
        "/api/chat",
        json={
            "question": "以后请始终用表格回答",
            "session_id": session_id,
            "stream": False,
        },
    )
    assert second.status_code == 200
    current = _prefs(client)["format"]
    assert current["value"] == "bullet"
    assert current["source"] == "explicit"


def test_memory_settings_can_disable_auto_inference(client, v2_env) -> None:
    session_id = _new_session(client)
    client.delete("/api/users/demo-user/preferences/format")

    off = client.put(
        "/api/users/demo-user/memory-settings",
        json={"inference_enabled": False},
    )
    assert off.status_code == 200
    assert off.json()["inference_enabled"] is False

    response = client.post(
        "/api/chat",
        json={
            "question": "以后请用表格回答",
            "session_id": session_id,
            "stream": False,
        },
    )
    assert response.status_code == 200
    assert "format" not in _prefs(client)

    on = client.put(
        "/api/users/demo-user/memory-settings",
        json={"inference_enabled": True},
    )
    assert on.json()["inference_enabled"] is True


def test_memory_event_reports_stored_summary(client, v2_env) -> None:
    session_id = _new_session(client)
    first = client.post(
        "/api/chat",
        json={"question": "员工年假有多少天？", "session_id": session_id, "stream": False},
    )
    assert first.status_code == 200
    messages = client.get(f"/api/sessions/{session_id}/messages").json()["items"]
    covered = messages[0]["message_id"]
    db.upsert_session_memory(
        session_id,
        summary="此前讨论了年假规则。",
        summary_tokens=8,
        summary_covered_message_id=covered,
        compressed=True,
        kept_turns=0,
    )

    with client.stream(
        "POST",
        "/api/chat",
        json={"question": "那年假可以分几次用？", "session_id": session_id, "stream": True},
    ) as response:
        body = "".join(response.iter_text())
    frames = parse_sse_frames(body)
    memory = next(data for event, data in frames if event == "memory")
    assert memory["compressed"] is True
    assert memory["summary_tokens"] == 8
    assert memory["applied_preferences"] == []


@pytest.mark.asyncio
async def test_finish_turn_compresses_long_history(client, v2_env) -> None:
    session_id = _new_session(client)
    history: list[dict[str, str]] = []
    for index in range(20):
        history.append(
            {
                "role": "user",
                "content": f"第 {index} 轮问题：" + "这是用于触发预算压缩的历史内容。" * 80,
                "message_id": f"u-{index}",
            }
        )
        history.append(
            {
                "role": "assistant",
                "content": "这是助手回答。" * 120,
                "message_id": f"m-{index}",
            }
        )

    await _finish_turn(
        memory={
            "user_id": "demo-user",
            "session_id": session_id,
            "history": history,
            "preferences": [],
            "inference_enabled": True,
        },
        session_id=session_id,
        question="继续",
        answer="继续回答。" * 80,
        assistant_message_id="m-last",
        user_message_id="u-last",
    )

    stored = db.get_session_memory(session_id)
    assert stored is not None
    assert stored["compressed"] is True
    assert stored["summary"]
    assert stored["summary_tokens"] > 0
