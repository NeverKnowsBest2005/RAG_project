"""S2-02 MySQL 数据层测试（需要 MySQL 容器，连不上自动 skip）。

覆盖三件最容易出错的事：
1. **14 张表** 是否都建出来（含 v3 新增 4 张与成员四的 npc_gaps）；
2. **软删唯一索引** 语义是否与 SQLite 部分索引一致（删掉的 sha 能重传）；
3. **rowid 缺失** 后消息顺序是否仍然稳定（改用自增 seq）。

另外两条“防漂移”用例：DDL 与 ``deploy/mysql/init/01_schema.sql`` 一致、
种子用户 id 与 LDAP 侧 ``stable_user_id()`` 一致。
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pymysql
import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]

TABLES = {
    "schema_meta",
    "documents",
    "document_versions",
    "ingest_jobs",
    "sessions",
    "messages",
    "preferences",
    "session_memories",
    "memory_settings",
    "users",
    "auth_events",
    "skill_loads",
    "npc_interactions",
    "npc_gaps",
}

STAMP = "2026-12-14T20:00:00+08:00"


def _document(doc_id: str = "doc_A", sha: str = "a" * 64) -> dict:
    return {
        "doc_id": doc_id,
        "kb_id": "default",
        "doc_name": "制度.md",
        "mime": "text/markdown",
        "size_bytes": 12,
        "sha256": sha,
        "version": 1,
        "status": "queued",
        "chunk_count": 0,
        "embedding_model": "",
        "error_code": None,
        "error_message": None,
        "created_at": STAMP,
        "updated_at": STAMP,
    }


def _job(doc_id: str = "doc_A", job_id: str = "job_A") -> dict:
    return {
        "job_id": job_id,
        "doc_id": doc_id,
        "status": "queued",
        "stage": "queued",
        "progress": 0,
        "attempts": 0,
        "error_code": None,
        "error_message": None,
        "created_at": STAMP,
        "updated_at": STAMP,
    }


def test_init_db_creates_all_tables(mysql_env) -> None:
    with mysql_env.connect() as conn:
        rows = conn.execute(
            "SELECT table_name AS t FROM information_schema.tables "
            "WHERE table_schema = DATABASE()"
        ).fetchall()
    assert {row["t"] for row in rows} == TABLES


def test_document_lifecycle(mysql_env) -> None:
    mysql_env.create_document_with_job(_document(), _job(), "uploads/doc_A/original.md")

    doc = mysql_env.get_document("doc_A")
    assert doc["doc_name"] == "制度.md"
    assert doc["status"] == "queued"
    assert doc["sha256_active"] == "a" * 64  # 生成列由 MySQL 计算

    assert mysql_env.find_by_sha("default", "a" * 64)["doc_id"] == "doc_A"

    items, total = mysql_env.list_documents(kb_id="default")
    assert total == 1 and items[0]["doc_id"] == "doc_A"

    updated = mysql_env.update_document("doc_A", status="ready", chunk_count=7)
    assert updated["status"] == "ready"
    assert updated["chunk_count"] == 7

    assert mysql_env.get_latest_job("doc_A")["job_id"] == "job_A"

    deleted = mysql_env.soft_delete_document("doc_A")
    assert deleted["status"] == "deleted"
    assert deleted["deleted_at"]
    assert mysql_env.list_documents()[1] == 0


def test_duplicate_active_document_rejected(mysql_env) -> None:
    """同一 kb 下未删除文档的 sha 必须唯一。"""
    mysql_env.create_document_with_job(_document("doc_A"), _job("doc_A"), "p")
    with pytest.raises(pymysql.err.IntegrityError):
        mysql_env.create_document_with_job(
            _document("doc_B"), _job("doc_B", "job_B"), "p"
        )


def test_soft_deleted_sha_can_be_reused(mysql_env) -> None:
    """软删后同一个文件可以重新上传——这是生成列唯一索引的核心收益。"""
    mysql_env.create_document_with_job(_document("doc_A"), _job("doc_A"), "p")
    mysql_env.soft_delete_document("doc_A")

    mysql_env.create_document_with_job(
        _document("doc_B"), _job("doc_B", "job_B"), "p"
    )
    assert mysql_env.get_document("doc_B")["sha256_active"] == "a" * 64
    assert mysql_env.list_documents()[1] == 1


def test_messages_keep_insertion_order(mysql_env) -> None:
    """MySQL 没有 rowid：同一秒写入的 3 条消息必须靠 seq 保序。"""
    mysql_env.create_session("demo-user", "测试会话", session_id="s_1")
    for index, text in enumerate(["第一句", "第二句", "第三句"]):
        mysql_env.create_message(f"m{index}", "s_1", "user", text)

    items, total = mysql_env.list_messages("s_1")
    assert total == 3
    assert [item["content"] for item in items] == ["第一句", "第二句", "第三句"]
    assert "seq" not in items[0]


def test_preferences_upsert_is_idempotent(mysql_env) -> None:
    mysql_env.upsert_preference("u1", "answer_style", "表格")
    mysql_env.upsert_preference("u1", "answer_style", "要点", source="inferred", confidence=0.6)

    items = mysql_env.list_preferences("u1")
    assert len(items) == 1
    assert items[0]["value"] == "要点"
    assert items[0]["source"] == "inferred"
    assert items[0]["confidence"] == pytest.approx(0.6)


def test_session_memory_and_settings(mysql_env) -> None:
    mysql_env.create_session("demo-user", "会话", session_id="s_2")
    mysql_env.upsert_session_memory(
        "s_2",
        summary="摘要",
        summary_tokens=12,
        summary_covered_message_id="m1",
        compressed=True,
        kept_turns=3,
    )
    stored = mysql_env.get_session_memory("s_2")
    assert stored["compressed"] is True
    assert stored["summary"] == "摘要"

    mysql_env.set_memory_settings("demo-user", inference_enabled=False)
    assert mysql_env.get_memory_settings("demo-user")["inference_enabled"] is False


def test_recover_interrupted_jobs(mysql_env) -> None:
    mysql_env.create_document_with_job(_document("doc_C"), _job("doc_C", "job_C"), "p")
    mysql_env.update_job("job_C", status="processing", stage="embedding")

    assert mysql_env.recover_interrupted_jobs() == 1
    job = mysql_env.get_job("job_C")
    assert job["status"] == "queued"
    assert job["error_code"] == "WORKER_RESTART"
    assert mysql_env.get_document("doc_C")["status"] == "queued"


# ----------------------------------------------------------------------
# 防漂移：文件与代码必须一致
# ----------------------------------------------------------------------
def test_schema_sql_matches_code(mysql_env) -> None:
    """``deploy/mysql/init/01_schema.sql`` 是给容器首启用的，
    必须与 ``db_mysql._SCHEMA_STATEMENTS`` 同源，否则“新库”和“老库”
    会长成两套结构。"""
    path = REPO_ROOT / "deploy" / "mysql" / "init" / "01_schema.sql"
    content = path.read_text(encoding="utf-8")

    def normalize(text: str) -> str:
        return re.sub(r"\s+", " ", text).strip().rstrip(";")

    normalized_file = normalize(content)
    for statement in mysql_env._SCHEMA_STATEMENTS:
        assert normalize(statement) in normalized_file


def test_seed_user_ids_match_ldap() -> None:
    """种子里的 user_id 必须等于 sha1(username)[:8]，否则 JWT 的 sub
    与 users 行对不上，``/api/auth/me`` 读不到 totp_enabled。"""
    path = REPO_ROOT / "deploy" / "mysql" / "init" / "02_seed.sql"
    text = path.read_text(encoding="utf-8")
    pairs = re.findall(r"\('(u_[0-9a-f]{8})', '([a-z]+)'", text)
    assert len(pairs) == 3, f"种子应有 3 个用户，实际 {pairs}"
    for user_id, username in pairs:
        expected = "u_" + hashlib.sha1(username.encode()).hexdigest()[:8]
        assert user_id == expected, f"{username} 的 user_id 应为 {expected}"
