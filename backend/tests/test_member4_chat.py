from __future__ import annotations

import json
import sqlite3

from app.db import list_skill_loads
from app.sse import parse_sse_frames


def _collect(client, payload):
    with client.stream("POST", "/api/chat", json=payload) as response:
        assert response.status_code == 200
        text = "".join(response.iter_text())
    return parse_sse_frames(text)


def test_chat_emits_skill_and_records_skill_load(client):
    frames = _collect(
        client,
        {"question": "年假怎么算？", "stream": True},
    )
    names = [name for name, _ in frames]
    data = dict(frames)
    assert "skill" in names
    assert data["skill"]["name"] == "annual-leave"
    assert data["done"]["skill_used"] == "annual-leave"
    assert any(row["skill_name"] == "annual-leave" for row in list_skill_loads(50))


def test_chat_without_npc_id_keeps_legacy_behavior(client, monkeypatch, tmp_path):
    monkeypatch.setenv("NPC_DB_PATH", str(tmp_path / "npc.db"))
    monkeypatch.setenv("NPC_GAP_DIR", str(tmp_path / "gaps"))
    monkeypatch.setenv("TICKET_DB_PATH", str(tmp_path / "tickets.db"))
    monkeypatch.setenv("NPC_ENABLED", "true")
    frames = _collect(client, {"question": "你好", "stream": True})
    names = [name for name, _ in frames]
    data = dict(frames)
    assert "npc" not in names
    assert "npc_id" not in data["done"]


def test_npc_personas_api(client):
    response = client.get("/api/npc/personas")
    assert response.status_code == 200
    ids = {item["id"] for item in response.json()["items"]}
    assert {"general", "hr", "it", "finance", "admin"} <= ids


def test_chat_accepts_npc_and_writes_interaction(client, monkeypatch, tmp_path):
    db_path = tmp_path / "npc.db"
    monkeypatch.setenv("NPC_DB_PATH", str(db_path))
    monkeypatch.setenv("NPC_GAP_DIR", str(tmp_path / "gaps"))
    monkeypatch.setenv("TICKET_DB_PATH", str(tmp_path / "tickets.db"))
    monkeypatch.setenv("NPC_ENABLED", "true")

    frames = _collect(
        client,
        {"question": "财务报销要注意什么？", "stream": True, "npc_id": "finance"},
    )
    names = [name for name, _ in frames]
    data = dict(frames)
    assert "npc" in names
    assert data["npc"]["npc_id"] == "finance"
    assert data["done"]["npc_id"] == "finance"

    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT npc_id, resolved FROM npc_interactions ORDER BY id DESC LIMIT 1"
    ).fetchone()
    conn.close()
    assert row is not None
    assert row[0] == "finance"


def test_chat_can_disable_skill_auto(client):
    frames = _collect(
        client,
        {"question": "年假怎么算？", "stream": True, "skill_auto": False},
    )
    names = [name for name, _ in frames]
    assert "skill" not in names


def test_chat_can_disable_npc(client, monkeypatch):
    monkeypatch.setenv("NPC_ENABLED", "false")
    frames = _collect(
        client,
        {"question": "财务报销要注意什么？", "stream": True, "npc_id": "finance"},
    )
    names = [name for name, _ in frames]
    assert "npc" not in names


def test_chat_unknown_npc_returns_400(client, monkeypatch, tmp_path):
    monkeypatch.setenv("NPC_DB_PATH", str(tmp_path / "npc.db"))
    monkeypatch.setenv("NPC_ENABLED", "true")
    response = client.post(
        "/api/chat",
        json={"question": "你好", "stream": False, "npc_id": "missing"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "NPC_NOT_FOUND"
