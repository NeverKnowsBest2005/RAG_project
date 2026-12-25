"""Host-only GitHub Issues bridge. Git credentials never enter Docker."""
import argparse
import hashlib
import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import httpx

OWNER = "NeverKnowsBest2005"
REPO = OWNER + "/RAG_project"
ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "data/github-bridge"
PREFIX = "docs/knowledge_base/sample/"
TAG = "<!-- rag4-reply:"
MENTION = "@机器人"


def github():
    token = os.getenv("RAG_GITHUB_TOKEN")
    if not token:
        proc = subprocess.run(["git", "credential", "fill"], cwd=ROOT, text=True,
            input=f"protocol=https\nhost=github.com\nusername={OWNER}\n\n",
            capture_output=True, timeout=20,
            env={**os.environ, "GCM_INTERACTIVE": "never", "GIT_TERMINAL_PROMPT": "0"})
        token = dict(s.split("=", 1) for s in proc.stdout.splitlines() if "=" in s).get("password")
    if not token:
        raise RuntimeError("GitHub authorization unavailable")
    return httpx.Client(base_url=f"https://api.github.com/repos/{REPO}/",
                        headers={"Authorization": "Bearer " + token,
                                 "Accept": "application/vnd.github+json"}, timeout=25)


def pages(client, path, **params):
    page = 1
    while True:
        items = client.get(path, params=dict(params, page=page, per_page=100)).raise_for_status().json()
        yield from items
        if len(items) < 100:
            return
        page += 1


def question(item):
    text = (item.get("title") or "") + "\n" + (item.get("body") or "")
    if (item["user"]["login"] != OWNER or item["user"]["type"] != "User"
            or item.get("pull_request") or TAG in text or MENTION not in text):
        return ""
    body = item.get("body") or ""
    if MENTION in body and body.replace(MENTION, "").strip():
        text = body
    return text.replace(MENTION, "").strip()[:1700]


def published(client):
    tree = client.get("git/trees/main", params={"recursive": 1}).raise_for_status().json()
    blobs = {x["path"][len(PREFIX):]: x["sha"] for x in tree["tree"]
             if x["type"] == "blob" and x["path"].startswith(PREFIX)
             and x["path"].endswith(".md") and "已废止" not in x["path"]}
    if not blobs:
        raise RuntimeError("No public sources")
    return tree["sha"], blobs


def compose(client, q):
    revision, blobs = published(client)
    with httpx.Client(trust_env=False, timeout=150) as local:
        result = local.post("http://127.0.0.1:8200/issues",
                            json={"body": MENTION + " " + q, "public_blobs": blobs}).raise_for_status().json()
    hits = result["retrieval"]["hits"]
    if not hits:
        return "🤖 知识库助手\n\n公开样例中没有找到足够依据，请补充问题或联系维护者。"
    # Only publish verbatim source lines. Never post arbitrary model output.
    parts = ["🤖 知识库助手 · 公开样例"]
    for h in hits[:2]:
        name = h["doc_name"]
        if name not in blobs or Path(name).name != name:
            raise RuntimeError("Unverified source")
        raw = (ROOT / PREFIX / name).read_bytes().replace(b"\r\n", b"\n")
        lo, hi = int(h["start_line"]), int(h["end_line"])
        lines = raw.decode("utf8").splitlines()
        if (hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest() != blobs[name]
                or "status: active" not in lines[:5] or not 1 <= lo <= hi <= len(lines)
                or h["text"].strip() != "\n".join(lines[lo-1:hi]).strip()):
            raise RuntimeError("Source mismatch")
        link = f"https://github.com/{REPO}/blob/{revision}/{PREFIX}{quote(name)}#L{h['start_line']}-L{h['end_line']}"
        excerpt = h["text"][:550].replace("@", "＠").replace("\n", "\n    ")
        parts.append(f"[{name}]({link})\n\n    {excerpt}")
    return "\n\n".join(parts)


def poll(client, since, publish):
    count = 0
    for issue in pages(client, "issues", state="open", since=since, sort="updated", direction="desc"):
        if "pull_request" in issue:
            continue
        number = int(issue["number"])
        path = f"issues/{number}/comments"
        comments = list(pages(client, path)) if issue["comments"] else []
        for event in [issue, *comments]:
            q = question(event)
            if not q:
                continue
            key = ("issue" if event is issue else "comment") + str(int(event["id"]))
            marker = f"{TAG}{key} -->"
            record = STATE / (key + ".json")
            if record.exists() or any(marker in (x.get("body") or "") and
                                      x["user"]["login"] == OWNER for x in comments):
                continue
            print("trigger", number, key, flush=True)
            if not publish:
                continue
            answer = compose(client, q)
            # Recheck state and ownership immediately before posting.
            current = client.get(f"issues/{number}").raise_for_status().json()
            source = current if event is issue else client.get(
                f"issues/comments/{int(event['id'])}").raise_for_status().json()
            if current["state"] != "open" or question(source) != q or "pull_request" in current:
                continue
            posted = client.post(path, json={"body": marker + "\n" + answer}).raise_for_status().json()
            record.write_text(json.dumps({"number": number, "reply": posted["id"]}))
            count += 1
    return count


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    STATE.mkdir(parents=True, exist_ok=True)
    cursor = STATE / "since.txt"
    while True:
        try:
            now = datetime.now(timezone.utc)
            since = cursor.read_text().strip() if cursor.exists() else (now-timedelta(days=1)).isoformat()
            with github() as client:
                info = client.get(f"https://api.github.com/repos/{REPO}").raise_for_status().json()
                if (info["full_name"] != REPO or info["private"] or not info["has_issues"]
                        or client.get("https://api.github.com/user").raise_for_status().json()["login"] != OWNER):
                    raise RuntimeError("Repository mismatch")
                print(now.isoformat(), "posted", poll(client, since, args.publish), flush=True)
            if args.publish:
                cursor.write_text((now-timedelta(minutes=2)).isoformat())
        except Exception as exc:
            if not args.watch:
                raise
            print("poll failed", type(exc).__name__, getattr(getattr(exc, "response", None), "status_code", ""), flush=True)
        if not args.watch:
            break
        time.sleep(60)


if __name__ == "__main__":
    main()
