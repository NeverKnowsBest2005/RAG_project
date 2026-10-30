"""工具层（成员三）的单元测试。

不依赖后端、不依赖真实模型，直接测 `tools.function_calling.execute_tool`。

重点覆盖三件事：
1. **参数校验的宽松/严格边界**（契约 §10.3 那 7 步）；
2. **`hits` 原样透传**，一个字段都不许少、不许改名；
3. **永不抛异常** —— 这是整条 SSE 流不断的前提。
"""

from __future__ import annotations

import unittest
from typing import Any

import tools.function_calling as fc
from tools.function_calling import TOOLS_SCHEMA, execute_tool

#: 契约 §9 规定的 hit 字段
HIT_FIELDS = {
    "chunk_id",
    "doc_name",
    "chunk_index",
    "score",
    "text",
    "source_path",
    "start_line",
}


class _Recorder:
    """把 `_retrieval_search` 换成可记录参数的假函数。"""

    def __init__(self, hits: list[dict[str, Any]] | None = None, error: Exception | None = None):
        self.calls: list[tuple[Any, Any]] = []
        self.hits = hits if hits is not None else []
        self.error = error

    def __call__(self, query: Any, top_k: Any) -> dict[str, Any]:
        self.calls.append((query, top_k))
        if self.error is not None:
            raise self.error
        return {"query": query, "top_k": top_k, "hits": list(self.hits), "elapsed_ms": 1}


class ToolsTestCase(unittest.TestCase):
    """统一替换检索函数，避免每个用例都真的去建索引。"""

    def setUp(self) -> None:
        self.original = fc._retrieval_search
        self.sample_hits = [
            {
                "chunk_id": "01-员工手册-2024版.md::c0003",
                "doc_name": "01-员工手册-2024版.md",
                "chunk_index": 3,
                "score": 0.9564,
                "text": "员工累计工作满 1 年不满 10 年的，享有带薪年假 5 个工作日。",
                "source_path": "knowledge_base/sample/01-员工手册-2024版.md",
                "start_line": 44,
            }
        ]
        self.recorder = _Recorder(self.sample_hits)
        fc._retrieval_search = self.recorder

    def tearDown(self) -> None:
        fc._retrieval_search = self.original


class TestSchema(unittest.TestCase):
    """发给模型的工具定义。"""

    def test_schema_has_kb_search(self) -> None:
        names = [item["function"]["name"] for item in TOOLS_SCHEMA]
        self.assertIn("kb_search", names)

    def test_schema_shape(self) -> None:
        spec = next(item for item in TOOLS_SCHEMA if item["function"]["name"] == "kb_search")
        self.assertEqual(spec["type"], "function")
        params = spec["function"]["parameters"]
        self.assertEqual(params["type"], "object")
        self.assertIn("query", params["properties"])
        self.assertIn("top_k", params["properties"])
        self.assertEqual(params["required"], ["query"])

    def test_schema_top_k_bounds(self) -> None:
        spec = next(item for item in TOOLS_SCHEMA if item["function"]["name"] == "kb_search")
        top_k = spec["function"]["parameters"]["properties"]["top_k"]
        self.assertEqual(top_k["type"], "integer")
        self.assertEqual(top_k["minimum"], 1)
        self.assertEqual(top_k["maximum"], 20)


