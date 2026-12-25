"""Rebuild chunks/vectors for ready uploads and the seed knowledge base (M4-07)."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ingestion.pipeline import IngestionError, ingest_document  # noqa: E402


def _seed_id(path: Path) -> str:
    try:
        head = path.read_text(encoding="utf-8")[:300]
        for line in head.splitlines():
            if line.strip().startswith("doc_id:"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return f"seed-{path.stem}"


def reindex_uploads(db_path: Path, data_dir: Path, limit: int) -> int:
    if not db_path.exists():
        return 0
    connection = sqlite3.connect(str(db_path))
    try:
        rows = connection.execute(
            "SELECT doc_id, doc_name, version, kb_id, mime FROM documents "
            "WHERE deleted_at IS NULL AND status='ready' ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        count = 0
        for doc_id, doc_name, version, kb_id, mime in rows:
            matches = list((data_dir / "uploads" / str(doc_id)).glob("original.*"))
            if not matches:
                print(f"skip {doc_id}: original file missing")
                continue
            result = ingest_document(
                doc_id=str(doc_id),
                doc_name=str(doc_name),
                path=matches[0],
                version=int(version or 1),
                data_dir=data_dir,
                kb_id=str(kb_id or "default"),
                mime=str(mime or ""),
            )
            connection.execute(
                "UPDATE documents SET chunk_count=?, embedding_model=?, updated_at=datetime('now') WHERE doc_id=?",
                (result.chunk_count, result.embedding_model, doc_id),
            )
            print(f"reindexed {doc_id}: {result.chunk_count} chunks")
            count += 1
        connection.commit()
        return count
    finally:
        connection.close()


def reindex_seed(seed_dir: Path, data_dir: Path) -> int:
    if not seed_dir.exists():
        return 0
    count = 0
    for path in sorted(seed_dir.glob("*")):
        if path.suffix.lower() not in {".md", ".txt", ".html", ".htm", ".pdf", ".docx"}:
            continue
        if "已废止" in path.name:
            continue
        try:
            result = ingest_document(
                doc_id=_seed_id(path),
                doc_name=path.name,
                path=path,
                data_dir=data_dir,
                kb_id="default",
                mime="text/markdown" if path.suffix.lower() == ".md" else "",
            )
        except IngestionError as exc:
            print(f"skip {path.name}: {exc.code}")
            continue
        print(f"seeded {path.name}: {result.chunk_count} chunks")
        count += 1
    return count


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(ROOT / "data"))
    parser.add_argument("--db", default="")
    parser.add_argument("--seed-dir", default=str(ROOT / "docs" / "knowledge_base" / "sample"))
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--no-seed", action="store_true")
    args = parser.parse_args()
    data_dir = Path(args.data_dir)
    db_path = Path(args.db) if args.db else data_dir / "app.db"
    total = reindex_uploads(db_path, data_dir, args.limit)
    if not args.no_seed:
        total += reindex_seed(Path(args.seed_dir), data_dir)
    print(f"done: {total} documents")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
