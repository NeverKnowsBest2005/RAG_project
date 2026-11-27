from __future__ import annotations

import unittest

from memory.compressor import TokenBudgetCompressor
from memory.context import (
    ContextBuilder,
    MemoryContext,
    estimate_tokens,
    resolve_followup,
)
from memory.preferences import (
    PreferenceError,
    PreferenceService,
    build_preference_block,
    normalize_preference,
)
from memory.service import CompressionScheduler, MemoryService


class ContextTests(unittest.TestCase):
    def test_estimate_tokens(self):
        self.assertEqual(estimate_tokens(""), 0)
        self.assertGreater(estimate_tokens("年假 5 天"), 0)
        self.assertLess(
            estimate_tokens("hello world"),
            estimate_tokens("这是一段中文内容"),
        )

    def test_followup_rewrite(self):
        history = [
            {"role": "user", "content": "年假有几天？"},
            {"role": "assistant", "content": "年假按工龄为 5/10/15 天。"},
        ]
        self.assertEqual(
            resolve_followup("那病假呢？", history),
            "病假 几天",
        )
        self.assertEqual(
            resolve_followup(
                "那二线城市呢？",
                [{"role": "user", "content": "出差住宿标准是什么？"}],
            ),
            "二线城市 标准",
        )
        self.assertEqual(
            resolve_followup(
                "那怎么申请？",
                [{"role": "user", "content": "年假有几天？"}],
            ),
            "年假 怎么申请",
        )
        self.assertEqual(
            resolve_followup("你好", history),
            "你好",
        )

    def test_ten_followup_rewrites(self):
        cases = [
            ("年假有几天？", "那病假呢？", "病假 几天"),
            ("出差住宿标准是什么？", "那二线城市呢？", "二线城市 标准"),
            ("年假怎么申请？", "那病假呢？", "病假 申请"),
            ("报销流程是什么？", "那差旅呢？", "差旅 流程"),
            ("年假有多少天？", "那病假呢？", "病假 多少天"),
            ("加班有加班费吗？", "那调休呢？", "调休"),
            ("试用期多久？", "那转正呢？", "转正 多久"),
            ("报销需要哪些材料？", "那流程呢？", "报销材料 流程"),
            ("年假可以跨年吗？", "那病假呢？", "病假"),
            ("出差住宿标准是什么？", "那餐补呢？", "餐补 标准"),
        ]
        for previous, current, expected in cases:
            with self.subTest(current=current):
                self.assertEqual(
                    resolve_followup(
                        current,
                        [{"role": "user", "content": previous}],
                    ),
                    expected,
                )

    def test_context_builder_keeps_recent_and_injects_preferences(self):
        history = []
        for index in range(12):
            history.append(
                {
                    "role": "user",
                    "content": f"第 {index} 轮问题：年假怎么申请？" + "说明" * 20,
                    "message_id": f"u-{index}",
                }
            )
            history.append(
                {
                    "role": "assistant",
                    "content": f"第 {index} 轮回答。" + "内容" * 20,
                    "message_id": f"a-{index}",
                }
            )

        context = MemoryContext.from_payload(
            {
                "history": history,
                "summary": "此前讨论过年假申请流程。",
                "summary_tokens": 20,
                "preferences": [
                    {
                        "key": "format",
                        "value": "table",
                        "source": "explicit",
                        "confidence": 1,
                    }
                ],
                "budget_tokens": 1200,
            }
        )
        builder = ContextBuilder(budget_tokens=1200, keep_turns=6)
        result = builder.build(
            context,
            "那病假呢？",
            "你是一个知识库助手。",
            rewritten_question="病假 几天",
        )

        self.assertLessEqual(result.kept_turns, 6)
        self.assertTrue(result.compressed)
        self.assertIn("format: table", result.messages[0]["content"])
        self.assertIn("病假 几天", result.messages[-1]["content"])
        self.assertTrue(result.prompt_tokens >= 0)
        self.assertGreaterEqual(result.dropped_messages, 0)

    def test_context_builder_drops_old_messages_on_tight_budget(self):
        history = [
            {"role": "user", "content": "问题" * 80, "message_id": f"u{i}"}
            for i in range(10)
        ]
        context = MemoryContext.from_payload(
            {"history": history, "budget_tokens": 400}
        )
        result = ContextBuilder(budget_tokens=400, keep_turns=6).build(
            context,
            "现在的问题",
            "系统提示",
        )
        self.assertTrue(result.truncated)
        self.assertGreater(result.dropped_messages, 0)
        self.assertLessEqual(len(result.messages), 14)


