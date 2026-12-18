"""后端访问独立检索服务的客户端 + 一键回退本地检索（成员三 S3-04）。

环境变量：

* ``RETRIEVAL_BACKEND=local``（默认） → 完全保持第二阶段进程内检索；
* ``RETRIEVAL_BACKEND=http`` + ``RETRIEVAL_SERVICE_URL`` → 调 rag-retrieval；
* ``RETRIEVAL_BACKEND=http`` 但地址为空 → 打印告警并回落 local（契约 §7.2）。

HTTP 客户端超时默认 10s、重试 2 次（总共最多 3 次尝试）。搜索失败时回退到
第二阶段的进程内 ``retrieval.searcher``，返回体带非致命的 ``degraded`` 提示，
保证“检索容器挂了，聊天仍可用（非 500）”。入库任务则提供提交/轮询接口，
由 ``jobs.py`` 的非阻塞 worker 调用，避免把长任务塞进请求线程。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable

import httpx

from .config import Settings, get_settings

logger = logging.getLogger(__name__)

_REMOTE_BACKENDS = {"http", "remote", "service"}


class RetrievalServiceError(RuntimeError):
    """检索服务不可达、超时、返回错误或鉴权失败的统一异常。"""

    def __init__(
        self,
        message: str,
        *,
        code: str = "RETRIEVAL_UNAVAILABLE",
        status_code: int | None = None,
        retryable: bool = True,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.retryable = retryable


def _extract_error(response: httpx.Response) -> tuple[str, str]:
    try:
        payload = response.json()
    except Exception:
        payload = None
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            return str(err.get("code") or f"HTTP_{response.status_code}"), str(
                err.get("message") or response.text[:300]
            )
        detail = payload.get("detail")
        if isinstance(detail, dict):
            return str(detail.get("code") or f"HTTP_{response.status_code}"), str(
                detail.get("message") or response.text[:300]
            )
    return f"HTTP_{response.status_code}", (response.text or response.reason_phrase)[:300]


class RetrievalClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 10.0,
        retries: int = 2,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = float(timeout)
        self.retries = max(0, int(retries))
        self._client = client
        self._sleep = sleep

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        if not self.token:
            raise RetrievalServiceError(
                "未配置 RETRIEVAL_SERVICE_TOKEN，无法调用检索服务",
                code="RETRIEVAL_AUTH_MISSING",
                retryable=False,
            )
        headers = {"X-Retrieval-Token": self.token}
        last_error: RetrievalServiceError | None = None
        own_client = self._client is None
        client = self._client or httpx.Client(timeout=self.timeout)
        try:
            for attempt in range(self.retries + 1):
                try:
                    response = client.request(
                        method,
                        f"{self.base_url}{path}",
                        headers=headers,
                        timeout=self.timeout,
                        **kwargs,
                    )
                    if response.status_code in {429, 500, 502, 503, 504} and attempt < self.retries:
                        last_error = RetrievalServiceError(
                            f"检索服务暂时不可用：HTTP {response.status_code}",
                            code=f"HTTP_{response.status_code}",
                            status_code=response.status_code,
                        )
                        self._sleep(0.2 * (attempt + 1))
                        continue
                    if response.status_code >= 400:
                        code, message = _extract_error(response)
                        raise RetrievalServiceError(
                            f"检索服务返回 {response.status_code}（{code}）：{message}",
                            code=code,
                            status_code=response.status_code,
                            retryable=response.status_code >= 500,
                        )
                    data = response.json()
                    if not isinstance(data, dict):
                        raise RetrievalServiceError(
                            "检索服务返回的不是 JSON 对象", code="RETRIEVAL_BAD_RESPONSE", retryable=False
                        )
                    return data
                except RetrievalServiceError as exc:
                    if exc.status_code is not None or not exc.retryable:
                        raise
                    last_error = exc
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_error = RetrievalServiceError(
                        f"调用检索服务失败：{type(exc).__name__}: {exc}",
                        code="RETRIEVAL_UNAVAILABLE",
                    )
                except ValueError as exc:
                    raise RetrievalServiceError(
                        f"检索服务响应不是合法 JSON：{exc}", code="RETRIEVAL_BAD_RESPONSE", retryable=False
                    ) from exc
                if attempt < self.retries:
                    self._sleep(0.2 * (attempt + 1))
            assert last_error is not None
            raise last_error
        finally:
            if own_client:
                client.close()

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health")

    def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        kb_id: str = "default",
        mode: str = "hybrid",
        filters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/search",
            json={
                "query": query,
                "top_k": top_k,
                "kb_id": kb_id,
                "mode": mode,
                "filters": filters or {},
            },
        )

    def submit_ingest(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/ingest", json=payload)

    def get_ingest_job(self, job_id: str) -> dict[str, Any]:
        return self._request("GET", f"/ingest/jobs/{job_id}")

    def delete_by_doc(self, doc_id: str, kb_id: str = "default") -> dict[str, Any]:
        return self._request("POST", "/delete_by_doc", json={"doc_id": doc_id, "kb_id": kb_id})

    def stats(self) -> dict[str, Any]:
        return self._request("GET", "/stats")


def remote_enabled(settings: Settings | None = None) -> bool:
    cfg = settings or get_settings()
    return cfg.retrieval_backend in _REMOTE_BACKENDS and bool(cfg.retrieval_service_url)


def client_from_settings(settings: Settings | None = None, **kwargs: Any) -> RetrievalClient:
    cfg = settings or get_settings()
    return RetrievalClient(
        cfg.retrieval_service_url,
        cfg.retrieval_service_token,
        timeout=cfg.retrieval_timeout_seconds,
        retries=cfg.retrieval_retries,
        **kwargs,
    )


def _local_search(query: str, top_k: int) -> dict[str, Any]:
    """第二阶段的进程内检索：纯标准库，无 Chroma/解析器依赖。"""
    from retrieval.searcher import search as local_search

    return local_search(query, top_k)


def search(
    query: str,
    top_k: int = 5,
    *,
    kb_id: str = "default",
    mode: str = "hybrid",
    filters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """给 Agent 工具层调用的统一检索入口（失败自动回退，不抛异常）。"""
    cfg = get_settings()
    if not remote_enabled(cfg):
        return _local_search(query, top_k)
    try:
        return client_from_settings(cfg).search(
            query, top_k=top_k, kb_id=kb_id, mode=mode, filters=filters
        )
    except RetrievalServiceError as exc:
        logger.warning("检索服务不可用，回退进程内检索：%s", exc)
        try:
            result = _local_search(query, top_k)
        except Exception as local_exc:  # 极端情况下本地也没有可用索引
            return {
                "hits": [],
                "total": 0,
                "degraded": f"remote: {exc}; local: {type(local_exc).__name__}: {local_exc}",
                "took_ms": 0,
                "mode": "hybrid",
            }
        result = dict(result)
        result["degraded"] = str(exc)
        return result


def wait_for_ingest(
    job_id: str,
    *,
    timeout: float = 180.0,
    poll_interval: float = 0.5,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
    client: RetrievalClient | None = None,
) -> dict[str, Any]:
    """轮询远端 job 到终态；超时抛 RetrievalServiceError。

    ``progress_cb`` 每次收到新状态时调用，供 backend.jobs 回写 ingest_jobs。
    """
    c = client or client_from_settings()
    deadline = time.monotonic() + timeout
    last_sig: tuple[Any, ...] | None = None
    while True:
        job = c.get_ingest_job(job_id)
        sig = (job.get("status"), job.get("stage"), job.get("progress"), job.get("error"))
        if sig != last_sig:
            last_sig = sig
            if progress_cb is not None:
                progress_cb(job)
        if job.get("status") in {"succeeded", "failed"}:
            return job
        if time.monotonic() >= deadline:
            raise RetrievalServiceError(
                f"等待入库任务 {job_id} 超时（{timeout:.0f}s），最后状态："
                f"{job.get('status')}/{job.get('stage')}",
                code="RETRIEVAL_INGEST_TIMEOUT",
            )
        time.sleep(poll_interval)
