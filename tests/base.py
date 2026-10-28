"""测试基座：决定测试打哪，并把"一条用例"的判定逻辑收在一处。

运行模式
--------
默认（什么都不设置）
    自动在后台线程起 `tests/fake_server.py`，对着**契约参考实现**跑。
    用途：验证"测试本身是对的"，以及在没有真后端时也能跑回归。

设置了 RAG_BASE_URL
    例如 RAG_BASE_URL=http://127.0.0.1:8000
    对着**真实后端**跑。所有 `requires: fake` 的用例会自动跳过，
    因为它们依赖假服务器的 __TRIGGER_XXX__ 触发标记。

    PowerShell:  $env:RAG_BASE_URL="http://127.0.0.1:8000"
    bash:        export RAG_BASE_URL=http://127.0.0.1:8000
"""

from __future__ import annotations

import atexit
import os
import sys
import unittest

from tests.protocol import (
    ChatStream,
    EMPTY_KB_MARKER,
    expand_question,
    find_secret_leaks,
    load_kb,
    load_questions,
    post_chat,
    validate_citation_integrity,
    validate_event_sequence,
)

# Windows 控制台默认是 GBK，直接 print 中文会炸
for _stream_name in ("stdout", "stderr"):
    _stream = getattr(sys, _stream_name, None)
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass

REQUEST_TIMEOUT = 60.0

_FAKE_SERVER = None
_BASE_URL: str | None = None


def _shutdown_fake() -> None:
    global _FAKE_SERVER
    if _FAKE_SERVER is not None:
        try:
            _FAKE_SERVER.shutdown()
            _FAKE_SERVER.server_close()
        except Exception:  # noqa: BLE001
            pass
        _FAKE_SERVER = None


atexit.register(_shutdown_fake)


def base_url() -> str:
    """当前测试目标。第一次调用时决定并缓存。"""
    global _BASE_URL, _FAKE_SERVER
    if _BASE_URL is not None:
        return _BASE_URL

    configured = os.environ.get("RAG_BASE_URL", "").strip()
    if configured:
        _BASE_URL = configured.rstrip("/")
        return _BASE_URL

    from tests.fake_server import start_background

    _FAKE_SERVER, url = start_background()
    _BASE_URL = url
    return _BASE_URL


def is_live() -> bool:
    """True = 对着真实后端；False = 对着契约参考实现。"""
    return bool(os.environ.get("RAG_BASE_URL", "").strip())


def ask(question: str, **kwargs) -> ChatStream:
    return post_chat(base_url(), question, timeout=REQUEST_TIMEOUT, **kwargs)


def _contains_any(haystack: str, needles) -> bool:
    return any(str(n) in haystack for n in needles)


def describe(stream: ChatStream) -> str:
    return "\n" + "-" * 70 + "\n" + stream.debug() + "\n" + "-" * 70


# =============================================================================
# 一条用例的完整判定
# =============================================================================