class CompressionTests(unittest.TestCase):
    def _build_context(self, turns=20):
        history = []
        for index in range(turns):
            history.append(
                {
                    "role": "user",
                    "content": f"第 {index} 轮：请问年假和病假分别怎么计算？" + "详情" * 40,
                    "message_id": f"u-{index}",
                }
            )
            history.append(
                {
                    "role": "assistant",
                    "content": f"第 {index} 轮回答：年假 5 天，病假需要证明。" + "说明" * 40,
                    "message_id": f"a-{index}",
                    "citations": [{"ref_id": 1}],
                }
            )
        return MemoryContext.from_payload({"history": history})

    def test_compression_keeps_summary_budget_and_covered_id(self):
        context = self._build_context()
        compressor = TokenBudgetCompressor(
            budget_tokens=1000,
            keep_turns=6,
            max_summary_tokens=200,
        )
        self.assertTrue(compressor.should_compress(context))
        result = compressor.compress(context)
        self.assertTrue(result.compressed)
        self.assertLessEqual(result.summary_tokens, 200)
        self.assertTrue(result.covered_message_id)
        self.assertEqual(result.kept_turns, 6)
        self.assertTrue(result.summary)

    def test_tool_messages_are_compacted(self):
        context = MemoryContext.from_payload(
            {
                "history": [
                    {
                        "role": "tool",
                        "name": "kb_search",
                        "content": "超长原文" * 500,
                        "message_id": "t-1",
                        "hit_count": 3,
                        "chunk_ids": ["c1", "c2"],
                    },
                    {"role": "user", "content": "问题", "message_id": "u-1"},
                    {"role": "assistant", "content": "回答", "message_id": "a-1"},
                ]
            }
        )
        result = TokenBudgetCompressor(keep_turns=1).compress(context)
        self.assertIn("kb_search", result.summary or "")
        self.assertIn("命中 3 条", result.summary or "")
        self.assertNotIn("超长原文" * 10, result.summary or "")

    def test_summarizer_failure_falls_back(self):
        context = self._build_context()
        compressor = TokenBudgetCompressor(
            budget_tokens=500,
            keep_turns=2,
            max_summary_tokens=100,
        )

        def broken(*_args):
            raise RuntimeError("summary down")

        result = compressor.compress(context, summarizer=broken)
        self.assertTrue(result.failed)
        self.assertEqual(result.error, "CONTEXT_COMPRESSION_FAILED")
        self.assertTrue(result.summary)


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.store = PreferenceService()

    def test_explicit_crud_and_alias(self):
        pref = self.store.set_explicit("u1", "format", "表格")
        self.assertEqual(pref.value, "table")
        self.assertEqual(len(self.store.list("u1")), 1)
        self.assertTrue(self.store.delete("u1", "format"))
        self.assertEqual(self.store.list("u1"), [])

    def test_inferred_preference_and_disable(self):
        inferred = self.store.infer_from_text("u1", "以后回答请用表格")
        self.assertEqual(len(inferred), 1)
        self.assertEqual(inferred[0].value, "table")
        self.assertGreaterEqual(inferred[0].confidence, 0.8)

        self.store.set_inference_enabled("u1", False)
        self.assertEqual(
            self.store.infer_from_text("u1", "以后请详细回答"),
            [],
        )

    def test_explicit_not_overwritten_by_inference(self):
        self.store.set_explicit("u1", "format", "bullet")
        self.store.infer_from_text("u1", "以后回答用表格")
        prefs = self.store.list("u1")
        self.assertEqual([(p.key, p.value) for p in prefs], [("format", "bullet")])

    def test_invalid_and_sensitive_values(self):
        with self.assertRaises(PreferenceError):
            normalize_preference("health", "bad")
        with self.assertRaises(PreferenceError):
            normalize_preference("department", "我的健康状况")
        with self.assertRaises(PreferenceError):
            normalize_preference("format", "not-a-format")

    def test_prompt_block_limits_to_five(self):
        items = [
            {"key": "answer_style", "value": "formal", "source": "explicit", "confidence": 1},
            {"key": "format", "value": "table", "source": "explicit", "confidence": 1},
            {"key": "language", "value": "zh", "source": "explicit", "confidence": 1},
            {"key": "detail_level", "value": "brief", "source": "inferred", "confidence": 0.9},
            {"key": "department", "value": "HR", "source": "explicit", "confidence": 1},
            {"key": "format", "value": "table", "source": "inferred", "confidence": 0.8},
        ]
        block, keys = build_preference_block(items)
        self.assertLessEqual(len(keys), 5)
        self.assertIn("format: table", block)

    def test_inference_disabled_switch(self):
        self.store.set_inference_enabled("u1", False)
        self.assertFalse(self.store.store.inference_enabled("u1"))
        self.store.set_inference_enabled("u1", True)
        self.assertTrue(self.store.store.inference_enabled("u1"))


