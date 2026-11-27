"""成员三工具层契约测试（M3-06）。"""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

from backend.app.config import get_upload_settings
from backend.app.db import create_document_with_job, init_db
from agent.tool_router import DefaultToolProvider
from tools.function_calling import execute_tool_v2, get_tools_schema_v2
from tools.registry_v2 import register_tool_v2


class ToolTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self._old_env = {
            key: os.environ.get(key)
            for key in ("APP_DATA_DIR", "TOOL_AUDIT_PATH", "TICKET_DB_PATH")
        }
        os.environ["APP_DATA_DIR"] = str(self.data_dir)
        os.environ["TOOL_AUDIT_PATH"] = str(self.data_dir / "audit.jsonl")
        os.environ["TICKET_DB_PATH"] = str(self.data_dir / "tickets.db")
        get_upload_settings.cache_clear()
        init_db()

    def tearDown(self) -> None:
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        get_upload_settings.cache_clear()
        self._tmp.cleanup()

    def create_document(
        self,
        *,
        doc_id: str = "doc-test-1",
        doc_name: str = "01-员工手册-2024版.md",
        status: str = "ready",
        text: str = "年假制度：员工每年享有带薪年假。",
    ) -> str:
        stamp = "2026-11-27T00:00:00+08:00"
        document = {
            "doc_id": doc_id,
            "kb_id": "default",
            "doc_name": doc_name,
            "mime": "text/markdown",
            "size_bytes": len(text.encode("utf-8")),
            "sha256": (doc_id * 64)[:64],
            "version": 1,
            "status": status,
            "chunk_count": 1 if status == "ready" else 0,
            "embedding_model": "local-chunker" if status == "ready" else "",
            "error_code": None,
            "error_message": None,
            "created_at": stamp,
            "updated_at": stamp,
        }
        job = {
            "job_id": f"job-{doc_id}",
            "doc_id": doc_id,
            "status": "ready" if status == "ready" else "queued",
            "stage": "ready" if status == "ready" else "queued",
            "progress": 100 if status == "ready" else 0,
            "attempts": 1 if status == "ready" else 0,
            "error_code": None,
            "error_message": None,
            "created_at": stamp,
            "updated_at": stamp,
        }
        create_document_with_job(document, job, str(self.data_dir / f"{doc_id}.md"))
        if status == "ready":
            chunks = [
                {
                    "doc_id": doc_id,
                    "version": 1,
                    "chunk_index": 0,
                    "chunk_id": f"{doc_id}::c0000",
                    "start_line": 1,
                    "end_line": 3,
                    "page_no": None,
                    "locator": {"type": "line", "start_line": 1, "end_line": 3},
                    "text": text,
                }
            ]
            chunks_dir = self.data_dir / "chunks"
            chunks_dir.mkdir(parents=True, exist_ok=True)
            (chunks_dir / f"{doc_id}.json").write_text(
                json.dumps(chunks, ensure_ascii=False),
                encoding="utf-8",
            )
        return doc_id


class RegistryTests(ToolTestBase):
    def test_schema_and_namespace(self) -> None:
        names = {item["function"]["name"] for item in get_tools_schema_v2()}
        self.assertTrue(
            {"kb_get_document", "kb_search", "ticket_create", "ticket_query"} <= names
        )
        kb_names = [
            item["function"]["name"] for item in get_tools_schema_v2(namespace="kb")
        ]
        self.assertEqual(kb_names, ["kb_get_document", "kb_search"])
        self.assertEqual(
            [item["function"]["name"] for item in get_tools_schema_v2(namespace="unknown")],
            [],
        )

    def test_unknown_and_invalid_args_are_enveloped(self) -> None:
        unknown = execute_tool_v2("not_a_tool", {})
        self.assertFalse(unknown["ok"])
        self.assertEqual(unknown["error"]["code"], "UNKNOWN_TOOL")

        missing = execute_tool_v2("kb_search", {})
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["error"]["code"], "TOOL_ARG_INVALID")

        bad_top_k = execute_tool_v2("kb_search", {"query": "年假", "top_k": 0})
        self.assertEqual(bad_top_k["error"]["code"], "TOOL_ARG_INVALID")

        nested = execute_tool_v2(
            "kb_search",
            {"query": "年假", "filters": {"min_score": 2}},
        )
        self.assertEqual(nested["error"]["code"], "TOOL_ARG_INVALID")

    def test_unknown_arguments_are_rejected(self) -> None:
        result = execute_tool_v2("kb_search", {"query": "年假", "unexpected": True})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "TOOL_ARG_INVALID")

    def test_handler_error_is_enveloped(self) -> None:
        name = "test_tool_error"

        def handler(args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
            raise RuntimeError("boom")

        register_tool_v2(
            name,
            namespace="test",
            description="test",
            parameters={"type": "object", "properties": {}},
            handler=handler,
        )
        result = execute_tool_v2(name, {})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "TOOL_EXECUTION_ERROR")
        self.assertNotIn("boom", result["error"]["message"])

    def test_timeout_is_enveloped(self) -> None:
        name = "test_tool_timeout"

        def handler(args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
            time.sleep(0.5)
            return {"ok": True}

        register_tool_v2(
            name,
            namespace="test",
            description="test",
            parameters={"type": "object", "properties": {}},
            handler=handler,
            timeout_ms=50,
        )
        result = execute_tool_v2(name, {})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "TOOL_TIMEOUT")

    def test_audit_does_not_store_payload(self) -> None:
        secret = "这是不能写进审计的敏感正文"
        execute_tool_v2("kb_search", {"query": secret, "top_k": 1}, context={"user_id": "u1"})
        audit = Path(os.environ["TOOL_AUDIT_PATH"]).read_text(encoding="utf-8")
        self.assertIn("kb_search", audit)
        self.assertNotIn(secret, audit)
        rows = [json.loads(line) for line in audit.splitlines() if line.strip()]
        self.assertEqual(rows[-1]["user_id"], "u1")
        self.assertTrue(rows[-1]["trace_id"])


    def test_agent_default_provider_uses_v2_registry(self) -> None:
        provider = DefaultToolProvider()
        names = [item["function"]["name"] for item in provider.schemas()]
        self.assertIn("kb_search", names)
        self.assertIn("ticket_create", names)
        result = provider.execute(
            "kb_search",
            {"query": "年假", "top_k": 1},
            {"user_id": "u-agent", "tool_backend": "local"},
        )
        self.assertTrue(result["ok"], result)
        self.assertIn("hits", result["data"])


