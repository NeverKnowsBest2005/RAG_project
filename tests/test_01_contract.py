"""第一层：离线契约自检（不需要任何后端在跑）。

这一层看起来"只是在测测试自己"，但它的价值最容易被低估：

* 用例集里写错一个字、把 ground truth 抄错、引用一个不存在的文档名，
  都会让后面所有 E2E 结果变成噪声。这一层把它们在 1 秒内挡掉。
* 它同时是 `docs/接口规范.md` 的回归测试 —— 谁改了错误码或事件名，
  这里会立刻红。
"""

from __future__ import annotations

import unittest

from tests.protocol import (
    ALL_ERROR_CODES,
    ChatStream,
    CONTRACT_VERSION,
    EMPTY_KB_MARKER,
    ERROR_HTTP_STATUS,
    EVENT_TYPES,
    Event,
    QUESTION_MAX_LEN,
    _decode_data,
    expand_question,
    find_secret_leaks,
    load_kb,
    load_questions,
    validate_citation_integrity,
    validate_event_sequence,
)

VALID_SUITES = {"quality", "citation", "resilience", "deploy"}
VALID_PRIORITIES = {"P0", "P1", "P2"}


def _stream(*events: tuple[str, dict]) -> ChatStream:
    """手工构造一条流，用来测校验器本身。"""
    stream = ChatStream(status_code=200, content_type="text/event-stream; charset=utf-8")
    for index, (name, data) in enumerate(events):
        stream.events.append(Event(name, data, index * 10.0))
    stream.total_ms = 100.0
    return stream


class TestKnowledgeBase(unittest.TestCase):
    """测试知识库本身的完整性。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.kb = load_kb()

    def test_kb_has_documents(self) -> None:
        self.assertGreaterEqual(len(self.kb), 7, f"测试知识库文档太少：{sorted(self.kb)}")

    def test_every_document_has_front_matter(self) -> None:
        for name, text in self.kb.items():
            with self.subTest(doc=name):
                self.assertTrue(text.startswith("---"), f"{name} 缺少 YAML front matter")
                self.assertIn("status:", text.split("---")[1], f"{name} 的 front matter 缺少 status")

    def test_exactly_one_deprecated_document(self) -> None:
        """版本冲突用例依赖"有且只有一份已废止文档"。"""
        deprecated = [
            name for name, text in self.kb.items() if "status: deprecated" in text.split("---")[1]
        ]
        self.assertEqual(len(deprecated), 1, f"已废止文档应当有且只有 1 份，实际 {deprecated}")

    def test_documents_are_not_too_short(self) -> None:
        for name, text in self.kb.items():
            with self.subTest(doc=name):
                self.assertGreater(len(text), 300, f"{name} 太短，不足以测检索")


class TestQuestionSet(unittest.TestCase):
    """用例集的结构与数据一致性。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.cases = load_questions()
        cls.kb = load_kb()

    def test_case_count(self) -> None:
        self.assertGreaterEqual(len(self.cases), 20, "用例数量不足")

    def test_ids_are_unique(self) -> None:
        ids = [case["id"] for case in self.cases]
        self.assertEqual(len(ids), len(set(ids)), f"用例编号重复：{[i for i in ids if ids.count(i) > 1]}")

    def test_required_fields(self) -> None:
        for case in self.cases:
            with self.subTest(case=case["id"]):
                self.assertIn(case["suite"], VALID_SUITES)
                self.assertIn(case["priority"], VALID_PRIORITIES)
                self.assertIsInstance(case.get("question"), str)
                self.assertIsInstance(case.get("expect"), dict)

    def test_ground_truth_quotes_really_exist(self) -> None:
        """最有价值的一条：标准答案锚点必须是知识库原文的真实子串。

        如果这条挂了，说明知识库改过而用例没跟着改，
        后面所有"答案对不对"的判定都会失真。
        """
        checked = 0
        for case in self.cases:
            for gt in case.get("expect", {}).get("ground_truth") or []:
                doc = gt.get("doc")
                quote = gt.get("quote")
                with self.subTest(case=case["id"], doc=doc):
                    self.assertIn(doc, self.kb, f"{case['id']} 引用了不存在的文档 {doc}")
                    self.assertIn(
                        str(quote),
                        self.kb[doc],
                        f"{case['id']} 的标准答案锚点在 {doc} 里找不到：{quote!r}",
                    )
                    checked += 1
        self.assertGreater(checked, 0, "没有任何用例声明了 ground_truth")

    def test_referenced_documents_exist(self) -> None:
        fields = (
            "citation_docs_must_include",
            "citation_docs_must_include_any",
            "citation_docs_must_not_include",
            "hits_docs_must_not_include",
        )
        for case in self.cases:
            expect = case.get("expect", {})
            for field in fields:
                for doc in expect.get(field) or []:
                    with self.subTest(case=case["id"], field=field, doc=doc):
                        self.assertIn(doc, self.kb, f"{case['id']} 的 {field} 指向了不存在的文档 {doc}")

    def test_error_codes_are_defined_in_contract(self) -> None:
        for case in self.cases:
            code = case.get("expect", {}).get("expect_error_code")
            if code:
                with self.subTest(case=case["id"]):
                    self.assertIn(code, ALL_ERROR_CODES, f"{case['id']} 使用了契约里没有的错误码 {code}")

    def test_every_module_has_coverage(self) -> None:
        """成员六的职责边界：测试要覆盖全部模块，不只是"页面能打开"。"""
        suites = {case["suite"] for case in self.cases}
        self.assertIn("quality", suites)
        self.assertIn("citation", suites)
        self.assertIn("resilience", suites)

    def test_long_question_placeholder(self) -> None:
        expanded = expand_question("__LONG_QUESTION__")
        self.assertGreater(len(expanded), QUESTION_MAX_LEN)

    def test_fake_only_cases_are_marked(self) -> None:
        """依赖触发标记的用例必须标 requires: fake，否则连真后端时会莫名其妙失败。

        __LONG_QUESTION__ 例外：它由客户端展开成超长问题，任何后端都能跑。
        """
        for case in self.cases:
            question = str(case.get("question", ""))
            if question.startswith("__TRIGGER_"):
                with self.subTest(case=case["id"]):
                    self.assertEqual(
                        case.get("requires"),
                        "fake",
                        f"{case['id']} 使用了触发标记，但没有标 requires: fake",
                    )
            elif question == "__LONG_QUESTION__":
                with self.subTest(case=case["id"]):
                    self.assertEqual(
                        case.get("requires"),
                        "any",
                        f"{case['id']} 的超长问题是客户端展开的，应当能对真后端跑（requires: any）",
                    )


