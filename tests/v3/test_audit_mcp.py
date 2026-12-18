from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from mcp_server import resources, tools
from tools.audit import audit_tool_call


class AuditAndMcpTests(unittest.TestCase):
    def test_audit_jsonl_fields_and_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "audit.jsonl"
            previous = os.environ.get("TOOL_AUDIT_PATH")
            os.environ["TOOL_AUDIT_PATH"] = str(path)
            try:
                audit_tool_call(
                    trace_id="trc-test",
                    context={"user_id": "u1", "session_id": "s1"},
                    tool="kb_search",
                    args={"query": "年假 敏感内容"},
                    ok=True,
                    latency_ms=3,
                    error_code=None,
                )
            finally:
                if previous is None:
                    os.environ.pop("TOOL_AUDIT_PATH", None)
                else:
                    os.environ["TOOL_AUDIT_PATH"] = previous

            text = path.read_text(encoding="utf-8")
            self.assertNotIn("敏感内容", text)
            row = json.loads(text.splitlines()[0])
            self.assertEqual(row["tool"], "kb_search")
            self.assertEqual(row["trace_id"], "trc-test")
            self.assertEqual(row["user_id"], "u1")
            self.assertIn("args_hash", row)
            self.assertIn("container", row)
            self.assertIn("pid", row)

    def test_audit_daily_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            previous_dir = os.environ.get("TOOL_AUDIT_DIR")
            previous_path = os.environ.get("TOOL_AUDIT_PATH")
            os.environ["TOOL_AUDIT_DIR"] = tmp
            os.environ.pop("TOOL_AUDIT_PATH", None)
            try:
                audit_tool_call(
                    trace_id="trc-day",
                    context={"user_id": "u1"},
                    tool="kb_search",
                    args={"query": "年假"},
                    ok=True,
                    latency_ms=1,
                    error_code=None,
                )
            finally:
                if previous_dir is None:
                    os.environ.pop("TOOL_AUDIT_DIR", None)
                else:
                    os.environ["TOOL_AUDIT_DIR"] = previous_dir
                if previous_path is not None:
                    os.environ["TOOL_AUDIT_PATH"] = previous_path

            files = list(Path(tmp).glob("mcp-*.jsonl"))
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0].read_text(encoding="utf-8").count("\n"), 1)

    def test_mcp_skill_tools_and_resource(self):
        schema = tools.tool_definitions()
        names = {item["name"] for item in schema}
        self.assertIn("skill_list", names)
        self.assertIn("skill_load", names)

        listed = tools.call_tool(
            "skill_list",
            {"query": "年假", "top_k": 3},
            {"user_id": "u1"},
        )
        self.assertTrue(listed["ok"])
        self.assertEqual(listed["data"]["skills"][0]["name"], "annual-leave")

        loaded = tools.call_tool(
            "skill_load",
            {"name": "annual-leave", "max_tokens": 300},
            {"user_id": "u1"},
        )
        self.assertTrue(loaded["ok"])
        self.assertIn("年假", loaded["data"]["content"])

        resource_list = resources.list_resources()
        self.assertTrue(any(item["uri"] == "skill://annual-leave" for item in resource_list))
        resource = resources.read_resource("skill://annual-leave", {})
        self.assertTrue(resource["contents"])
        self.assertIn("年假计算", resource["contents"][0]["text"])

    def test_mcp_missing_skill_returns_error(self):
        result = tools.call_tool(
            "skill_load",
            {"name": "missing"},
            {"user_id": "u1"},
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "SKILL_NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
