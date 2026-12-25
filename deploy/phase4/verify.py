"""Run from repository root with Python and httpx."""
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

web = "http://127.0.0.1:8080"
issues = "http://127.0.0.1:8200/issues"
cases = [
    ("年假申请须提前几个工作日", "HR-001", ["5", "五"]),
    ("财务审核通过后几个工作日内到账", "FIN-003", ["5", "五"]),
    ("上午上班午休开始午休结束下午下班共计打卡几次", "HR-002", ["4", "四"]),
]
client = httpx.Client(trust_env=False, timeout=150)
rows = []


def post(url, **payload):
    t = time.perf_counter()
    r = client.post(url, json=payload)
    r.raise_for_status()
    return r.json(), round(1000 * (time.perf_counter()-t))


for question, expected, numbers in cases:
    expected = client.get(web + "/api/documents/" + expected).raise_for_status().json()["doc_id"]
    result, ms = post(web + "/api/chat", question=question, stream=False, top_k=3)
    refs = result["refs"]
    rows.append(dict(question=question, expected=expected, elapsed_ms=ms,
                     rank=next((i for i,h in enumerate(refs,1) if h["doc_id"] == expected), None),
                     citations=[{k:h.get(k) for k in ("chunk_id","score","doc_name","start_line","end_line")} for h in refs],
                     answer=result["answer"], number_present=any(n in result["answer"] for n in numbers)))

checks = []
for q in [cases[0][0], "知识库接入规范", "火星基地发射窗口"]:
    item, ms = post(issues, body="@机器人 " + q)
    tid = item["ticket"]["ticket_id"]
    stored = client.get(issues + "/" + tid).raise_for_status().json()
    search = item["retrieval"]
    checks.append(dict(question=q, ticket_id=tid, reply=item["reply"], skill=item["skill"],
                       persisted=stored["resolution"] == item["reply"], elapsed_ms=ms,
                       generated=item["generated"], mode=search["mode"], search_ms=search["elapsed_ms"],
                       hits=[(h["chunk_id"],h["score"]) for h in search["hits"]]))

plain, _ = post(issues, body="普通工单，无机器人提及")
report = dict(utc=datetime.now(timezone.utc).isoformat(), chat=rows, issues=checks,
              no_mention_ignored=not plain["resolution"], kb_loaded=client.get(web+"/health").json()["kb_loaded"])
Path("docs/phase4-results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
assert all(r["rank"] and r["number_present"] for r in rows)
assert all(i["persisted"] and i["mode"] == "hybrid:remote" for i in checks)
assert checks[0]["generated"] and checks[1]["skill"] == "kb-onboarding"
assert "回滚索引" in checks[1]["reply"] and "5 个工作日" in checks[0]["reply"]
assert not checks[2]["generated"] and report["no_mention_ignored"] and report["kb_loaded"]
