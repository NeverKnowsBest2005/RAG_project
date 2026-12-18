"""成员四评测脚本：SKILL 命中率与 NPC 回写指标。"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.skills import SkillLoader
from npc.service import NpcService
from npc.store import InMemoryNpcStore, LocalGapStore


SKILL_SAMPLES = [
    ("年假怎么算？", "annual-leave"),
    ("工作满 3 年有几天年假？", "annual-leave"),
    ("年假可以折现吗？", "annual-leave"),
    ("报销需要哪些材料？", "expense-precheck"),
    ("差旅报销发票有什么要求？", "expense-precheck"),
    ("报销预审怎么弄？", "expense-precheck"),
    ("转人工", "npc-handoff"),
    ("打印机坏了，帮我转人工", "npc-handoff"),
    ("今天天气怎么样？", None),
    ("公司食堂几点开饭？", None),
]

NPC_SAMPLES = [
    ("年假怎么算？", True),
    ("报销需要哪些材料？", True),
    ("打印机坏了怎么办？", True),
    ("会议室怎么预约？", True),
    ("考勤异常怎么处理？", True),
    ("差旅住宿标准是多少？", True),
    ("发票抬头填错了怎么办？", True),
    ("股票期权怎么行权？", False),
    ("食堂几点开饭？", False),
    ("班车路线在哪里查？", False),
]


def main() -> None:
    loader = SkillLoader()
    skill_ok = 0
    skill_rows = []
    for question, expected in SKILL_SAMPLES:
        match = loader.best(question)
        actual = match.name if match else None
        ok = actual == expected
        skill_ok += int(ok)
        skill_rows.append(
            {
                "question": question,
                "expected": expected,
                "actual": actual,
                "score": round(match.score, 4) if match else 0.0,
                "ok": ok,
            }
        )

    with tempfile.TemporaryDirectory() as tmp:
        tickets = []

        def ticket_creator(question, user_id, npc_id):
            tickets.append(question)
            return {"ticket_no": f"TK-EVAL-{len(tickets):03d}"}

        service = NpcService(
            store=InMemoryNpcStore(),
            gap_store=LocalGapStore(Path(tmp) / "gaps"),
            ticket_creator=ticket_creator,
        )
        writeback_ok = 0
        latencies = []
        for index, (question, resolved) in enumerate(NPC_SAMPLES, start=1):
            started = time.perf_counter()
            try:
                service.record(
                    npc_id="general",
                    session_id="s-eval",
                    user_id="u-eval",
                    question=question,
                    answer="测试回答",
                    citations=[{"ref_id": 1}] if resolved else [],
                    resolved=resolved,
                    reason="ok" if resolved else "no_hit",
                    hit_count=1 if resolved else 0,
                )
                writeback_ok += 1
            except Exception:
                pass
            latencies.append((time.perf_counter() - started) * 1000)

    result = {
        "skill_total": len(SKILL_SAMPLES),
        "skill_hit": skill_ok,
        "skill_hit_rate": round(skill_ok / len(SKILL_SAMPLES), 4),
        "skill_rows": skill_rows,
        "npc_total": len(NPC_SAMPLES),
        "npc_writeback_ok": writeback_ok,
        "npc_writeback_rate": round(writeback_ok / len(NPC_SAMPLES), 4),
        "npc_ticket_count": len(tickets),
        "npc_ticket_rate": round(len(tickets) / len(NPC_SAMPLES), 4),
        "npc_avg_latency_ms": round(sum(latencies) / len(latencies), 3),
        "npc_max_latency_ms": round(max(latencies), 3),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
