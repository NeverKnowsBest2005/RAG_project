"""Embedding providers and content-hash cache (M4-03).

The default provider is dependency-free and deterministic, which keeps tests
and the course CI reproducible.  BGE and OpenAI-compatible providers are
optional adapters selected through environment variables.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path
from typing import Any, Protocol

_CJK = re.compile(r"[\u4e00-\u9fff]+")
_ALNUM = re.compile(r"[a-zA-Z0-9_]+")


class EmbeddingUnavailable(RuntimeError):
    pass


class EmbeddingProvider(Protocol):
    name: str
    dimension: int
    fingerprint: str

    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _tokens(text: str) -> list[str]:
    lowered = text.lower()
    out = _ALNUM.findall(lowered)
    for run in _CJK.findall(lowered):
        if len(run) == 1:
            out.append(run)
        else:
            out.extend(run[i : i + 2] for i in range(len(run) - 1))
    return out


class HashEmbeddingProvider:
    """Signed feature hashing; normalized vectors, no external dependency."""

    name = "hash"

    def __init__(self, dimension: int = 256) -> None:
        self.dimension = int(dimension)
        self.fingerprint = f"hash-{self.dimension}"

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vector = [0.0] * self.dimension
            for token in _tokens(text):
                digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
                raw = int.from_bytes(digest, "big")
                index = raw % self.dimension
                sign = 1.0 if (raw >> 63) & 1 else -1.0
                vector[index] += sign
            norm = math.sqrt(sum(value * value for value in vector)) or 1.0
            vectors.append([round(value / norm, 8) for value in vector])
        return vectors


class BGEProvider:
    """BGE via sentence-transformers; loaded lazily."""

    def __init__(self, model_name: str = "BAAI/bge-small-zh-v1.5") -> None:
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore
        except ImportError as exc:
            raise EmbeddingUnavailable("未安装 sentence-transformers，不能使用 BGE") from exc
        self._model = SentenceTransformer(model_name)
        self.name = "bge"
        self.model_name = model_name
        self.dimension = int(self._model.get_sentence_embedding_dimension())
        self.fingerprint = f"bge-{model_name.replace('/', '_')}-{self.dimension}"

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        vectors = self._model.encode(texts, normalize_embeddings=True, batch_size=32)
        return [[float(value) for value in vector] for vector in vectors]


class OpenAIEmbeddingProvider:
    """OpenAI-compatible ``/embeddings`` endpoint using only stdlib HTTP."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        dimension: int = 1024,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = (base_url or os.getenv("EMBEDDING_BASE_URL") or os.getenv("LLM_BASE_URL") or "").rstrip("/")
        self.model_name = model or os.getenv("EMBEDDING_MODEL") or "text-embedding-3-small"
        self.api_key = api_key or os.getenv("EMBEDDING_API_KEY") or os.getenv("LLM_API_KEY") or ""
        if not self.base_url:
            raise EmbeddingUnavailable("未配置 EMBEDDING_BASE_URL/LLM_BASE_URL")
        self.name = "openai"
        self.dimension = int(dimension)
        self.timeout = timeout
        self.fingerprint = f"openai-{self.model_name}-{self.dimension}"

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        import urllib.error
        import urllib.request

        payload = json.dumps({"model": self.model_name, "input": texts}).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/embeddings",
            data=payload,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise EmbeddingUnavailable(f"Embedding 请求失败：{exc}") from exc
        data = sorted(body.get("data", []), key=lambda item: int(item.get("index", 0)))
        vectors = [[float(value) for value in item["embedding"]] for item in data]
        if len(vectors) != len(texts):
            raise EmbeddingUnavailable("Embedding 返回数量与请求不一致")
        self.dimension = len(vectors[0]) if vectors else self.dimension
        return vectors


class EmbeddingCache:
    """Persistent content-hash cache; safe for concurrent single-process writers."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._data: dict[str, list[float]] = {}
        if self.path.exists():
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._data = {}

    def get_many(self, keys: list[str]) -> dict[str, list[float]]:
        return {key: self._data[key] for key in keys if key in self._data}

    def put_many(self, values: dict[str, list[float]]) -> None:
        if not values:
            return
        self._data.update(values)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)


def get_embedding_provider(
    name: str | None = None,
    *,
    dimension: int | None = None,
) -> EmbeddingProvider:
    selected = (name or os.getenv("EMBEDDING_PROVIDER") or "hash").lower()
    if selected in {"hash", "ci", "local-hash"}:
        return HashEmbeddingProvider(dimension or int(os.getenv("EMBEDDING_DIM", "256")))
    if selected == "bge":
        return BGEProvider(os.getenv("EMBEDDING_MODEL", "BAAI/bge-small-zh-v1.5"))
    if selected in {"openai", "api"}:
        return OpenAIEmbeddingProvider(dimension=dimension or int(os.getenv("EMBEDDING_DIM", "1024")))
    raise EmbeddingUnavailable(f"未知 EMBEDDING_PROVIDER：{selected}")


__all__ = [
    "EmbeddingCache",
    "EmbeddingProvider",
    "EmbeddingUnavailable",
    "HashEmbeddingProvider",
    "OpenAIEmbeddingProvider",
    "BGEProvider",
    "content_hash",
    "get_embedding_provider",
]
