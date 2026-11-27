"""MCP stdio client（M3-05）。

特点：
* 子进程启动 ``python -m mcp_server.server``，按 JSON-RPC 行协议通信；
* 工具列表缓存（默认 60 秒）；
* 单次超时、一次重试、连续 3 次失败后熔断 30 秒；
* ``MCPToolProvider`` 可直接作为 Agent 的 ToolProvider（与本地 provider 同构）。
"""

from __future__ import annotations

import json
import logging
import os
import queue
import shlex
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 8.0
DEFAULT_RETRIES = 1
FAILURE_THRESHOLD = 3
CIRCUIT_SECONDS = 30.0
TOOL_CACHE_SECONDS = 60.0


class MCPError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class MCPUnavailable(MCPError):
    def __init__(self, message: str) -> None:
        super().__init__("MCP_UNAVAILABLE", message)


class MCPTimeout(MCPError):
    def __init__(self, message: str) -> None:
        super().__init__("MCP_TIMEOUT", message)


class MCPToolClient:
    def __init__(
        self,
        *,
        command: list[str] | None = None,
        cwd: str | Path | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        retries: int = DEFAULT_RETRIES,
    ) -> None:
        self.command = command or self._default_command()
        self.cwd = Path(cwd or Path(__file__).resolve().parents[1])
        self.timeout = float(timeout)
        self.retries = max(0, int(retries))
        self._proc: subprocess.Popen[str] | None = None
        self._stdout_queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._stderr_tail: deque[str] = deque(maxlen=40)
        self._reader: threading.Thread | None = None
        self._stderr_reader: threading.Thread | None = None
        self._lock = threading.RLock()
        self._start_lock = threading.Lock()
        self._starting = False
        self._next_id = 0
        self._initialized = False
        self._tools_cache: list[dict[str, Any]] = []
        self._tools_cached_at = 0.0
        self._failures = 0
        self._circuit_until = 0.0

    @staticmethod
    def _default_command() -> list[str]:
        raw = os.getenv("MCP_SERVER_COMMAND", "").strip()
        if raw:
            return shlex.split(raw, posix=False)
        return [sys.executable, "-m", "mcp_server.server"]

    def __enter__(self) -> "MCPToolClient":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        with self._start_lock:
            if self._proc is not None and self._proc.poll() is None:
                return
            self._starting = True
            try:
                self._stdout_queue = queue.Queue()
                self._stderr_tail.clear()
                env = dict(os.environ)
                env.setdefault("PYTHONUNBUFFERED", "1")
                env.setdefault("PYTHONIOENCODING", "utf-8")
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                self._proc = subprocess.Popen(
                    self.command,
                    cwd=str(self.cwd),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=env,
                    creationflags=creationflags,
                )
                self._reader = threading.Thread(
                    target=self._read_stdout,
                    name="mcp-stdout",
                    daemon=True,
                )
                self._stderr_reader = threading.Thread(
                    target=self._read_stderr,
                    name="mcp-stderr",
                    daemon=True,
                )
                self._reader.start()
                self._stderr_reader.start()
                self._initialized = False
                try:
                    self._initialize()
                except Exception:
                    self.close()
                    raise
            finally:
                self._starting = False

    def _read_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        for line in proc.stdout:
            raw = line.strip()
            if not raw:
                continue
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                logger.warning("MCP 非 JSON 输出：%s", raw[:200])
                continue
            if isinstance(payload, dict):
                self._stdout_queue.put(payload)

    def _read_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        for line in proc.stderr:
            text = line.rstrip()
            if text:
                self._stderr_tail.append(text)
                logger.debug("MCP stderr: %s", text)

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        self._initialized = False
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2)
        except Exception:
            pass
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    if stream is not None:
                        stream.close()
                except Exception:
                    pass

    def __del__(self) -> None:  # pragma: no cover - 清理兜底
        try:
            self.close()
        except Exception:
            pass

    # -- transport ---------------------------------------------------------
    def _next_request_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def _write(self, payload: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise MCPUnavailable("MCP 子进程未启动")
        if proc.poll() is not None:
            raise MCPUnavailable("MCP 子进程已退出")
        try:
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise MCPUnavailable("MCP 连接已断开") from exc

    def _request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if time.time() < self._circuit_until:
            raise MCPUnavailable("MCP 熔断中，请稍后重试")

        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                with self._lock:
                    if self._proc is None:
                        if self._starting:
                            raise MCPUnavailable("MCP 正在初始化")
                        self.start()
                    request_id = self._next_request_id()
                    self._write(
                        {
                            "jsonrpc": "2.0",
                            "id": request_id,
                            "method": method,
                            "params": params or {},
                        }
                    )
                    response = self._read_response(request_id)
                self._failures = 0
                if "error" in response:
                    error = response.get("error") or {}
                    raise MCPError(
                        str(error.get("code") or "MCP_ERROR"),
                        str(error.get("message") or "MCP 调用失败"),
                    )
                result = response.get("result")
                if not isinstance(result, dict):
                    raise MCPError("MCP_ERROR", "MCP 返回结果格式异常")
                return result
            except (MCPUnavailable, MCPTimeout) as exc:
                # 传输层故障可重试；业务错误（MCPError 的其他子类）不重试。
                last_error = exc
                self._failures += 1
                self.close()
                if self._starting:
                    raise
                if self._failures >= FAILURE_THRESHOLD:
                    self._circuit_until = time.time() + CIRCUIT_SECONDS
                if attempt < self.retries:
                    time.sleep(0.1)
            except MCPError:
                raise
            except Exception as exc:
                last_error = exc
                self._failures += 1
                self.close()
                if self._failures >= FAILURE_THRESHOLD:
                    self._circuit_until = time.time() + CIRCUIT_SECONDS
                if attempt < self.retries:
                    time.sleep(0.1)
        raise MCPUnavailable(f"MCP 调用失败：{type(last_error).__name__ if last_error else 'unknown'}")

    def _read_response(self, request_id: int) -> dict[str, Any]:
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise MCPTimeout("MCP 响应超时")
            try:
                payload = self._stdout_queue.get(timeout=remaining)
            except queue.Empty as exc:
                raise MCPTimeout("MCP 响应超时") from exc
            if payload.get("id") == request_id:
                return payload
            # 忽略通知 / 其他请求的响应

    def _notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        with self._lock:
            if self._proc is None:
                self.start()
            self._write({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def _initialize(self) -> None:
        if self._initialized:
            return
        result = self._request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "rag-project", "version": "2.0"},
            },
        )
        self._initialized = True
        self._notify("notifications/initialized")
        logger.info("MCP 已连接：%s", result.get("serverInfo"))

    # -- API ---------------------------------------------------------------
    def list_tools(self, *, force: bool = False) -> list[dict[str, Any]]:
        now = time.monotonic()
        if not force and self._tools_cache and now - self._tools_cached_at < TOOL_CACHE_SECONDS:
            return list(self._tools_cache)
        result = self._request("tools/list")
        tools = result.get("tools")
        if not isinstance(tools, list):
            raise MCPError("MCP_ERROR", "tools/list 返回格式异常")
        self._tools_cache = [item for item in tools if isinstance(item, dict)]
        self._tools_cached_at = now
        return list(self._tools_cache)

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ctx = dict(context or {})
        meta = {
            "user_id": ctx.get("user_id") or "",
            "session_id": ctx.get("session_id") or "",
            "trace_id": ctx.get("trace_id") or "",
        }
        result = self._request(
            "tools/call",
            {"name": name, "arguments": arguments, "_meta": meta},
        )
        content = result.get("content")
        text = ""
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    text = str(item.get("text") or "")
                    break
        if text:
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    if result.get("isError") is True:
                        parsed["ok"] = False
                        parsed.setdefault(
                            "error",
                            {"code": "MCP_TOOL_ERROR", "message": text[:300]},
                        )
                    return parsed
            except json.JSONDecodeError:
                pass
        if result.get("isError") is True:
            return {
                "ok": False,
                "tool": name,
                "error": {"code": "MCP_TOOL_ERROR", "message": text or "MCP 工具调用失败"},
                "latency_ms": 0,
            }
        structured = result.get("structuredContent")
        return {
            "ok": True,
            "tool": name,
            "data": structured if isinstance(structured, dict) else {},
            "latency_ms": 0,
        }

    def read_resource(self, uri: str) -> dict[str, Any]:
        return self._request("resources/read", {"uri": uri})

    def stderr_tail(self) -> list[str]:
        return list(self._stderr_tail)


