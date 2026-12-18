"""MCP server/client 契约测试（M3-06）。"""

from __future__ import annotations

import os
import sys
import time
import unittest

from tests.v2.test_tools import ToolTestBase
from tools.function_calling import execute_tool_v2
from tools.mcp_client import (
    MCPError,
    MCPToolClient,
    MCPToolProvider,
    reset_mcp_client,
)


class MCPTests(ToolTestBase):
    def setUp(self) -> None:
        super().setUp()
        reset_mcp_client()

    def tearDown(self) -> None:
        reset_mcp_client()
        os.environ.pop("MCP_SERVER_COMMAND", None)
        super().tearDown()

    def test_stdio_tools_and_resource(self) -> None:
        client = MCPToolClient(timeout=10)
        try:
            names = [item["name"] for item in client.list_tools()]
            self.assertEqual(
                names,
                ["kb_get_document", "kb_search", "skill_list", "skill_load", "ticket_create", "ticket_query"],
            )
            search = client.call_tool("kb_search", {"query": "年假", "top_k": 1})
            self.assertTrue(search["ok"], search)
            self.assertIn("hits", search["data"])

            created = client.call_tool(
                "ticket_create",
                {
                    "title": "MCP 测试工单",
                    "description": "通过 stdio MCP 创建",
                    "request_id": "mcp-req-1",
                },
                {"user_id": "u-mcp"},
            )
            self.assertTrue(created["ok"], created)
            ticket_id = created["data"]["ticket"]["ticket_id"]

            queried = client.call_tool(
                "ticket_query",
                {"ticket_id": ticket_id},
                {"user_id": "u-mcp"},
            )
            self.assertTrue(queried["ok"], queried)
            self.assertEqual(queried["data"]["ticket"]["ticket_id"], ticket_id)

            doc_id = self.create_document()
            resource = client.read_resource(f"kb://documents/{doc_id}")
            self.assertTrue(resource["contents"])
            self.assertIn(doc_id, resource["contents"][0]["text"])

            with self.assertRaises(MCPError):
                client.read_resource("kb://documents/not-exist")
        finally:
            client.close()

    def test_registry_mcp_backend(self) -> None:
        created = execute_tool_v2(
            "ticket_create",
            {
                "title": "MCP 路径工单",
                "description": "registry 走 MCP backend",
                "request_id": "mcp-req-2",
            },
            context={"user_id": "u-mcp", "tool_backend": "mcp"},
        )
        self.assertTrue(created["ok"], created)
        self.assertEqual(created["tool"], "ticket_create")

        missing = execute_tool_v2(
            "ticket_query",
            {"ticket_id": "TKT-NOT-EXIST"},
            context={"user_id": "u-mcp", "tool_backend": "mcp"},
        )
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["error"]["code"], "TICKET_NOT_FOUND")

    def test_mcp_unavailable_falls_back_to_local(self) -> None:
        os.environ["MCP_SERVER_COMMAND"] = "definitely-not-a-real-command-xyz"
        reset_mcp_client()
        result = execute_tool_v2(
            "kb_search",
            {"query": "年假", "top_k": 1},
            context={"user_id": "u-mcp", "tool_backend": "mcp"},
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["data"]["mode"], "hybrid:search_v2")

    def test_client_restarts_after_child_exit(self) -> None:
        with MCPToolClient(timeout=5.0, retries=1) as client:
            proc = client._proc
            self.assertIsNotNone(proc)
            proc.kill()
            proc.wait(timeout=5)
            result = client.call_tool("kb_search", {"query": "年假"}, {"user_id": "u-mcp"})
            self.assertTrue(result["ok"], result)
            self.assertIsNotNone(client._proc)
            self.assertNotEqual(client._proc.pid, proc.pid)

    def test_start_failure_raises_without_deadlock(self) -> None:
        client = MCPToolClient(
            command=[sys.executable, "-c", "import sys; sys.exit(1)"],
            timeout=1.0,
            retries=1,
        )
        started = time.monotonic()
        try:
            with self.assertRaises(MCPError):
                client.start()
        finally:
            client.close()
        self.assertLess(time.monotonic() - started, 5.0)

    def test_provider_schemas(self) -> None:
        client = MCPToolClient(timeout=10)
        try:
            provider = MCPToolProvider(client)
            names = [item["function"]["name"] for item in provider.schemas()]
            self.assertEqual(
                names,
                ["kb_get_document", "kb_search", "skill_list", "skill_load", "ticket_create", "ticket_query"],
            )
        finally:
            client.close()


if __name__ == "__main__":
    unittest.main()
