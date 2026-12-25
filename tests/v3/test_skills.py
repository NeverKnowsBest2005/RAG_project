from __future__ import annotations

import unittest
from pathlib import Path

from agent.skills import SkillLoader, SkillToolProvider
from agent.tool_router import ToolRouter, classify_intent
from agent.orchestrator_v2 import run_qa_v2
from tests.v2.test_agent_v2 import FakeLLM, FakeMessage, memory_context, tool_call
from tests.v2.test_agent_v2 import FakeProvider as AgentFakeProvider

ROOT = Path(__file__).resolve().parents[2]


class FakeProvider:
    def schemas(self):
        return [
            {"type": "function", "function": {"name": "kb_search", "parameters": {}}},
        ]

    def execute(self, name, args, context):
        return {"ok": True, "tool": name, "data": {"hits": [], "hit_count": 0}, "latency_ms": 1}


class SkillTests(unittest.TestCase):
    def setUp(self):
        self.loader = SkillLoader(ROOT / "docs" / "skills")

    def test_skills_loaded(self):
        self.assertEqual(self.loader.best("知识库接入规范").name, "kb-onboarding")
        self.assertEqual(
            {skill.name for skill in self.loader.skills},
            {"annual-leave", "expense-precheck", "npc-handoff", "kb-onboarding"},
        )

    def test_annual_leave_match(self):
        match = self.loader.best("年假怎么算？")
        self.assertIsNotNone(match)
        self.assertEqual(match.name, "annual-leave")
        self.assertGreaterEqual(match.score, 0.35)
        self.assertIn("年假", match.matched_keywords)
        self.assertFalse(match.truncated)
        self.assertEqual(match.source, "docs/skills/annual-leave/SKILL.md")

    def test_expense_match(self):
        match = self.loader.best("报销需要哪些材料？")
        self.assertEqual(match.name, "expense-precheck")

    def test_unrelated_question_no_skill(self):
        self.assertIsNone(self.loader.best("今天天气怎么样？"))

    def test_skill_injection_can_truncate(self):
        match = self.loader.best("年假怎么算？")
        injected = self.loader.inject(match, max_tokens=40)
        self.assertIn("技能：年假计算", injected)
        self.assertIn("已截断", injected)

    def test_skill_tool_provider(self):
        provider = SkillToolProvider(self.loader)
        loaded = provider.execute("skill_load", {"name": "annual-leave", "max_tokens": 300}, {})
        self.assertTrue(loaded["ok"])
        self.assertIn("年假", loaded["data"]["content"])

        listed = provider.execute("skill_list", {"query": "报销", "top_k": 3}, {})
        self.assertTrue(listed["ok"])
        self.assertEqual(listed["data"]["skills"][0]["name"], "expense-precheck")

        invalid = provider.execute("skill_load", {"name": "../secret"}, {})
        self.assertFalse(invalid["ok"])
        self.assertEqual(invalid["error"]["code"], "SKILL_NOT_FOUND")

    def test_run_qa_emits_skill_and_done_fields(self):
        llm = FakeLLM(
            [
                FakeMessage(tool_calls=[tool_call(args={"query": "年假 天数"})]),
                FakeMessage(content="年假 5 天。[1]"),
            ]
        )
        events = list(
            run_qa_v2(
                "年假怎么算？",
                memory_context=memory_context(),
                llm=llm,
                tool_provider=FakeProvider(),
                skill_loader=self.loader,
            )
        )
        names = [event.kind for event in events]
        self.assertIn("skill", names)
        skill_event = next(event.data for event in events if event.kind == "skill")
        self.assertEqual(skill_event["name"], "annual-leave")
        self.assertEqual(events[-1].data["skill_used"], "annual-leave")
        self.assertGreaterEqual(events[-1].data["tokens_saved"], 0)

    def test_citation_event_carries_skill(self):
        llm = FakeLLM(
            [
                FakeMessage(tool_calls=[tool_call(args={"query": "年假 天数"})]),
                FakeMessage(content="年假 5 天。[1]"),
            ]
        )
        events = list(
            run_qa_v2(
                "年假怎么算？",
                memory_context=memory_context(),
                llm=llm,
                tool_provider=AgentFakeProvider(),
                skill_loader=self.loader,
            )
        )
        citation = next(event for event in events if event.kind == "citation")
        self.assertEqual(citation.data["skill"], "annual-leave")
        self.assertTrue(citation.data["refs"])

    def test_skill_intent_and_router_schema(self):
        self.assertEqual(classify_intent("使用技能 年假计算").kind, "skill")
        router = ToolRouter(
            FakeProvider(),
            skill_provider=SkillToolProvider(self.loader),
        )
        names = {
            item["function"]["name"]
            for item in router.schemas_for(classify_intent("使用技能 年假计算"))
        }
        self.assertIn("skill_load", names)
        self.assertIn("kb_search", names)

        result = router.execute(
            "skill_load",
            {"name": "annual-leave"},
            {"user_id": "u1", "session_id": "s1"},
        )
        self.assertTrue(result["ok"])


if __name__ == "__main__":
    unittest.main()