class TestSuccessPath(ToolsTestCase):
    def test_ok_structure(self) -> None:
        result = execute_tool("kb_search", {"query": "年假"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["tool"], "kb_search")
        self.assertEqual(set(result), {"ok", "tool", "data", "latency_ms"})
        self.assertIsInstance(result["latency_ms"], int)
        self.assertGreaterEqual(result["latency_ms"], 0)

    def test_hit_count_matches(self) -> None:
        result = execute_tool("kb_search", {"query": "年假"})
        self.assertEqual(result["data"]["hit_count"], len(result["data"]["hits"]))

    def test_hits_passthrough_exactly(self) -> None:
        """hits 必须原样透传：字段不增、不减、不改名。"""
        result = execute_tool("kb_search", {"query": "年假"})
        hit = result["data"]["hits"][0]
        self.assertEqual(set(hit), HIT_FIELDS)
        self.assertEqual(hit, self.sample_hits[0])

    def test_no_ref_id_injected(self) -> None:
        """ref_id 由 Agent 的 _CitationBook 编号，工具层不许自己加。"""
        result = execute_tool("kb_search", {"query": "年假"})
        self.assertNotIn("ref_id", result["data"]["hits"][0])

    def test_default_top_k(self) -> None:
        execute_tool("kb_search", {"query": "年假"})
        self.assertEqual(self.recorder.calls[-1][1], 5)

    def test_top_k_passthrough(self) -> None:
        execute_tool("kb_search", {"query": "年假", "top_k": 3})
        self.assertEqual(self.recorder.calls[-1][1], 3)


class TestArgValidation(ToolsTestCase):
    def test_unknown_tool(self) -> None:
        result = execute_tool("web_search", {"query": "x"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "UNKNOWN_TOOL")

    def test_args_not_dict(self) -> None:
        for bad in ([], "x", 1, None):
            with self.subTest(args=bad):
                result = execute_tool("kb_search", bad)
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"]["code"], "TOOL_ARG_INVALID")

    def test_missing_query(self) -> None:
        result = execute_tool("kb_search", {})
        self.assertEqual(result["error"]["code"], "TOOL_ARG_INVALID")

    def test_blank_query(self) -> None:
        for bad in ("", "   ", "\n\t"):
            with self.subTest(query=bad):
                result = execute_tool("kb_search", {"query": bad})
                self.assertEqual(result["error"]["code"], "TOOL_ARG_INVALID")

    def test_query_not_string(self) -> None:
        result = execute_tool("kb_search", {"query": 123})
        self.assertEqual(result["error"]["code"], "TOOL_ARG_INVALID")

    def test_top_k_out_of_range(self) -> None:
        for bad in (0, -1, 21, 100):
            with self.subTest(top_k=bad):
                result = execute_tool("kb_search", {"query": "年假", "top_k": bad})
                self.assertEqual(result["error"]["code"], "TOOL_ARG_INVALID")

    def test_top_k_bool_rejected(self) -> None:
        """bool 是 int 的子类，必须显式排除，否则 True/False 会被当成 1/0。"""
        for bad in (True, False):
            with self.subTest(top_k=bad):
                result = execute_tool("kb_search", {"query": "年假", "top_k": bad})
                self.assertEqual(result["error"]["code"], "TOOL_ARG_INVALID")

    def test_top_k_not_int(self) -> None:
        result = execute_tool("kb_search", {"query": "年假", "top_k": "5"})
        self.assertEqual(result["error"]["code"], "TOOL_ARG_INVALID")


class TestLenientRules(ToolsTestCase):
    def test_long_query_is_truncated_not_rejected(self) -> None:
        """query 超长要截断到 100 字符，不是报错。"""
        long_query = "年假" * 200
        result = execute_tool("kb_search", {"query": long_query})
        self.assertTrue(result["ok"])
        passed_query = self.recorder.calls[-1][0]
        self.assertLessEqual(len(passed_query), 100)

    def test_unknown_params_ignored(self) -> None:
        """模型偶尔多传字段，忽略即可，不要报错。"""
        result = execute_tool(
            "kb_search", {"query": "年假", "top_k": 5, "foo": 1, "bar": {"x": 1}}
        )
        self.assertTrue(result["ok"])

    def test_query_is_stripped(self) -> None:
        execute_tool("kb_search", {"query": "  年假  "})
        self.assertEqual(self.recorder.calls[-1][0], "年假")


class TestNeverRaises(ToolsTestCase):
    def test_retrieval_exception_becomes_error(self) -> None:
        fc._retrieval_search = _Recorder(error=RuntimeError("索引挂了"))
        result = execute_tool("kb_search", {"query": "年假"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "RETRIEVAL_ERROR")

    def test_retrieval_returning_garbage(self) -> None:
        fc._retrieval_search = lambda query, top_k: None  # type: ignore[assignment]
        result = execute_tool("kb_search", {"query": "年假"})
        # 返回非 dict 时 hits 被当成空列表，仍然 ok
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["hit_count"], 0)

    def test_weird_inputs_never_raise(self) -> None:
        """喂一堆奇怪输入，只要求"不抛异常"且返回结构合法。

        注意不能断言全部 ok=False：比如 `{"query": "\\x00\\x01"}` 是非空字符串，
        按契约属于**合法** query，会正常检索成功。
        """
        weird_args = [
            None,
            0,
            1.5,
            [],
            {},
            {"query": None},
            {"query": ["年假"]},
            {"query": "年假", "top_k": None},
            {"query": "年假", "top_k": [1]},
            {"query": "年假", "top_k": 1.5},
            {"query": "\x00\x01"},
        ]
        for args in weird_args:
            for name in ("kb_search", "", "不存在的工具", None):
                with self.subTest(name=name, args=args):
                    result = execute_tool(name, args)  # 不抛就算通过
                    self.assertIsInstance(result, dict)
                    self.assertIsInstance(result["ok"], bool)
                    self.assertIn("latency_ms", result)
                    if result["ok"]:
                        self.assertIn("data", result)
                    else:
                        self.assertIn("error", result)
                        self.assertIn(result["error"]["code"],
                                      {"UNKNOWN_TOOL", "TOOL_ARG_INVALID", "RETRIEVAL_ERROR"})


class TestRealRetrieval(unittest.TestCase):
    """不带 mock，直接打真实的检索模块，确认两条链路接得上。"""

    def test_real_search_returns_hits(self) -> None:
        result = execute_tool("kb_search", {"query": "员工累计工作满 1 年不满 10 年的，带薪年假是几天？"})
        self.assertTrue(result["ok"], result)
        hits = result["data"]["hits"]
        self.assertGreater(len(hits), 0)
        self.assertTrue(all(set(h) == HIT_FIELDS for h in hits))
        self.assertTrue(any("5 个工作日" in h["text"] for h in hits))


if __name__ == "__main__":
    unittest.main()