class MemoryServiceTests(unittest.TestCase):
    def test_after_turn_compresses_and_returns_updates(self):
        service = MemoryService(
            compressor=TokenBudgetCompressor(
                budget_tokens=300,
                keep_turns=2,
                max_summary_tokens=80,
            ),
            builder=ContextBuilder(budget_tokens=300, keep_turns=2),
        )
        history = []
        for index in range(20):
            history.extend(
                [
                    {"role": "user", "content": f"第{index}轮" + "问题" * 30, "message_id": f"u{index}"},
                    {"role": "assistant", "content": f"第{index}轮" + "回答" * 30, "message_id": f"a{index}"},
                ]
            )

        updates = service.after_turn(
            {
                "user_id": "u1",
                "history": history,
                "summary_covered_message_id": "u1",
            },
            question="以后回答请用表格",
            answer="回答",
            assistant_message_id="a-final",
        )

        self.assertTrue(updates["compressed"])
        self.assertLessEqual(updates["summary_tokens"], 80)
        self.assertTrue(updates["summary_covered_message_id"])
        self.assertTrue(any(p["key"] == "format" for p in updates["inferred_preferences"]))

    def test_compression_scheduler_runs_after_turn(self):
        service = MemoryService(
            compressor=TokenBudgetCompressor(
                budget_tokens=250,
                keep_turns=2,
                max_summary_tokens=80,
            )
        )
        scheduler = CompressionScheduler(service)
        history = []
        for index in range(20):
            history.extend(
                [
                    {"role": "user", "content": f"第{index}轮" + "问题" * 30, "message_id": f"u{index}"},
                    {"role": "assistant", "content": f"第{index}轮" + "回答" * 30, "message_id": f"a{index}"},
                ]
            )

        try:
            future = scheduler.submit(
                {"user_id": "u1", "history": history},
                question="年假怎么申请？",
                answer="按流程申请。",
                assistant_message_id="a-final",
            )
            updates = future.result(timeout=5)
        finally:
            scheduler.shutdown()

        self.assertTrue(updates["compressed"])
        self.assertTrue(updates["summary"])


if __name__ == "__main__":
    unittest.main()