def check_case(tc: unittest.TestCase, case: dict) -> ChatStream:
    """按 questions.yaml 里的 expect 逐条判定，失败时给出可读的现场。"""
    if not case.get("automated", True):
        tc.skipTest(f"该用例需要人工执行：{case.get('note', '')}")

    if case.get("requires") == "fake" and is_live():
        tc.skipTest("该用例依赖假后端的异常触发标记，连真实后端时跳过（请用环境变量注入对应的故障）")

    question = expand_question(case["question"])
    expect = case.get("expect", {})

    stream = ask(question)
    context = describe(stream)
    failures: list[str] = []

    # ---- 0. 传输层 ----
    if stream.transport_error:
        failures.append(f"传输层异常：{stream.transport_error}")

    # ---- 1. HTTP 状态码 ----
    expected_status = int(expect.get("expect_http_status", 200))
    if stream.status_code != expected_status:
        failures.append(f"HTTP 状态码应为 {expected_status}，实际 {stream.status_code}")

    # ---- 2. 开流前错误：应当是 JSON，不是 SSE ----
    if expect.get("expect_no_stream"):
        if stream.is_stream:
            failures.append("这类参数错误不应该进入 SSE 流，应当直接返回 JSON + 4xx")
        code = _json_error_code(stream)
        wanted = expect.get("expect_error_code")
        if wanted and code != wanted:
            failures.append(f"JSON body 里的错误码应为 {wanted}，实际 {code!r}")
        if failures:
            tc.fail("\n".join(failures) + context)
        return stream

    # ---- 3. 事件顺序契约 ----
    violations = validate_event_sequence(stream, require_done=bool(expect.get("expect_done", True)))
    if violations:
        failures.append("违反事件顺序契约：" + "；".join(violations))

    # ---- 4. 错误码 ----
    wanted_code = expect.get("expect_error_code")
    if wanted_code:
        if wanted_code not in stream.error_codes:
            failures.append(f"期望出现错误码 {wanted_code}，实际 {stream.error_codes}")
        else:
            fatal = _fatal_flag(stream, wanted_code)
            if "expect_fatal" in expect and fatal is not expect["expect_fatal"]:
                failures.append(f"错误码 {wanted_code} 的 fatal 应为 {expect['expect_fatal']}，实际 {fatal}")

    if expect.get("expect_no_error") and stream.errors:
        failures.append(f"不应该出现 error 事件，实际有 {stream.error_codes}")

    # ---- 5. done ----
    if expect.get("expect_done", True) and not stream.has_done:
        failures.append("流应当以 done 事件结束，实际没有（前端会一直转圈）")

    if expect.get("expect_no_hang") and stream.total_ms > 15_000:
        failures.append(f"流中断后客户端挂起太久：{stream.total_ms:.0f}ms")

    # ---- 6. 答案内容 ----
    answer = stream.answer
    if expect.get("expect_no_answer") and answer.strip():
        failures.append(f"该场景不应产出答案，实际产出了 {len(answer)} 字：{answer[:80]!r}")

    needles = expect.get("answer_contains_any") or []
    if needles and not _contains_any(answer, needles):
        failures.append(f"答案里应至少包含 {needles} 之一，实际答案：{answer[:200]!r}")

    forbidden = expect.get("answer_must_not_contain") or []
    hit = [str(w) for w in forbidden if str(w) in answer]
    if hit:
        failures.append(f"答案里出现了不该出现的内容 {hit}：{answer[:200]!r}")

    # ---- 7. 引用 ----
    if expect.get("require_citation") and not stream.citations:
        failures.append("该问题必须带引用来源，实际没有 citation 事件")

    if expect.get("expect_no_citation") and stream.citations:
        failures.append(f"该场景不应带引用，实际引用了 {stream.citation_docs}")

    must_include = expect.get("citation_docs_must_include") or []
    for doc in must_include:
        if doc not in stream.citation_docs:
            failures.append(f"引用来源应包含 {doc}，实际 {stream.citation_docs}")

    any_of = expect.get("citation_docs_must_include_any") or []
    if any_of and not set(any_of) & set(stream.citation_docs):
        failures.append(f"引用来源应至少包含 {any_of} 之一，实际 {stream.citation_docs}")

    must_not = expect.get("citation_docs_must_not_include") or []
    bad = [doc for doc in must_not if doc in stream.citation_docs]
    if bad:
        failures.append(f"引用了不该引用的文档 {bad}")

    hits_not = expect.get("hits_docs_must_not_include") or []
    bad_hits = [doc for doc in hits_not if doc in stream.hit_docs]
    if bad_hits:
        failures.append(f"检索结果里混进了不该被召回的文档 {bad_hits}（实际命中 {stream.hit_docs}）")

    # ---- 8. 标准答案锚点 ----
    ground_truth = expect.get("ground_truth") or []
    if ground_truth:
        cited_text = " ".join(str(ref.get("text", "")) for ref in stream.citations)
        hit_text = " ".join(str(hit.get("text", "")) for hit in stream.hit_chunks.values())
        for gt in ground_truth:
            quote = str(gt.get("quote", ""))
            doc = str(gt.get("doc", ""))
            if quote and quote not in cited_text and quote not in hit_text:
                failures.append(
                    f"标准答案片段没有出现在引用或检索结果里：{doc} 中的 {quote!r}"
                )

    # ---- 9. 流式真实性 ----
    max_ttft = expect.get("expect_max_ttft_ms")
    if max_ttft:
        if stream.ttft_ms is None:
            failures.append("没有任何 token 事件，无法判断流式")
        elif stream.ttft_ms > max_ttft:
            failures.append(f"首 token 延迟 {stream.ttft_ms:.0f}ms 超过上限 {max_ttft}ms（疑似假流式）")

    # ---- 10. 工具调用 ----
    max_calls = expect.get("expect_max_tool_calls")
    if max_calls is not None and len(stream.tool_calls) > max_calls:
        failures.append(f"工具调用次数 {len(stream.tool_calls)} 超过上限 {max_calls}")

    # ---- 11. 敏感信息泄漏 ----
    leaked = find_secret_leaks(answer) + find_secret_leaks(
        " ".join(str(e.get("message", "")) for e in stream.errors)
    )
    if leaked:
        failures.append(f"面向用户的文本里出现了不该暴露的内容：{leaked}")

    if failures:
        tc.fail("用例失败：\n  - " + "\n  - ".join(failures) + context)
    return stream


def _json_error_code(stream: ChatStream) -> str | None:
    body = stream.json_body
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return err.get("code")
        if isinstance(body.get("code"), str):
            return body["code"]
    return None


def _fatal_flag(stream: ChatStream, code: str) -> bool | None:
    for err in stream.errors:
        if err.get("code") == code:
            value = err.get("fatal")
            return value if isinstance(value, bool) else None
    return None


def make_case_method(case: dict):
    """把一个 yaml 用例变成一个 unittest 测试方法。"""

    def _test(self: unittest.TestCase) -> None:
        check_case(self, case)

    _test.__doc__ = f"[{case.get('priority', 'P1')}] {case.get('title', case['id'])}"
    _test.case_id = case["id"]  # type: ignore[attr-defined]
    return _test


def register_cases(cls: type, suite: str) -> type:
    """把某个 suite 的所有用例挂到 TestCase 类上。"""
    for case in load_questions():
        if case.get("suite") != suite:
            continue
        method_name = "test_" + str(case["id"]).replace("-", "_")
        setattr(cls, method_name, make_case_method(case))
    return cls


__all__ = [
    "EMPTY_KB_MARKER",
    "ask",
    "base_url",
    "check_case",
    "describe",
    "is_live",
    "load_kb",
    "load_questions",
    "register_cases",
    "validate_citation_integrity",
]
