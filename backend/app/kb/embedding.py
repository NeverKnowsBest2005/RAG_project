from __future__ import annotations

import hashlib
import logging
import math
import re
import time
from collections import Counter
from typing import Protocol

import httpx

from .config import KBConfig
from .errors import KBCode, KBError
from .models import EmbeddingInfo

logger = logging.getLogger(__name__)

_ALNUM = re.compile(r"[a-z0-9]+")
_CJK = re.compile(r"[\u4e00-\u9fff]+")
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
    lowered = text.lower()
    tokens = _ALNUM.findall(lowered)
    for run in _CJK.findall(lowered):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


class HashEmbedder:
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
                    self.endpoint, json=payload, headers=headers, timeout=self._timeout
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
                            KBCode.KB_EMBEDDING_FAILED, "embedding 服务返回结构不符合协议"
                        ) from exc

                if response.status_code not in _RETRY_STATUS:
                    logger.warning("embedding 上游返回 %s", response.status_code)
                    if response.status_code in (401, 403):
                        raise KBError(
                            KBCode.KB_EMBEDDING_FAILED, "embedding 鉴权失败，请检查密钥"
                        )
                    raise KBError(
                        KBCode.KB_EMBEDDING_FAILED, f"embedding 服务返回 HTTP {response.status_code}"
                    )
                last_error = f"HTTP {response.status_code}"

            if attempt < _MAX_ATTEMPTS:
                time.sleep(0.5 * (2 ** (attempt - 1)))

        raise KBError(KBCode.KB_EMBEDDING_FAILED, f"embedding 调用失败（{last_error}）")

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = [_normalize([float(value) for value in item]) for item in self._post(texts)]
        if len(vectors) != len(texts):
            raise KBError(KBCode.KB_EMBEDDING_FAILED, "embedding 返回条数与输入不一致")
        if vectors and not self.dim:
            self.dim = len(vectors[0])
        return vectors


def get_embedder(cfg: KBConfig) -> Embedder:
    if cfg.embedding_provider == "openai":
        return OpenAIEmbedder(
            base_url=cfg.embedding_base_url,
            model=cfg.embedding_model,
            api_key=cfg.embedding_api_key,
            timeout=cfg.embedding_timeout,
        )
    return HashEmbedder(dim=cfg.hash_dim)


def embed_in_batches(embedder: Embedder, texts: list[str], batch_size: int) -> list[list[float]]:
    if not texts:
        return []
    vectors: list[list[float]] = []
    for offset in range(0, len(texts), batch_size):
        vectors.extend(embedder.embed(texts[offset : offset + batch_size]))
    if len(vectors) != len(texts):
        raise KBError(KBCode.KB_EMBEDDING_FAILED, "向量数量与片段数量不一致")
    return vectors


def describe_embedding(cfg: KBConfig) -> EmbeddingInfo:
    embedder = get_embedder(cfg)
    return EmbeddingInfo(
        provider=embedder.provider,
        model=embedder.model,
        dim=embedder.dim,
        remote=embedder.remote,
    )
