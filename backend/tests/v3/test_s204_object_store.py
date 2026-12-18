"""S2-04 对象存储测试。

分三层，从便宜到贵：
1. **local 后端**：行为必须与 v2.0 完全一致（``data/uploads/{doc_id}/original.*``）；
2. **s3 后端**：直接对 MinIO 做 put/get/stat/list/delete_prefix；
3. **接口联动**：上传 → 对象进 bucket → 入库线程从对象存储取原文 → 删除清对象。
   第 3 层才是真正验证“改造没破坏链路”的用例。
"""

from __future__ import annotations

import time

import pytest


def test_local_store_roundtrip(tmp_path, env) -> None:
    with env(STORAGE_BACKEND="local", APP_DATA_DIR=str(tmp_path / "data")):
        from app.object_store import get_storage, original_key

        store = get_storage()
        store.put_bytes("doc_a/original.md", b"# hi")

        # 物理布局保持不变：旧测试与 bind 挂载都依赖这个路径
        assert (tmp_path / "data" / "uploads" / "doc_a" / "original.md").is_file()
        assert store.get_bytes("doc_a/original.md") == b"# hi"
        assert store.stat("doc_a/original.md").size == 4
        assert original_key("doc_a") == "doc_a/original.md"
        assert store.local_path("doc_a/original.md") is not None

        assert store.delete_prefix("doc_a") == 1
        assert not (tmp_path / "data" / "uploads" / "doc_a").exists()
        assert store.stat("doc_a/original.md") is None


def test_local_store_rejects_path_traversal(tmp_path, env) -> None:
    with env(STORAGE_BACKEND="local", APP_DATA_DIR=str(tmp_path / "data")):
        from app.object_store import StorageError, get_storage

        with pytest.raises(StorageError) as exc:
            get_storage().get_bytes("../../etc/passwd")
        assert exc.value.code == "OBJECT_KEY_INVALID"


def test_local_store_missing_object(tmp_path, env) -> None:
    with env(STORAGE_BACKEND="local", APP_DATA_DIR=str(tmp_path / "data")):
        from app.object_store import StorageError, get_storage

        with pytest.raises(StorageError) as exc:
            get_storage().get_bytes("doc_x/original.md")
        assert exc.value.code == "OBJECT_NOT_FOUND"


# ----------------------------------------------------------------------
# MinIO
# ----------------------------------------------------------------------
def test_s3_roundtrip(s3_env) -> None:
    from app.object_store import get_storage

    store = get_storage()
    store.put_bytes("doc_s3/original.txt", b"hello minio")

    stat = store.stat("doc_s3/original.txt")
    assert stat is not None and stat.size == 11
    assert store.get_bytes("doc_s3/original.txt") == b"hello minio"
    assert [item.key for item in store.list("doc_s3/")] == ["doc_s3/original.txt"]
    assert store.local_path("doc_s3/original.txt") is None

    # materialize：S3 对象要能落成本地临时文件供解析器读取
    path, is_temp = store.materialize("doc_s3/original.txt")
    assert is_temp is True
    assert path.read_bytes() == b"hello minio"
    path.unlink()

    assert store.delete_prefix("doc_s3") == 1
    assert store.stat("doc_s3/original.txt") is None


def test_s3_health(s3_env) -> None:
    from app.object_store import get_storage

    assert get_storage().health() == "ok"


# ----------------------------------------------------------------------
# 接口联动
# ----------------------------------------------------------------------
def _wait_document(client, doc_id: str, status: str = "ready", timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    last: dict = {}
    while time.monotonic() < deadline:
        last = client.get(f"/api/documents/{doc_id}").json()
        if last.get("status") == status:
            return last
        time.sleep(0.1)
    raise AssertionError(f"文档未到达 {status}，最后状态 {last}")


def test_upload_ingest_and_delete_through_minio(s3_env) -> None:
    from fastapi.testclient import TestClient

    from app.main import app
    from app.object_store import get_storage

    store = get_storage()
    with TestClient(app) as client:
        created = client.post(
            "/api/documents",
            files={"file": ("制度.md", b"# t\n\nline2\nline3", "text/markdown")},
        )
        assert created.status_code == 202
        doc_id = created.json()["doc_id"]

        # 1) 原文件必须已经在 bucket 里，而不是本地磁盘
        keys = [item.key for item in store.list(f"{doc_id}/")]
        assert keys == [f"{doc_id}/original.md"]

        # 2) 入库线程通过 materialize 取原文，能正常切块
        ready = _wait_document(client, doc_id)
        assert ready["chunk_count"] >= 1

        # 3) 下载仍走 backend 代理（S3 不暴露预签名 URL）
        content = client.get(f"/api/documents/{doc_id}/content").json()
        assert "line2" in content["text"]

        # 4) 删除后对象必须消失
        assert client.delete(f"/api/documents/{doc_id}").status_code == 202
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and store.list(f"{doc_id}/"):
            time.sleep(0.1)
        assert store.list(f"{doc_id}/") == []


def test_upload_returns_503_when_storage_down(tmp_path, env) -> None:
    """MinIO 挂掉时上传必须报 503，而不是 500 或静默成功。"""
    from fastapi.testclient import TestClient

    from app.main import app

    with env(
        STORAGE_BACKEND="s3",
        S3_ENDPOINT="http://127.0.0.1:1",
        S3_ACCESS_KEY="x",
        S3_SECRET_KEY="y",
        S3_BUCKET="down",
        APP_DATA_DIR=str(tmp_path / "data"),
    ):
        with TestClient(app) as client:
            response = client.post(
                "/api/documents",
                files={"file": ("制度.md", b"# t\n", "text/markdown")},
            )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "STORAGE_UNAVAILABLE"
