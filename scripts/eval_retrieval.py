"""Run the 30-question Recall@5/MRR retrieval evaluation (M4-07)."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ingestion.pipeline import IngestionError, ingest_document  # noqa: E402
from retrieval.hybrid import search_v2  # noqa: E402


def _seed_id(path: Path) -> str:
    try:
        for line in path.read_text(encoding="utf-8")[:300].splitlines():
            if line.strip().startswith("doc_id:"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return f"seed-{path.stem}"


def ingest_seed(seed_dir: Path, data_dir: Path) -> int:
    count = 0
    for path in sorted(seed_dir.glob("*")):
        if path.suffix.lower() not in {".md", ".txt"} or "已废止" in path.name:
            continue
        try:
            ingest_document(
                doc_id=_seed_id(path),
                doc_name=path.name,
                path=path,
                data_dir=data_dir,
                kb_id="default",
            )
            count += 1
        except IngestionError as exc:
            print(f"skip {path.name}: {exc.code}")
    return count


def evaluate(cases: list[dict[str, str]], data_dir: Path, mode: str) -> dict[str, Any]:
    recalls = 0
    reciprocal = 0.0
    details: list[dict[str, Any]] = []
    for case in cases:
        result = search_v2(case["query"], top_k=5, data_dir=data_dir, mode=mode)
        names = [str(hit.get("doc_name") or "") for hit in result["hits"]]
        rank = names.index(case["doc"]) + 1 if case["doc"] in names else 0
        recalls += 1 if rank else 0
        reciprocal += 1.0 / rank if rank else 0.0
        details.append({"id": case["id"], "query": case["query"], "rank": rank, "hits": names})
    total = max(1, len(cases))
    return {
        "mode": mode,
        "recall_at_5": round(recalls / total, 4),
        "mrr": round(reciprocal / total, 4),
        "n": len(cases),
        "details": details,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--questions", default=str(ROOT / "tests" / "fixtures" / "retrieval_questions_v2.json"))
    parser.add_argument("--seed-dir", default=str(ROOT / "docs" / "knowledge_base" / "sample"))
    parser.add_argument("--data-dir", default="")
    parser.add_argument("--json", default="")
    args = parser.parse_args()
    cases = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    temporary = None
    if args.data_dir:
        data_dir = Path(args.data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
    else:
        temporary = tempfile.TemporaryDirectory()
        data_dir = Path(temporary.name) / "data"
    try:
        seeded = ingest_seed(Path(args.seed_dir), data_dir)
        print(f"seeded {seeded} documents into {data_dir}")
        report = {
            "seeded": seeded,
            "bm25": evaluate(cases, data_dir, "bm25"),
            "hybrid": evaluate(cases, data_dir, "hybrid"),
        }
        print(f"BM25  Recall@5={report['bm25']['recall_at_5']}  MRR={report['bm25']['mrr']}")
        print(f"Hybrid Recall@5={report['hybrid']['recall_at_5']}  MRR={report['hybrid']['mrr']}")
        if args.json:
            Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0
    finally:
        if temporary is not None:
            temporary.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
