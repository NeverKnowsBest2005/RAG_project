from __future__ import annotations

import unittest

from agent.tool_router import (
    Intent,
    ToolRouter,
    classify_intent,
    dedupe_key,
)


SCHEMAS = [
    {"type": "function", "function": {"name": "kb_search", "parameters": {}}},
    {"type": "function", "function": {"name": "kb_get_document", "parameters": {}}},
    {"type": "function", "function": {"name": "ticket_create", "parameters": {}}},
    {"type": "function", "function": {"name": "ticket_query", "parameters": {}}},
]


class FakeProvider:
    def __init__(self):
        self.calls = []

    def schemas(self):
        return SCHEMAS

    def execute(self, name, args, context):
        self.calls.append((name, args, context))
        if name == "ticket_create":
            return {
                "ok": True,
                "tool": name,
                "data": {"ticket_id": "TK-001", "status": "open"},
                "latency_ms": 3,
            }
        return {
            "ok": True,
            "tool": name,
            "data": {"hits": [], "hit_count": 0},
            "latency_ms": 2,
        }


class ToolRouterTests(unittest.TestCase):
    def test_intent_classification(self):
        self.assertEqual(
            classify_intent("帮我提一张打印机故障工单").kind,
            "ticket_create",
        )
        self.assertEqual(
            classify_intent("查询工单 TK-001 的进度").kind,
            "ticket_query",
        )
        self.assertEqual(classify_intent("年假有几天？").kind, "kb")
        self.assertEqual(classify_intent("你好，介绍一下你自己").kind, "general")
        self.assertEqual(
            classify_intent("根据差旅制度帮我提一张工单").kind,
            "both",
        )

    def test_schema_filter(self):
        router = ToolRouter(FakeProvider())
        names = [
            item["function"]["name"]
            for item in router.schemas_for(
                Intent("ticket_create", ("ticket_create",), "")
            )
        ]
        self.assertEqual(names, ["ticket_create"])

        names = [
            item["function"]["name"]
            for item in router.schemas_for(Intent("kb", ("kb_search",), ""))
        ]
        self.assertEqual(names, ["kb_search"])

    def test_rewrite_query_for_followup(self):
        router = ToolRouter(FakeProvider())
        args = router.prepare_args(
            "kb_search",
            {"query": "那病假呢"},
            rewritten_question="病假 几天",
            original_question="那病假呢",
        )
        self.assertEqual(args["query"], "病假 几天")

        args = router.prepare_args(
            "kb_search",
            {"query": "年假 天数"},
            rewritten_question="病假 几天",
            original_question="年假有几天",
        )
        self.assertEqual(args["query"], "年假 天数")

    def test_execute_and_error_envelope(self):
        provider = FakeProvider()
        router = ToolRouter(provider)
        result = router.execute("kb_search", {"query": "年假"}, {})
        self.assertTrue(result["ok"])
        self.assertIn("trace_id", result)

        class Broken(FakeProvider):
            def execute(self, name, args, context):
                raise RuntimeError("down")

        result = ToolRouter(Broken()).execute("kb_search", {"query": "年假"}, {})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "KB_UNAVAILABLE")

    def test_dedupe_key_stable(self):
        first = dedupe_key("kb_search", {"query": "年假", "top_k": 5})
        second = dedupe_key("kb_search", {"top_k": 5, "query": "年假"})
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