class KBToolTests(ToolTestBase):
    def test_kb_search_returns_v2_hit_fields(self) -> None:
        doc_id = self.create_document()
        result = execute_tool_v2("kb_search", {"query": "年假", "top_k": 3})
        self.assertTrue(result["ok"], result)
        hit = result["data"]["hits"][0]
        self.assertEqual(hit["doc_id"], doc_id)
        self.assertEqual(hit["doc_name"], "01-员工手册-2024版.md")
        self.assertIn("end_line", hit)
        self.assertIn("locator", hit)
        self.assertEqual(result["data"]["mode"], "hybrid:search_v2")

    def test_kb_get_document_ready_and_not_ready(self) -> None:
        doc_id = self.create_document()
        result = execute_tool_v2("kb_get_document", {"doc_id": doc_id})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["data"]["document"]["doc_id"], doc_id)
        self.assertEqual(result["data"]["chunk_count"], 1)
        self.assertIn("年假", result["data"]["chunks"][0]["text"])

        queued = self.create_document(doc_id="doc-queued", doc_name="pending.md", status="queued")
        blocked = execute_tool_v2("kb_get_document", {"doc_id": queued})
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["error"]["code"], "DOC_NOT_READY")

        missing = execute_tool_v2("kb_get_document", {"doc_id": "not-exist"})
        self.assertEqual(missing["error"]["code"], "DOC_NOT_FOUND")


class TicketToolTests(ToolTestBase):
    def test_create_query_and_idempotency(self) -> None:
        first = execute_tool_v2(
            "ticket_create",
            {
                "title": "打印机故障",
                "description": "三楼打印机卡纸",
                "request_id": "req-001",
            },
            context={"user_id": "u1"},
        )
        self.assertTrue(first["ok"], first)
        ticket = first["data"]["ticket"]
        ticket_id = ticket["ticket_id"]
        self.assertEqual(ticket["status"], "open")
        self.assertNotIn("request_ts", ticket)

        second = execute_tool_v2(
            "ticket_create",
            {
                "title": "打印机故障",
                "description": "三楼打印机卡纸",
                "request_id": "req-001",
            },
            context={"user_id": "u1"},
        )
        self.assertTrue(second["ok"], second)
        self.assertTrue(second["data"]["deduped"])
        self.assertEqual(second["data"]["ticket"]["ticket_id"], ticket_id)

        query = execute_tool_v2(
            "ticket_query",
            {"ticket_id": ticket_id},
            context={"user_id": "u1"},
        )
        self.assertTrue(query["ok"], query)
        self.assertEqual(query["data"]["ticket"]["ticket_id"], ticket_id)
        self.assertEqual(query["data"]["total"], 1)

    def test_ticket_is_scoped_to_user(self) -> None:
        mismatch = execute_tool_v2(
            "ticket_create",
            {
                "title": "越权工单",
                "description": "requester_id 与登录用户不一致",
                "requester_id": "u2",
            },
            context={"user_id": "u1"},
        )
        self.assertFalse(mismatch["ok"])
        self.assertEqual(mismatch["error"]["code"], "TOOL_ARG_INVALID")

        created = execute_tool_v2(
            "ticket_create",
            {"title": "门禁故障", "description": "门禁无响应"},
            context={"user_id": "u1"},
        )
        ticket_id = created["data"]["ticket"]["ticket_id"]
        other = execute_tool_v2(
            "ticket_query",
            {"ticket_id": ticket_id},
            context={"user_id": "u2"},
        )
        self.assertFalse(other["ok"])
        self.assertEqual(other["error"]["code"], "TICKET_NOT_FOUND")

    def test_invalid_priority(self) -> None:
        result = execute_tool_v2(
            "ticket_create",
            {"title": "故障", "description": "描述", "priority": "critical"},
            context={"user_id": "u1"},
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "TOOL_ARG_INVALID")


if __name__ == "__main__":
    unittest.main()
