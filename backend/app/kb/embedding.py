"""向量化：可切换的 embedding 后端。

为什么要有两套
--------------
真实 embedding 需要一个 **OpenAI 兼容的 `/embeddings` 接口**
（通义 DashScope、硅基流动、智谱、OpenAI、公司内网网关都支持这个协议），
但组内联调和答辩演示时不一定有可用密钥。

所以这里提供：

| provider | 用途 | 质量 |
|---|---|---|
| `openai` | 真实向量化，生产/演示首选 | 语义检索 |
| `hash`   | 离线兜底：字符 n-gram 特征哈希 + L2 归一化 | 只保证"词面相近"，**不是语义检索** |

`auto`（默认）的判定：配齐 base_url + model + key 就走 `openai`，否则 `hash`。
`/api/kb/stats` 会把当前 provider 明确暴露出来，避免答辩时把 hash 当成真向量。

所有向量都会做 L2 归一化：Chroma 用 cosine 距离时，score = 1 - distance，
正好落在契约要求的 [0, 1] 区间。
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import time
from collections import Counter
from dataclasses import dataclass
from typing import Protocol

import httpx

from .config import KBConfig
from .errors import KBCode, KBError
from .models import EmbeddingInfo

logger = logging.getLogger(__name__)

_ALNUM = re.compile(r"[a-z0-9]+")
_CJK = re.compile(r"[\u4e00-\u9fff]+")

#: 重试策略：429 / 5xx / 网络超时
_RETRY_STATUS = {408, 429, 500, 502, 503, 504}
_MAX_ATTEMPTS = 3


class Embedder(Protocol):
    provider: str
    model: str
    dim: int
    remote: bool

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    if norm <= 0:
        fallback = [0.0] * len(vector)
        if fallback:
            fallback[0] = 1.0
        return fallback
    return [value / norm for value in vector]


def tokenize(text: str) -> list[str]:
    """中文字符二元组 + 英文/数字词，足够支撑离线兜底的词面相似度。"""
    lowered = text.lower()
    tokens = _ALNUM.findall(lowered)
    for run in _CJK.findall(lowered):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


class HashEmbedder:
    """确定性特征哈希（signed hashing trick）。

    优点：零依赖、零网络、同文本永远同向量 —— 单测和离线演示不会被网络拖垮。
    缺点：只能捕捉字面重合，同义改写检索不出来。生产环境必须换 `openai`。
    """

    remote = False

    def __init__(self, dim: int = 512) -> None:
        self.dim = dim
        self.provider = "hash"
        self.model = f"hash-bigram-{dim}"

    def _embed_one(self, text: str) -> list[float]:
        vector = [0.0] * self.dim
        counts = Counter(tokenize(text))
        for token, count in counts.items():
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8, person=b"kbembed").digest()
            value = int.from_bytes(digest, "big")
            index = value % self.dim
            sign = 1.0 if (value >> 63) & 1 else -1.0
            vector[index] += sign * (1.0 + math.log(count))
        return _normalize(vector)

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]


class OpenAIEmbedder:
    """OpenAI 兼容 `/embeddings` 客户端（httpx 同步，跑在后台线程里）。"""

    remote = True

    def __init__(self, *, base_url: str, model: str, api_key: str, timeout: float) -> None:
        self.provider = "openai"
        self.model = model
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout = timeout
        self.dim = 0

    @property
    def endpoint(self) -> str:
        return f"{self._base_url}/embeddings"

    def _post(self, batch: list[str]) -> list[list[float]]:
        payload = {"model": self.model, "input": batch, "encoding_format": "float"}
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}

        last_error = "未知错误"
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                response = httpx.post(
                    self.endpoint,
                    json=payload,
                    headers=headers,
                    timeout=self._timeout,
                )
            except httpx.TimeoutException:
                last_error = "请求超时"
            except httpx.HTTPError as exc:
                last_error = f"网络错误：{type(exc).__name__}"
            else:
                if response.status_code == 200:
                    try:
                        body = response.json()
                        items = sorted(body["data"], key=lambda item: item.get("index", 0))
                        return [list(item["embedding"]) for item in items]
                    except (KeyError, TypeError, ValueError) as exc:
                        raise KBError(
                            KBCode.KB_EMBEDDING_FAILED,
                            "embedding 服务返回结构不符合 OpenAI 协议",
                        ) from exc

                if response.status_code not in _RETRY_STATUS:
                    logger.warning(
                        "embedding 上游返回 %s：%s", response.status_code, response.text[:200]
                    )
                    if response.status_code in (401, 403):
                        raise KBError(
                            KBCode.KB_EMBEDDING_FAILED,
                            "embedding 鉴权失败，请检查 KB_EMBEDDING_API_KEY",
                        )
                    raise KBError(
                        KBCode.KB_EMBEDDING_FAILED,
                        f"embedding 服务返回 HTTP {response.status_code}",
                    )
                last_error = f"HTTP {response.status_code}"

            if attempt < _MAX_ATTEMPTS:
                time.sleep(0.5 * (2 ** (attempt - 1)))

        raise KBError(KBCode.KB_EMBEDDING_FAILED, f"embedding 调用失败（{last_error}）")

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = [self._normalize(item) for item in self._post(texts)]
        if len(vectors) != len(texts):
            raise KBError(KBCode.KB_EMBEDDING_FAILED, "embedding 返回条数与输入不一致")
        if vectors and not self.dim:
            self.dim = len(vectors[0])
        return vectors

    @staticmethod
    def _normalize(vector: list[float]) -> list[float]:
        return _normalize([float(value) for value in vector])


def get_embedder(cfg: KBConfig) -> Embedder:
    """按配置构造 embedding 后端。同一配置复用同一个实例（HTTP 连接池复用）。"""
    if cfg.embedding_provider == "openai":
        return OpenAIEmbedder(
            base_url=cfg.embedding_base_url,
            model=cfg.embedding_model,
            api_key=cfg.embedding_api_key,
            timeout=cfg.embedding_timeout,
        )
    return HashEmbedder(dim=cfg.hash_dim)


def embed_in_batches(embedder: Embedder, texts: list[str], batch_size: int) -> list[list[float]]:
    """分批向量化，返回与 `texts` 等长的向量列表。"""
    if not texts:
        return []
    vectors: list[list[float]] = []
    total = len(texts)
    for offset in range(0, total, batch_size):
        batch = texts[offset : offset + batch_size]
        vectors.extend(embedder.embed(batch))
        logger.info("向量化进度 %d/%d", min(offset + len(batch), total), total)
    if len(vectors) != total:
        raise KBError(KBCode.KB_EMBEDDING_FAILED, "向量数量与片段数量不一致")
    return vectors


@dataclass(frozen=True)
class EmbeddingSummary:
    provider: str
    model: str
    dim: int
    remote: bool

    def info(self) -> EmbeddingInfo:
        return EmbeddingInfo(provider=self.provider, model=self.model, dim=self.dim, remote=self.remote)


def describe_embedding(cfg: KBConfig) -> EmbeddingSummary:
    """不触网地描述当前 embedding 配置（hash 维度已知，openai 维度首次调用后才有）。"""
    embedder = get_embedder(cfg)
    return EmbeddingSummary(
        provider=embedder.provider,
        model=embedder.model,
        dim=embedder.dim,
        remote=embedder.remote,
    )
