import httpx
from deploy.phase4 import github_bridge as gh


def test_owner_issue_comment_and_dedup(monkeypatch, tmp_path):
    monkeypatch.setattr(gh, "STATE", tmp_path)
    monkeypatch.setattr(gh, "compose", lambda _, q: "公开样例")
    owner = dict(login=gh.OWNER, type="User")
    issue = dict(id=123, number=2, state="open", comments=3, user=owner, title="@机器人 年假")
    comment = dict(id=321, user=owner, body="@机器人 体检")
    replies = []

    def send(req):
        if req.method == "POST":
            assert req.url.path == "/issues/2/comments"
            replies.append(req.content)
            return httpx.Response(201, json={"id": 42})
        data = {
            "/issues": [issue, dict(issue, pull_request={"url": "test"}, id=124)],
            "/issues/2": issue, "/issues/comments/321": comment,
            "/issues/2/comments": [comment, dict(comment, id=322, user=dict(login="other", type="User")),
                                   dict(comment, id=323, body=gh.TAG+" @机器人")],
        }
        return httpx.Response(200, json=data[req.url.path])

    with httpx.Client(base_url="https://example.invalid/", transport=httpx.MockTransport(send)) as c:
        assert gh.poll(c, "now", False) == 0
        assert gh.poll(c, "now", True) == 2
        assert gh.poll(c, "now", True) == 0
    assert len(replies) == 2


def test_reject_private_text():
    from deploy.phase4.issues import public_hit
    assert not public_hit({"doc_name": "internal.md"}, {})
    assert not public_hit({"doc_name": "../private.md"}, {"../private.md": "foo"})


def test_issue_title_and_public_retry(monkeypatch):
    from deploy.phase4 import issues
    q = gh.question(dict(title="bot", body="@机器人 公司的年假是如何安排的？",
                         user=dict(login=gh.OWNER, type="User")))
    assert q == "公司的年假是如何安排的？"
    monkeypatch.setattr(issues, "public_hit", lambda h, blobs: h["chunk_id"] in blobs)
    def search(name, query, top_k):
        return {"hits": [{"chunk_id": "private", "score": 1},
                         {"chunk_id": query, "score": 0.29 if query == q else 1}]}
    allowed = {q, "带薪年假", "年假申请"}
    assert [h["chunk_id"] for h in issues.search_issue(search, q, allowed)["hits"]] == ["带薪年假", "年假申请"]
