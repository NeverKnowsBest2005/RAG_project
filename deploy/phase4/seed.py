"""Import active samples through the document API and reconcile old seed vectors."""
import time

import httpx

from backend.app import db_factory as db
from backend.app.retrieval_client import client_from_settings
from backend.app.sample_docs import samples


def main():
    db.init_db()
    index = client_from_settings()
    with httpx.Client(base_url="http://127.0.0.1:8000/", timeout=60) as api:
        for old, path, digest in samples():
            with path.open("rb") as src:
                doc = api.post("/api/documents",
                               files={"file": (path.name, src, "text/markdown")},
                               data={"department": "public"}, follow_redirects=True).raise_for_status().json()
            current = doc["doc_id"]
            for _ in range(120):
                doc = api.get("/api/documents/" + current).raise_for_status().json()
                if doc["status"] in ("ready", "failed"):
                    break
                time.sleep(1)
            if doc["status"] != "ready" or doc["sha256"] != digest or doc["department"] != "public":
                raise RuntimeError(f"Import incomplete for {old}")
            api.get("/api/documents/" + current + "/content").raise_for_status()
            counts = {item["doc_id"]: item["chunks"] for item in index.stats()["by_doc"]}
            if not counts.get(current) or counts[current] != doc["chunk_count"]:
                raise RuntimeError(f"Missing managed vectors for {current}")
            if old in counts and old != current and db.get_document(old) is None:
                if counts[old] != counts[current]:
                    raise RuntimeError(f"Different chunk counts for {old}, preserving both")
                index.delete_by_doc(old, kb_id="default")
            print(old, current, counts[current], "ready")


if __name__ == "__main__":
    main()