class MCPToolProvider:
    """与 agent.tool_router.ToolProvider 同构的 MCP provider。"""

    def __init__(self, client: MCPToolClient | None = None) -> None:
        self.client = client or get_mcp_client()

    def schemas(self) -> list[dict[str, Any]]:
        tools = self.client.list_tools()
        schemas = []
        for item in tools:
            name = item.get("name")
            if not isinstance(name, str):
                continue
            schemas.append(
                {
                    "type": "function",
                    "function": {
                        "name": name,
                        "description": item.get("description") or "",
                        "parameters": item.get("inputSchema") or {"type": "object", "properties": {}},
                    },
                }
            )
        return schemas

    def execute(self, name: str, args: dict, context: dict) -> dict:
        return self.client.call_tool(name, args, context)


_CLIENT: MCPToolClient | None = None
_CLIENT_LOCK = threading.Lock()


def get_mcp_client() -> MCPToolClient:
    global _CLIENT
    with _CLIENT_LOCK:
        if _CLIENT is None:
            timeout = float(
                os.getenv("MCP_TIMEOUT_SECONDS")
                or os.getenv("MCP_TIMEOUT")
                or str(DEFAULT_TIMEOUT)
            )
            _CLIENT = MCPToolClient(timeout=timeout)
        return _CLIENT


def reset_mcp_client() -> None:
    global _CLIENT
    with _CLIENT_LOCK:
        if _CLIENT is not None:
            _CLIENT.close()
        _CLIENT = None