class TestContractConstants(unittest.TestCase):
    """契约常量自洽性 —— 改了这里就等于改了契约。"""

    def test_event_types(self) -> None:
        self.assertEqual(
            set(EVENT_TYPES),
            {"start", "token", "tool_call", "tool_result", "citation", "error", "done"},
        )

    def test_error_status_mapping(self) -> None:
        for code, status in ERROR_HTTP_STATUS.items():
            with self.subTest(code=code):
                self.assertIn(code, ALL_ERROR_CODES)
                self.assertIn(status, (400, 429, 502, 504))

    def test_empty_marker(self) -> None:
        self.assertEqual(EMPTY_KB_MARKER, "知识库中暂无相关信息")

    def test_contract_version_is_string(self) -> None:
        self.assertRegex(CONTRACT_VERSION, r"^\d+\.\d+$")


class TestEventSequenceValidator(unittest.TestCase):
    """校验器本身必须真的能抓到问题，否则它就是个摆设。"""

    def test_valid_stream_passes(self) -> None:
        stream = _stream(
            ("start", {"message_id": "m1", "session_id": "s1"}),
            ("token", {"delta": "你好"}),
            ("done", {"finish_reason": "stop"}),
        )
        self.assertEqual(validate_event_sequence(stream), [])

    def test_missing_start_is_caught(self) -> None:
        stream = _stream(
            ("token", {"delta": "你好"}),
            ("done", {"finish_reason": "stop"}),
        )
        self.assertTrue(any("start" in v for v in validate_event_sequence(stream)))

    def test_missing_done_is_caught(self) -> None:
        stream = _stream(
            ("start", {"message_id": "m1", "session_id": "s1"}),
            ("token", {"delta": "你好"}),
        )
        self.assertTrue(any("done" in v for v in validate_event_sequence(stream)))

    def test_event_after_done_is_caught(self) -> None:
        stream = _stream(
            ("start", {"message_id": "m1"}),
            ("token", {"delta": "你好"}),
            ("done", {"finish_reason": "stop"}),
            ("token", {"delta": "多余"}),
        )
        self.assertTrue(any("done 之后" in v for v in validate_event_sequence(stream)))

    def test_wrong_token_field_is_caught(self) -> None:
        """把 delta 写成 content 是最常见的契约破坏，必须抓得住。"""
        stream = _stream(
            ("start", {"message_id": "m1"}),
            ("token", {"content": "你用错了字段名"}),
            ("done", {"finish_reason": "stop"}),
        )
        self.assertTrue(any("delta" in v for v in validate_event_sequence(stream)))

    def test_citation_missing_fields_is_caught(self) -> None:
        stream = _stream(
            ("start", {"message_id": "m1"}),
            ("citation", {"refs": [{"doc_name": "a.md"}]}),
            ("token", {"delta": "x"}),
            ("done", {"finish_reason": "stop"}),
        )
        violations = " ".join(validate_event_sequence(stream))
        self.assertIn("chunk_id", violations)
        self.assertIn("ref_id", violations)

    def test_unpaired_tool_call_is_caught(self) -> None:
        stream = _stream(
            ("start", {"message_id": "m1"}),
            ("tool_call", {"tool": "kb_search", "args": {}, "call_id": "c-1"}),
            ("token", {"delta": "x"}),
            ("done", {"finish_reason": "stop"}),
        )
        self.assertTrue(any("tool_result" in v for v in validate_event_sequence(stream)))

    def test_unknown_error_code_is_caught(self) -> None:
        stream = _stream(
            ("start", {"message_id": "m1"}),
            ("error", {"code": "SOMETHING_NEW", "message": "x", "fatal": True}),
        )
        self.assertTrue(any("SOMETHING_NEW" in v for v in validate_event_sequence(stream)))

    def test_token_after_fatal_error_is_caught(self) -> None:
        stream = _stream(
            ("start", {"message_id": "m1"}),
            ("error", {"code": "LLM_TIMEOUT", "message": "x", "fatal": True}),
            ("token", {"delta": "不该出现"}),
        )
        self.assertTrue(any("fatal" in v for v in validate_event_sequence(stream)))


