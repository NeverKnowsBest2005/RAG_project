"""Resolve historical seed IDs only against matching, managed public documents."""
import hashlib
import os
from pathlib import Path

from . import db_factory as db


def samples():
    root = Path(__file__).resolve().parents[2] / "docs/knowledge_base/sample"
    for path in sorted(root.glob("*.md")):
        if path.is_symlink() or "已废止" in path.name:
            continue
        data = path.read_bytes()
        lines = data.decode("utf-8-sig").splitlines()
        if not lines or lines[0] != "---" or "---" not in lines[1:]:
            continue
        header = lines[1:lines.index("---", 1)]
        if "status: active" in header:
            for line in header:
                if line.startswith("doc_id: "):
                    yield line[8:].strip(), path, hashlib.sha256(data).hexdigest()
                    break


def resolve_document(doc_id):
    doc = db.get_document(doc_id)
    if doc is not None or os.getenv("READ_PUBLIC_SAMPLES") != "1" or doc_id.startswith("doc_"):
        return doc
    for seed_id, _, digest in samples():
        if seed_id == doc_id:
            match = db.find_by_sha("default", digest)
            if match and match.get("department") == "public":
                return match
    return None
