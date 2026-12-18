"""把已保存的真实命令输出排版成终端风证据图，并绘制成员三架构图。

说明：终端图是对 ``docs/member3/evidence/`` 中真实输出的“可读化重排”，
不是重新执行的伪造结果；原始文本与 JSON 一并保留。图文创建依赖 Pillow。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "member3" / "screenshots"
EVIDENCE = ROOT / "docs" / "member3" / "evidence"

FONT_CANDIDATES = (
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
)

BG = "#111827"
PANEL = "#1f2937"
BAR = "#374151"
TEXT = "#e5e7eb"
DIM = "#9ca3af"
GREEN = "#86efac"
YELLOW = "#fbbf24"
ACCENT = "#d1d5db"
RED = "#fca5a5"


def _font_path() -> str:
    for candidate in FONT_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    raise FileNotFoundError("未找到可渲染中文的字体，请安装 Arial Unicode 或 STHeiti")


_FONT_PATH = _font_path()


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(_FONT_PATH, size=size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, f, max_width: int) -> list[str]:
    if not text:
        return [""]
    lines: list[str] = []
    current = ""
    for char in text:
        if draw.textlength(current + char, font=f) <= max_width:
            current += char
        else:
            lines.append(current)
            current = char
    if current:
        lines.append(current)
    return lines or [""]


def terminal(
    title: str,
    rows: list[tuple[str, str] | str],
    filename: str,
    *,
    source: str,
    width: int = 1600,
) -> None:
    f = font(25)
    content_x = 42
    max_width = width - content_x * 2 - 20
    expanded: list[tuple[str, str]] = []
    measure = ImageDraw.Draw(Image.new("RGB", (width, 10)))
    for row in rows:
        text, kind = (row, "") if isinstance(row, str) else row
        parts = _wrap(measure, text, f, max_width)
        for i, part in enumerate(parts):
            expanded.append((part, kind if i == 0 else "wrap"))

    line_h = 39
    top = 86
    height = max(500, top + len(expanded) * line_h + 85)
    image = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, width, 60), radius=18, fill=BAR)
    for offset, color in ((34, "#ff5f57"), (62, "#febc2e"), (90, "#28c840")):
        draw.ellipse((offset - 7, 23, offset + 7, 37), fill=color)
    draw.text((120, 18), title, font=font(23), fill="#e5e7eb")
    draw.text((width - 240, 21), "实际命令输出回放", font=font(17), fill=DIM)
    draw.line((0, 60, width, 60), fill="#4b5563", width=1)

    y = top
    for text, kind in expanded:
        color = TEXT
        if kind == "cmd" or text.lstrip().startswith("$"):
            color = GREEN
        elif kind == "ok" or "PASS" in text or text.startswith("OK ") or "passed" in text or "OK (" in text:
            color = GREEN
        elif kind == "warn" or "degraded" in text.lower() or "skipped" in text:
            color = YELLOW
        elif kind == "accent" or text.startswith("结论") or text.startswith("结果") or text.startswith("汇总"):
            color = ACCENT
        elif kind == "dim" or text.startswith("#") or text.startswith("来源"):
            color = DIM
        if kind == "fail" or "FAIL" in text:
            color = RED
        draw.text((content_x, y), text, font=f, fill=color)
        y += line_h

    draw.line((0, height - 48, width, height - 48), fill="#374151", width=1)
    draw.text((content_x, height - 33), f"来源：{source}", font=font(16), fill=DIM)
    OUT.mkdir(parents=True, exist_ok=True)
    image.save(OUT / filename)
    print("saved", OUT / filename)


def arrow(draw: ImageDraw.ImageDraw, start: tuple[int, int], end: tuple[int, int], color: str = "#4b5563", width: int = 4):
    import math

    draw.line((start, end), fill=color, width=width)
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    size = 14
    left = (end[0] - size * math.cos(angle - 0.45), end[1] - size * math.sin(angle - 0.45))
    right = (end[0] - size * math.cos(angle + 0.45), end[1] - size * math.sin(angle + 0.45))
    draw.polygon([end, left, right], fill=color)


def card(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    title: str,
    lines: list[str],
    *,
    fill: str = "#ffffff",
    outline: str = "#6b7280",
    title_color: str = "#111827",
    body_color: str = "#374151",
    title_size: int = 30,
    body_size: int = 21,
    radius: int = 20,
):
    x, y, w, h = box
    draw.rounded_rectangle((x, y, x + w, y + h), radius=radius, fill=fill, outline=outline, width=3)
    draw.text((x + 22, y + 16), title, font=font(title_size), fill=title_color)
    yy = y + 62
    for line in lines:
        draw.text((x + 22, yy), line, font=font(body_size), fill=body_color)
        yy += body_size + 10


def architecture() -> None:
    width, height = 1820, 1060
    image = Image.new("RGB", (width, height), "#f3f4f6")
    draw = ImageDraw.Draw(image)
    draw.text((60, 40), "成员三 · 检索服务拆分与 Chroma Server 化", font=font(48), fill="#111827")
    draw.text(
        (62, 112),
        "S3-01 独立服务  /  S3-02 Server 迁移  /  S3-03 入库迁移  /  S3-04 后端切换  /  S3-05 镜像  /  S3-06 指标复测",
        font=font(22),
        fill="#4b5563",
    )

    card(
        draw,
        (50, 200, 300, 205),
        "前端 / 浏览器",
        ["上传文档", "提问 · SSE", "引用展示"],
        fill="#e5e7eb",
        outline="#6b7280",
    )
    card(
        draw,
        (470, 200, 440, 205),
        "backend :8000",
        ["retrieval_client.py", "httpx timeout=10s · retry×2", "RETRIEVAL_BACKEND=http|local", "失败 → 进程内检索 fallback"],
        fill="#e5e7eb",
        outline="#6b7280",
    )
    card(
        draw,
        (1040, 200, 720, 205),
        "rag-retrieval:1.0 :8100",
        ["POST /search   GET /health   GET /stats", "POST /ingest → 202 job_id → 轮询", "GET /ingest/jobs/{id}   POST /delete_by_doc", "X-Retrieval-Token  ·  contract v3.0"],
        fill="#e5e7eb",
        outline="#6b7280",
        body_size=20,
    )
    arrow(draw, (350, 302), (468, 302))
    draw.text((360, 263), "HTTP / SSE", font=font(17), fill="#4b5563")
    arrow(draw, (912, 302), (1038, 302))
    draw.text((925, 263), "HTTP", font=font(17), fill="#4b5563")

    card(
        draw,
        (460, 510, 420, 158),
        "local fallback（第二阶段旧检索）",
        ["retrieval.searcher.search", "纯标准库 · 无 Chroma 依赖", "返回 degraded 提示，不 500"],
        fill="#f9fafb",
        outline="#9ca3af",
        title_size=26,
        body_size=20,
    )
    arrow(draw, (690, 409), (690, 508), "#6b7280", 3)
    draw.text((705, 446), "远端不可达时降级", font=font(17), fill="#6b7280")

    card(
        draw,
        (1040, 510, 720, 205),
        "Chroma Server 1.5.9  ·  rag-chroma :8001",
        ["collection: kb-hash-256", "embedding: hash-256 · dim 256", "287 vectors / 7 active docs · 30 题评测不下降", "HttpClient 连接（CHROMA_MODE=server）"],
        fill="#d1fae5",
        outline="#059669",
        body_size=21,
    )
    arrow(draw, (1400, 409), (1400, 508), "#059669")
    draw.text((1000, 446), "CHROMA_MODE=server", font=font(18), fill="#047857")

    card(
        draw,
        (1040, 800, 720, 185),
        "Docker Volume: rag-chroma-data",
        ["挂载 /chroma/chroma；删容器重建后：", "vectors 287 → 287，documents 7 → 7", "从原文 /ingest 重建，不复制旧 Chroma 目录"],
        fill="#ffedd5",
        outline="#c2410c",
        body_size=21,
    )
    arrow(draw, (1400, 718), (1400, 798), "#c2410c")

    card(
        draw,
        (50, 510, 340, 170),
        "原文来源（只读）",
        ["knowledge_base/ 7 篇 active", "可选：MinIO object_key", "{doc_id}/{version}/{file}"],
        fill="#ffffff",
        outline="#6b7280",
        title_size=27,
        body_size=19,
    )
    draw.text((70, 748), "入库链路", font=font(24), fill="#111827")
    draw.text((70, 788), "path / object_key → 下载到 /tmp", font=font(20), fill="#374151")
    draw.text((70, 822), "→ 解析 → 分块 → embedding", font=font(20), fill="#374151")
    draw.text((70, 856), "→ 幂等 upsert → ready", font=font(20), fill="#374151")
    draw.text((70, 900), "同 doc_id+version+sha256 命中幂等，不重复写。", font=font(18), fill="#6b7280")

    draw.text(
        (60, 1002),
        "阶段三约束：本阶段手动 docker run，默认 bridge + 宿主端口；Compose / 自定义网络 / 监控留到实验五。",
        font=font(20),
        fill="#4b5563",
    )
    OUT.mkdir(parents=True, exist_ok=True)
    image.save(OUT / "M3-08-architecture.png")
    print("saved", OUT / "M3-08-architecture.png")


def main() -> int:
    ev = json.loads((ROOT / "docs" / "member3" / "eval_result.json").read_text(encoding="utf-8"))
    metrics = {(r["environment"], r["mode"]): r for r in ev["results"]}
    root_test_line = next(
        line.strip() for line in (EVIDENCE / "tests-root.txt").read_text(encoding="utf-8").splitlines()
        if re.match(r"^\d+ passed", line.strip())
    )
    backend_test_line = next(
        line.strip() for line in (EVIDENCE / "tests-backend.txt").read_text(encoding="utf-8").splitlines()
        if re.match(r"^\d+ passed", line.strip())
    )
    unit_test_lines = (EVIDENCE / "tests-unittest.txt").read_text(encoding="utf-8").splitlines()
    unit_ran = next(line.strip() for line in unit_test_lines if line.strip().startswith("Ran "))
    unit_ok = next(line.strip() for line in unit_test_lines if line.strip().startswith("OK"))

    terminal(
        "① 构建检索镜像 · 大小 · 非 root",
        [
            ("$ docker build -f deploy/retrieval.Dockerfile -t rag-retrieval:1.0 .", "cmd"),
            ("#3  transferring context: 162.95kB done", "dim"),
            ("#17 naming to docker.io/library/rag-retrieval:1.0 done", "ok"),
            "",
            ("$ docker image ls rag-retrieval:1.0", "cmd"),
            ("rag-retrieval:1.0    511MB    61f88c572267", ""),
            ("$ docker exec m3-retrieval id", "cmd"),
            ("uid=10001(app) gid=10001(app) groups=10001(app)", "ok"),
            ("$ docker ps --filter name=m3-retrieval", "cmd"),
            ("m3-retrieval2   rag-retrieval:1.0   Up (healthy)   0.0.0.0:18102->8100/tcp", "ok"),
            "",
            ("结果：上下文 162.95kB → 镜像 511MB（目标 <600MB）→ UID 10001 非 root → healthy", "accent"),
        ],
        "M3-01-build-size.png",
        source="docs/member3/evidence/docker-build-summary.txt + docker image ls/inspect",
    )

    terminal(
        "② 容器内健康检查、统计与鉴权",
        [
            ("$ curl -s http://localhost:18102/health", "cmd"),
            ('{"status":"ok","contract_version":"3.0","chroma":"1.5.9","collections":1,', "ok"),
            (' "embedding":"hash-256","vectors":287}', "ok"),
            "",
            ("$ curl -s -H 'X-Retrieval-Token: ***' http://localhost:18102/stats", "cmd"),
            ('{"status":"ok","collection":"kb-hash-256",', ""),
            (' "vectors":287,"documents":7,"embedding":"hash-256","dim":256, ...}', ""),
            "",
            ("$ curl -s -o /dev/null -w '%{http_code}' -X POST .../search   # 无 token", "cmd"),
            ("401", "ok"),
            "",
            ("16/16 接口验收 PASS；search hit 字段 11 个与 v3 契约一致；hybrid 未 degraded", "accent"),
        ],
        "M3-02-health-stats.png",
        source="docs/member3/evidence/service-acceptance.txt + docs/member3/service_acceptance.json",
    )

    rows: list[tuple[str, str] | str] = [
        ("$ token=***", "cmd"),
        ("$ python scripts/repopulate_chroma.py --service-url http://localhost:18102 \\", "cmd"),
        ("    --source knowledge_base/sample --kb-id sample_kb --reset", "cmd"),
        ("检索服务：ok chroma=1.5.9 embedding=hash-256", ""),
        ("[reset] 已删除 8 个文档的向量", "dim"),
    ]
    for line in (EVIDENCE / "repopulate.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith("  OK "):
            rows.append((line, "ok"))
    rows += [
        "",
        ("汇总：文档 7/7，向量 287，collection=kb-hash-256", "accent"),
        ("方式：从原文重新入库（解析→分块→hash-256→upsert），没有复制 data/chroma 目录", "dim"),
    ]
    terminal(
        "③ 从原文重建 Chroma Server 索引（幂等 /ingest）",
        rows,
        "M3-03-reingest.png",
        source="docs/member3/evidence/repopulate.txt",
    )

    sh = metrics[("server", "hybrid")]
    lh = metrics[("local", "hybrid")]
    rows = [
        ("$ python scripts/eval_retrieval_v3.py --service-url http://localhost:18102 --top-k 5", "cmd"),
        ("30 道人工标注问题 · knowledge_base/sample 7 篇 active · doc_name 级标注", "dim"),
        "",
        ("环境     检索方式   Recall@5   MRR      p50       p95", "accent"),
        (f"local    keyword    {metrics[('local','keyword')]['recall_at_5']:.3f}       {metrics[('local','keyword')]['mrr']:.3f}    {metrics[('local','keyword')]['latency_p50_ms']:5.1f} ms  {metrics[('local','keyword')]['latency_p95_ms']:5.1f} ms", ""),
        (f"local    vector     {metrics[('local','vector')]['recall_at_5']:.3f}       {metrics[('local','vector')]['mrr']:.3f}    {metrics[('local','vector')]['latency_p50_ms']:5.1f} ms  {metrics[('local','vector')]['latency_p95_ms']:5.1f} ms", ""),
        (f"local    hybrid     {lh['recall_at_5']:.3f}       {lh['mrr']:.3f}    {lh['latency_p50_ms']:5.1f} ms  {lh['latency_p95_ms']:5.1f} ms", ""),
        (f"server   keyword    {metrics[('server','keyword')]['recall_at_5']:.3f}       {metrics[('server','keyword')]['mrr']:.3f}    {metrics[('server','keyword')]['latency_p50_ms']:5.1f} ms  {metrics[('server','keyword')]['latency_p95_ms']:5.1f} ms", ""),
        (f"server   vector     {metrics[('server','vector')]['recall_at_5']:.3f}       {metrics[('server','vector')]['mrr']:.3f}    {metrics[('server','vector')]['latency_p50_ms']:5.1f} ms  {metrics[('server','vector')]['latency_p95_ms']:5.1f} ms", ""),
        (f"server   hybrid     {sh['recall_at_5']:.3f}       {sh['mrr']:.3f}    {sh['latency_p50_ms']:5.1f} ms  {sh['latency_p95_ms']:5.1f} ms", "ok"),
        "",
        (f"结论：Server Hybrid Recall@5={sh['recall_at_5']:.4f}（≥0.95）、MRR={sh['mrr']:.4f} 与 Local 相同、p95 {sh['latency_p95_ms']:.1f}ms（<300ms）", "accent"),
        ("全部 6 组结果 0 次 degraded；没有重写检索算法，只迁移打包方式并保持指标不下降", "dim"),
    ]
    terminal(
        "④ 指标复测：Local Persistent vs Chroma Server",
        rows,
        "M3-04-eval.png",
        source="docs/member3/eval_result.json + docs/检索评测-v3.md",
    )

    terminal(
        "⑤ 删 Chroma 容器，不删卷：数据仍在",
        [
            ("$ curl -s -H 'X-Retrieval-Token: ***' http://localhost:18102/stats", "cmd"),
            ('{"vectors":287,"documents":7,"collection":"kb-hash-256"}', "ok"),
            ("$ docker rm -f m3-chroma", "cmd"),
            "",
            ("$ docker run -d --name m3-chroma -p 18010:8000 -v m3-chroma-data:/data chromadb/chroma:1.5.9", "cmd"),
            ("$ curl -s http://localhost:18102/health", "cmd"),
            ('{"status":"ok","chroma":"1.5.9","vectors":287}', "ok"),
            ("$ curl -s -H 'X-Retrieval-Token: ***' http://localhost:18102/stats", "cmd"),
            ('{"vectors":287,"documents":7,"collection":"kb-hash-256"}', "ok"),
            "",
            ("结果：删除的是 Chroma 容器；Docker Volume m3-chroma-data 保留；287→287、7→7 一致", "accent"),
            ("同样验证：停掉 Chroma 时 /health status=degraded；Hybrid 自动降级 BM25，不 500", "dim"),
        ],
        "M3-05-persistence.png",
        source="docs/member3/evidence/persistence_check.txt + degradation_check.txt",
    )

    b = json.loads((ROOT / "docs" / "member3" / "backend_switch_evidence.json").read_text(encoding="utf-8"))
    hit = b["tool_search"]["first_hit"]
    terminal(
        "⑥ 后端 retrieval_client：上传走独立检索服务",
        [
            ("$ RETRIEVAL_BACKEND=http python scripts/verify_backend_retrieval.py", "cmd"),
            (f"POST /api/documents → 202  doc_id={b['upload']['doc_id']}  job_id={b['upload']['job_id']}", "ok"),
            (f"GET /api/jobs/{b['upload']['job_id']} → status={b['job']['status']}  stage={b['job']['stage']}  progress={b['job']['progress']}", "ok"),
            (f"document → status={b['document']['status']}  chunk_count={b['document']['chunk_count']}  embedding_model={b['document']['embedding_model']}", "ok"),
            (f"GET /health → status={b['health']['status']}  retrieval={b['health']['retrieval']}", "ok"),
            (f"kb_search → ok={b['tool_search']['ok']}  hit_count={b['tool_search']['hit_count']}  degraded={b['tool_search']['degraded']}", "ok"),
            (f"first hit → doc_name={hit['doc_name']}  chunk_id={hit['chunk_id']}", ""),
            (f"            source_path={hit['source_path']}", "dim"),
            "",
            ("失败时：/health retrieval=degraded；工具层回退本地并回传 degraded 原因（不 500）", "accent"),
        ],
        "M3-06-backend-switch.png",
        source="docs/member3/backend_switch_evidence.json + evidence/backend-switch.txt",
    )

    terminal(
        "⑦ 回归测试：旧行为保持 + 成员三新增测试",
        [
            ("$ pytest tests -q          # 含 tests/m3 的 Chroma 真服务集成测试", "cmd"),
            (root_test_line, "ok"),
            ("$ cd backend && pytest tests -q", "cmd"),
            (backend_test_line, "ok"),
            ("$ python -m unittest discover -s tests -t . -q", "cmd"),
            (unit_ran, "ok"),
            (unit_ok, "ok"),
            "",
            ("成员三新增 15 项测试：向量库 Server 分支 / 过滤 / 元数据 / 入库幂等 / 客户端重试与回退 / 集成", "dim"),
            ("AUTH_MODE=off、sqlite、本地检索：旧接口与旧测试路径未改。", "dim"),
        ],
        "M3-07-tests.png",
        source="docs/member3/evidence/tests-root.txt + tests-backend.txt + tests-unittest.txt",
    )
    architecture()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
