"""流式接口测试（v1.1）：事件顺序、增量、引用结构、start 载荷。"""

from __future__ import annotations

from app.sse import parse_sse_frames


def _collect_stream(client, payload: dict) -> list[tuple[str, object]]:
    with client.stream("POST", "/api/chat", json=payload) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        text = "".join(response.iter_text())
    return parse_sse_frames(text)


def test_stream_event_order(client):
    """start 必须第一、done 必须最后、citation 在第一个 token 之前、token 至少 1 个。"""
    frames = _collect_stream(client, {"question": "员工年假有多少天？", "stream": True})
    events = [event for event, _ in frames]

    assert events[0] == "start"
    assert "token" in events
    assert events[-1] == "done"
    assert events.count("done") == 1
    if "citation" in events:
        assert events.index("citation") < events.index("token")


def test_start_payload(client):
    frames = _collect_stream(
        client,
        {"question": "你好", "session_id": "s-20261028-001"},
    )
    start = frames[0][1]
    assert start["session_id"] == "s-20261028-001"
    assert start["message_id"].startswith("m-")
    assert start["contract_version"] == "2.0"
    assert start["user_id"] == "demo-user"


def test_conversation_id_alias_still_works(client):
    """v1.0 之前的 conversation_id 作为弃用别名保留，start 里回显为 session_id。"""
    frames = _collect_stream(
        client,
        {"question": "你好", "conversation_id": "conv-test-1"},
    )
    assert frames[0][1]["session_id"] == "conv-test-1"


def test_stream_answer_is_incremental(client):
    frames = _collect_stream(client, {"question": "员工年假有多少天？"})
    deltas = [data["delta"] for event, data in frames if event == "token"]

    assert len(deltas) > 1, "应当分多帧产出，而不是一次性返回"
    merged = "".join(deltas)
    assert "年假" in merged


def test_stream_citation_shape(client):
    """citation 载荷是 {"refs": [...]}，且每条 ref 字段齐全（v1.1 硬性要求）。"""
    frames = _collect_stream(client, {"question": "员工年假有多少天？"})
    citation = next(data for event, data in frames if event == "citation")
    refs = citation["refs"]

    assert isinstance(refs, list) and refs
    required = {
        "ref_id",
        "chunk_id",
        "doc_name",
        "chunk_index",
        "score",
        "source_path",
        "start_line",
        "text",
    }
    assert {ref["ref_id"] for ref in refs} == set(range(1, len(refs) + 1))
    for ref in refs:
        assert required <= set(ref)
        assert isinstance(ref["chunk_id"], str)
        assert isinstance(ref["chunk_index"], int)
        assert isinstance(ref["source_path"], str) and ref["source_path"]
        assert isinstance(ref["start_line"], int) and ref["start_line"] >= 1


def test_done_is_last_and_has_finish_reason(client):
    frames = _collect_stream(client, {"question": "你好"})
    done = frames[-1][1]
    assert done["finish_reason"] == "stop"
