"""NPC 缺口的 MinIO/S3 导出实现。

设置 ``GAP_STORE_BACKEND=s3`` 后由 ``NpcService.from_env`` 使用；
对象路径为 ``rag-exports/npc-gaps/{date}/{timestamp}_{id}.json``。
复用平台已有的 boto3 依赖；优先读取平台 ``S3_*`` 配置，同时兼容成员四的 ``MINIO_*`` 变量。
"""

from __future__ import annotations

import json
import os
import uuid

from npc.store import NpcGap


class MinIOGapStore:
    def __init__(
        self,
        *,
        endpoint: str,
        access_key: str,
        secret_key: str,
        bucket: str = "rag-exports",
        secure: bool = False,
        region: str = "us-east-1",
    ) -> None:
        self.endpoint = endpoint
        self.access_key = access_key
        self.secret_key = secret_key
        self.bucket = bucket
        self.secure = secure
        self.region = region

    @classmethod
    def from_env(cls) -> "MinIOGapStore":
        try:
            from backend.app.config import get_platform_settings

            platform = get_platform_settings()
        except Exception:
            platform = None

        endpoint = (
            os.getenv("MINIO_ENDPOINT")
            or os.getenv("S3_ENDPOINT")
            or (platform.s3_endpoint if platform else "")
            or "127.0.0.1:9000"
        )
        access_key = (
            os.getenv("MINIO_ACCESS_KEY")
            or os.getenv("MINIO_ROOT_USER")
            or os.getenv("S3_ACCESS_KEY")
            or (platform.s3_access_key if platform else "")
            or "minio"
        )
        secret_key = (
            os.getenv("MINIO_SECRET_KEY")
            or os.getenv("MINIO_ROOT_PASSWORD")
            or os.getenv("S3_SECRET_KEY")
            or (platform.s3_secret_key if platform else "")
            or "minio123"
        )
        return cls(
            endpoint=endpoint,
            access_key=access_key,
            secret_key=secret_key,
            bucket=os.getenv("GAP_S3_BUCKET") or "rag-exports",
            secure=os.getenv("MINIO_SECURE", "false").lower() in {"1", "true", "yes"},
            region=(platform.s3_region if platform else "") or "us-east-1",
        )

    def _client(self):
        import boto3

        endpoint = self.endpoint
        if not endpoint.startswith(("http://", "https://")):
            endpoint = f"{'https' if self.secure else 'http'}://{endpoint}"
        return boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=self.access_key,
            aws_secret_access_key=self.secret_key,
            region_name=self.region,
            use_ssl=self.secure,
        )

    def put(self, gap: NpcGap) -> str:
        client = self._client()
        try:
            client.head_bucket(Bucket=self.bucket)
        except Exception:
            client.create_bucket(Bucket=self.bucket)
        day = gap.created_at[:10].replace("-", "")
        stamp = gap.created_at[11:19].replace(":", "")
        name = f"npc-gaps/{day}/{stamp}_{uuid.uuid4().hex[:8]}_{gap.id}.json"
        payload = json.dumps(gap.to_dict(), ensure_ascii=False).encode("utf-8")
        client.put_object(
            Bucket=self.bucket,
            Key=name,
            Body=payload,
            ContentType="application/json",
        )
        return f"{self.bucket}/{name}"