class TestCitationIntegrityValidator(unittest.TestCase):
    """引用真实性校验器必须能识破"编造的引用"。"""

    def test_fabricated_quote_is_caught(self) -> None:
        kb = load_kb()
        stream = _stream(
            ("start", {"message_id": "m1"}),
            (
                "citation",
                {
                    "refs": [
                        {
                            "ref_id": 1,
                            "chunk_id": "x::c0000",
                            "doc_name": "01-员工手册-2024版.md",
                            "text": "员工每年享有带薪年假 30 天。",  # 编的
                        }
                    ]
                },
            ),
        )
        violations = validate_citation_integrity(stream, kb)
        self.assertTrue(any("真实内容" in v for v in violations), violations)

    def test_real_quote_passes(self) -> None:
        kb = load_kb()
        quote = "员工累计工作满 1 年不满 10 年的，享有带薪年假 5 个工作日"
        self.assertIn(quote, kb["01-员工手册-2024版.md"], "知识库内容被改动了，请同步更新本测试")
        stream = _stream(
            ("start", {"message_id": "m1"}),
            (
                "citation",
                {
                    "refs": [
                        {
                            "ref_id": 1,
                            "chunk_id": "01-员工手册-2024版.md::c0000",
                            "doc_name": "01-员工手册-2024版.md",
                            "text": quote,
                        }
                    ]
                },
            ),
        )
        self.assertEqual(validate_citation_integrity(stream, kb), [])

    def test_ref_id_must_start_at_one(self) -> None:
        kb = load_kb()
        stream = _stream(
            ("start", {"message_id": "m1"}),
            (
                "citation",
                {
                    "refs": [
                        {
                            "ref_id": 2,
                            "chunk_id": "a",
                            "doc_name": "01-员工手册-2024版.md",
                            "text": "员工累计工作满 1 年不满 10 年的，享有带薪年假 5 个工作日",
                        }
                    ]
                },
            ),
        )
        self.assertTrue(any("ref_id" in v for v in validate_citation_integrity(stream, kb)))


class TestHelpers(unittest.TestCase):
    def test_decode_data(self) -> None:
        self.assertEqual(_decode_data('{"delta": "hi"}'), {"delta": "hi"})
        self.assertEqual(_decode_data(""), {})
        self.assertIn("_raw", _decode_data("not json"))

    def test_secret_leaks(self) -> None:
        self.assertTrue(find_secret_leaks("api_key=abc123"))
        self.assertTrue(find_secret_leaks("sk-abcdefgh12345678"))
        self.assertTrue(find_secret_leaks("Traceback (most recent call last):"))
        self.assertFalse(find_secret_leaks("根据《员工手册》，年假为 5 天。"))


if __name__ == "__main__":
    unittest.main()
