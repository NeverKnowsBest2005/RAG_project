"""Fetch and verify Qwen2.5 0.5B GGUF into the model volume."""
import hashlib
from pathlib import Path

import httpx

digest = "c5396e06af294bd101b30dce59131a76d2b773e76950acc870eda801d3ab0515"
target = Path("/models/qwen.gguf")


def valid(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


if not target.exists() or not valid(target):
    tmp = target.with_suffix(".partial")
    url = "https://registry.ollama.ai/v2/library/qwen2.5/blobs/sha256:" + digest
    with httpx.stream("GET", url, follow_redirects=True, timeout=180) as response:
        response.raise_for_status()
        with tmp.open("wb") as out:
            for chunk in response.iter_bytes():
                out.write(chunk)
    if not valid(tmp):
        raise ValueError("Model checksum mismatch")
    tmp.replace(target)
