from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from npc.agent import run_npc_qa
from npc.service import NpcError, NpcService
from npc.store import LocalGapStore, NpcGap, NpcInteraction, SQLiteNpcStore
from tests.v2.test_agent_v2 import (
    FakeLLM,
    FakeMessage,
    FakeProvider,
    memory_context,
    tool_call,
)


class NpcTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gap_dir = Path(self.tmp.name) / "gaps"
        self.tickets = []

    def tearDown(self):
        self.tmp.cleanup()

    def _service(self):
        def ticket_creator(question):
            self.tickets.append(question)
            return {"ticket_no": "TK-NPC-001"}

        return NpcService(
            gap_store=LocalGapStore(self.gap_dir),
            ticket_creator=ticket_creator,
        )

    def test_personas_loaded(self):
        service = self._service()
        ids = {persona.id for persona in service.list_personas()}
        self.assertEqual(ids, {"general", "hr", "it", "finance", "admin"})
        self.assertEqual(service.require("general").name, "通用助手")
        self.assertIn("HR 小助手", service.require("hr").name)
        with self.assertRaises(NpcError):
            service.require("unknown")

    def test_scope_boundary(self):
        service = self._service()
        self.assertTrue(service.is_out_of_scope("hr", "报销需要哪些材料？"))
        self.assertFalse(service.is_out_of_scope("hr", "年假怎么算？"))
        self.assertTrue(service.is_out_of_scope("finance", "打印机连不上"))
        self.assertFalse(service.is_out_of_scope("finance", "发票怎么开？"))

    def test_resolved_answer_writeback(self):
        service = self._service()
        llm = FakeLLM(
            [
                FakeMessage(tool_calls=[tool_call(args={"query": "年假 天数"})]),
                FakeMessage(content="年假 5 天。[1]"),
            ]
        )
        events = list(
            run_npc_qa(
                "年假怎么算？",
                memory_context=memory_context(),
                npc_id="hr",
                npc_service=service,
                llm=llm,
                tool_provider=FakeProvider(),
            )
        )
        names = [event.kind for event in events]
        self.assertIn("npc", names)
        self.assertEqual(names[-1], "done")
        self.assertEqual(events[-1].data["npc_id"], "hr")
        self.assertLess(names.index("npc"), names.index("done"))

        npc = next(event.data for event in events if event.kind == "npc")
        self.assertTrue(npc["resolved"])
        self.assertEqual(npc["npc_id"], "hr")
        self.assertIsInstance(npc["writeback_id"], int)
        self.assertEqual(len(service.store.interactions), 1)
        self.assertEqual(service.store.gaps, [])
        self.assertEqual(self.tickets, [])

    def test_unresolved_creates_ticket_and_gap(self):
        service = self._service()
        llm = FakeLLM(
            [
                FakeMessage(tool_calls=[tool_call(args={"query": "股票期权"})]),
                FakeMessage(content="无"),
            ]
        )
        events = list(
            run_npc_qa(
                "股票期权怎么行权？",
                memory_context=memory_context(),
                npc_id="finance",
                npc_service=service,
                llm=llm,
                tool_provider=FakeProvider(kb_hits=[]),
            )
        )
        npc = next(event.data for event in events if event.kind == "npc")
        self.assertFalse(npc["resolved"])
        self.assertEqual(npc["ticket_no"], "TK-NPC-001")
        self.assertEqual(self.tickets, ["股票期权怎么行权？"])
        self.assertEqual(service.store.interactions[0]["ticket_no"], "TK-NPC-001")

        self.assertEqual(len(service.store.gaps), 1)
        gap = service.store.gaps[0]
        self.assertEqual(gap["reason"], "no_hit")
        files = list(self.gap_dir.rglob("*.json"))
        self.assertEqual(len(files), 1)
        self.assertIn("股票期权怎么行权", files[0].read_text(encoding="utf-8"))

    def test_sqlite_store(self):
        path = Path(self.tmp.name) / "npc.db"
        store = SQLiteNpcStore(path)
        interaction = NpcInteraction(
            id=0,
            npc_id="it",
            session_id="s1",
            user_id="u1",
            question="打印机",
            answer="已建工单",
            resolved=True,
        )
        store.record_interaction(interaction)
        self.assertEqual(store.list_interactions("it")[0]["question"], "打印机")

        store.record_gap(
            NpcGap(id=0, npc_id="it", session_id="s1", question="打印机", reason="no_hit")
        )
        self.assertEqual(store.list_gaps("it")[0]["reason"], "no_hit")

    def test_local_gap_store(self):
        gap = NpcGap(
            id=1,
            npc_id="hr",
            session_id="s1",
            question="年假",
            reason="no_hit",
        )
        path = LocalGapStore(self.gap_dir).put(gap)
        self.assertTrue(Path(path).exists())


if __name__ == "__main__":
    unittest.main()
