"""编排挂载点（v1.3）：把成员五的 Agent 接进后端。

历史背景（为什么长这个样子）
----------------------------
1. **原来根本没接 Agent**：`run_qa` 直接调 `llm.stream_chat`，流里没有
   `tool_call` / `tool_result`，真实模式下引用恒为空。
2. **同步/异步不匹配**：`agent.orchestrator.run_qa` 是**同步生成器**，
   而这里是 async 生成器。直接在 async 里迭代会阻塞事件循环（并发退化成串行），
   所以把它搬到工作线程，通过队列回传事件。
3. 成员三的工具模块（`tools/`）已交付，Agent 直接 `from tools import function_calling`，
   **不再需要注入任何替身**。

事件映射
--------
    Agent 产出            →  QaEvent.kind
    token                 →  chunk(content)
    citation              →  citation(refs)
    tool_call             →  tool_call
    tool_result           →  tool_result
    error（非致命）        →  error
    done                  →  done

致命错误（LLM_TIMEOUT / LLM_UPSTREAM_ERROR）以 `LLMError` 抛出，
由 `main.py` 的异常处理转成 `event: error {fatal: true}`。
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
from collections.abc import AsyncIterator, Iterator, Sequence
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .config import get_settings
from .errors import ErrorCode, LLMError
from .schemas import CitationRef, Message, QaEvent, StreamChunk

logger = logging.getLogger(__name__)

#: backend/app/agent_bridge.py → 仓库根目录（agent/ 与 tests/ 都在这一层）
_REPO_ROOT = Path(__file__).resolve().parents[2]

#: 队列结束标记
_END: tuple[str, Any] = ("end", None)

_ORCHESTRATOR: Any = None

#: Agent 抛出的错误码 → 后端错误码
_CODE_ALIASES: dict[str, ErrorCode] = {
    "EMPTY_QUESTION": ErrorCode.EMPTY_QUESTION,
    "QUESTION_TOO_LONG": ErrorCode.QUESTION_TOO_LONG,
    "INVALID_PARAMS": ErrorCode.INVALID_PARAMS,
    "LLM_AUTH_ERROR": ErrorCode.LLM_AUTH_ERROR,
    "LLM_RATE_LIMIT": ErrorCode.LLM_RATE_LIMIT,
    "LLM_TIMEOUT": ErrorCode.LLM_TIMEOUT,
    "LLM_UPSTREAM_ERROR": ErrorCode.LLM_UPSTREAM_ERROR,
}


# =============================================================================
# 一、装配 Agent
# =============================================================================


def _ensure_repo_root_on_path() -> None:
    root = str(_REPO_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)


def _load_orchestrator() -> Any:
    _ensure_repo_root_on_path()

    # 成员五把 agent 包拍平了：`agent/orchestrator.py` 是**模块**，不是包。
    # 所以是 `import agent.orchestrator as orchestrator`，而不是
    # `from agent.orchestrator import orchestrator`（后者会去找模块里的同名属性）。
    # 这里**不再**回落到旧的 agent/agent/orchestrator.py —— 静默跑旧代码比直接报错更危险。
    #
    # 工具模块（成员三）已经交付在 tools/，orchestrator 直接 `from tools import
    # function_calling`，不再需要注入替身。
    import agent.orchestrator as orchestrator

    # 没有密钥时，用内置模型替身，否则 Agent 一调模型就抛异常，链路根本走不通。
    # orchestrator 里是 `from ._env import chat, iter_chat`，在模块命名空间绑定了这两个名字，
    # 所以要替换的是 orchestrator.chat / orchestrator.iter_chat，不是 _env 里的。
    if get_settings().is_mock:
        from .agent_mock_llm import chat as mock_chat
        from .agent_mock_llm import iter_chat as mock_iter_chat

        orchestrator.chat = mock_chat
        orchestrator.iter_chat = mock_iter_chat
        logger.warning(
            "未配置大模型密钥，Agent 使用内置模型替身："
            "答案由检索到的原文拼接，逐段流式输出（段间延迟由 LLM_MOCK_TOKEN_DELAY_MS 控制）。"
        )
    return orchestrator


def _orchestrator() -> Any:
    global _ORCHESTRATOR
    if _ORCHESTRATOR is None:
        _ORCHESTRATOR = _load_orchestrator()
    return _ORCHESTRATOR


# =============================================================================
# 一·二、Agent v2（memory / 多轮）装配
# =============================================================================

_ORCHESTRATOR_V2: Any = None


def _load_orchestrator_v2() -> Any:
    _ensure_repo_root_on_path()
    import agent.orchestrator_v2 as orchestrator_v2

    return orchestrator_v2


def _orchestrator_v2() -> Any:
    global _ORCHESTRATOR_V2
    if _ORCHESTRATOR_V2 is None:
        _ORCHESTRATOR_V2 = _load_orchestrator_v2()
    return _ORCHESTRATOR_V2


class _MockAgentLLM:
    """把 backend 的 mock 函数包成 Agent v2 需要的 chat/iter_chat 对象。"""

    @staticmethod
    def chat(messages, **kwargs):
        from .agent_mock_llm import chat as mock_chat

        return mock_chat(messages, **kwargs)

    @staticmethod
    def iter_chat(messages, **kwargs):
        from .agent_mock_llm import iter_chat as mock_iter_chat

        return mock_iter_chat(messages, **kwargs)


class _BackendAgentLLM:
    """使用 backend 的 LLM_* 配置，而不是让 Agent 再读一套环境变量。"""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._client: Any = None
        self.model = self._settings.model

    def _get_client(self) -> Any:
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(
                api_key=self._settings.api_key,
                base_url=self._settings.base_url,
                timeout=self._settings.timeout,
            )
        return self._client

    def chat(self, messages, **kwargs):
        from agent import _env

        return _env.chat(
            messages,
            client=self._get_client(),
            model=self.model,
            **kwargs,
        )

    def iter_chat(self, messages, **kwargs):
        from agent import _env

        return _env.iter_chat(
            messages,
            client=self._get_client(),
            model=self.model,
            **kwargs,
        )


def _agent_llm() -> Any:
    return _MockAgentLLM() if get_settings().is_mock else _BackendAgentLLM()


def _tool_backend() -> str:
    value = (os.getenv("TOOL_BACKEND") or "local").strip().lower()
    return value if value in {"local", "mcp"} else "local"


def npc_enabled() -> bool:
    return os.getenv("NPC_ENABLED", "true").lower() not in {"0", "false", "no", "off"}


def validate_npc_id(npc_id: str | None) -> None:
    """在开流前检查 NPC 是否存在，未知 NPC 由接口返回 400。"""
    if not npc_id or not npc_enabled():
        return
    from npc.service import NpcService

    NpcService.from_env().require(npc_id)


def _retrieval_min_score() -> float:
    """读取检索拒答阈值；缺省按接口规范使用 0.15。"""
    raw = (os.getenv("RETRIEVAL_MIN_SCORE") or "").strip()
    if not raw:
        return 0.15
    try:
        value = float(raw)
    except ValueError:
        logger.warning("RETRIEVAL_MIN_SCORE 配置无效：%r，使用默认值 0.15", raw)
        return 0.15
    if not 0.0 <= value <= 1.0:
        logger.warning("RETRIEVAL_MIN_SCORE 超出范围：%r，使用默认值 0.15", raw)
        return 0.15
    return value


async def run_qa_v2(
    question: str,
    memory_context: Any,
    top_k: int = 5,
    *,
    tool_backend: str | None = None,
    npc_id: str | None = None,
    skill_auto: bool = True,
) -> AsyncIterator[QaEvent]:
    """一次 v2 问答：Agent 负责记忆上下文、工具和引用，bridge 只做事件翻译。"""
    orchestrator = _orchestrator_v2()
    backend = tool_backend or _tool_backend()
    min_score = _retrieval_min_score()
    ordinary_enabled = npc_enabled()
    # 契约 §7.5：只有调用方显式传入 npc_id 才走 NPC 人设与回写；
    # 不传时行为必须与第二阶段完全一致，不能默认落到 general。
    effective_npc_id = (
        (str(npc_id).strip() or None)
        if ordinary_enabled and npc_id is not None
        else None
    )
    try:
        if effective_npc_id:
            from npc.agent import run_npc_qa

            events = run_npc_qa(
                question,
                memory_context=memory_context,
                npc_id=effective_npc_id,
                top_k=top_k,
                tool_backend=backend,
                llm=_agent_llm(),
                skill_auto=skill_auto,
                min_score=min_score,
            )
        else:
            events = orchestrator.run_qa_v2(
                question,
                memory_context=memory_context,
                top_k=top_k,
                tool_backend=backend,
                llm=_agent_llm(),
                skill_auto=skill_auto,
                min_score=min_score,
            )
    except Exception as exc:  # noqa: BLE001 - 参数/装配错误在开流前抛出
        raise _to_llm_error(exc) from exc

    done_sent = False
    try:
        async for item in _aiter_blocking(events):
            kind = str(getattr(item, "kind", "") or "")
            data = getattr(item, "data", None)
            if not isinstance(data, dict):
                data = {}

            if kind == "token":
                delta = str(data.get("delta", ""))
                if delta:
                    yield QaEvent(
                        kind="chunk",
                        chunk=StreamChunk(kind="content", delta=delta),
                    )
            elif kind == "memory":
                yield QaEvent(kind="memory", memory=dict(data))
            elif kind == "skill":
                skill_data = dict(data)
                _record_skill_load(memory_context, skill_data)
                yield QaEvent(kind="skill", skill=skill_data)
            elif kind == "npc":
                yield QaEvent(kind="npc", npc=dict(data))
            elif kind == "citation":
                refs = _build_refs(data.get("refs"))
                if refs:
                    yield QaEvent(kind="citation", refs=refs)
            elif kind in {"tool_call", "tool_result"}:
                yield QaEvent(kind=kind, tool=dict(data))
            elif kind == "error":
                yield QaEvent(kind="error", tool=dict(data))
            elif kind == "done":
                done_sent = True
                yield QaEvent(
                    kind="done",
                    chunk=StreamChunk(
                        kind="finish",
                        finish_reason=str(data.get("finish_reason") or "stop"),
                    ),
                    done=dict(data),
                )
    except LLMError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("Agent v2 执行中断：%s: %s", type(exc).__name__, exc)
        raise _to_llm_error(exc) from exc

    if not done_sent:
        logger.warning("Agent v2 未发送 done 事件，已补发 finish_reason=error")
        yield QaEvent(
            kind="done",
            chunk=StreamChunk(kind="finish", finish_reason="error"),
        )


# =============================================================================
# 二、同步生成器 → 异步迭代器
# =============================================================================


async def _aiter_blocking(source: Iterator[Any]) -> AsyncIterator[Any]:
    """把同步生成器搬到工作线程消费，逐项回传到事件循环。

    这样即使 Agent 内部在做阻塞式 HTTP 调用（同步 OpenAI 客户端），
    也不会卡住 uvicorn 的事件循环。
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue(maxsize=128)

    def push(item: tuple[str, Any]) -> None:
        asyncio.run_coroutine_threadsafe(queue.put(item), loop).result()

    def worker() -> None:
        try:
            for item in source:
                push(("item", item))
        except BaseException as exc:  # noqa: BLE001 - 异常要原样送回事件循环
            push(("error", exc))
        finally:
            try:
                push(_END)
            except Exception:  # noqa: BLE001 - 事件循环已关闭，忽略
                pass

    thread = threading.Thread(target=worker, name="agent-runner", daemon=True)
    thread.start()

    try:
        while True:
            kind, payload = await queue.get()
            if kind == "end":
                return
            if kind == "error":
                raise payload
            yield payload
    finally:
        close = getattr(source, "close", None)
        if callable(close):
            try:
                close()
            except (ValueError, RuntimeError):
                # 生成器还在工作线程里跑，交给 GC 和 daemon 线程收尾
                pass


# =============================================================================
# 三、事件翻译
# =============================================================================


def _to_llm_error(exc: BaseException) -> LLMError:
    code_name = str(getattr(exc, "code", "") or "")
    code = _CODE_ALIASES.get(code_name, ErrorCode.LLM_UPSTREAM_ERROR)
    message = str(getattr(exc, "message", "") or "") or str(exc) or "模型调用失败"
    return LLMError(code, message)


def _record_skill_load(memory_context: Any, data: dict[str, Any]) -> None:
    """把 skill 事件落库；数据库失败不能影响回答。"""
    try:
        from . import db_factory as db

        if isinstance(memory_context, dict):
            session_id = str(memory_context.get("session_id") or "")
            user_id = str(memory_context.get("user_id") or "")
        else:
            session_id = str(getattr(memory_context, "session_id", "") or "")
            user_id = str(getattr(memory_context, "user_id", "") or "")
        db.record_skill_load(
            session_id=session_id,
            user_id=user_id,
            skill_name=str(data.get("name") or ""),
            score=float(data.get("score") or 0.0),
            tokens=int(data.get("tokens") or 0),
            truncated=bool(data.get("truncated")),
            source=str(data.get("source") or ""),
        )
    except Exception:  # noqa: BLE001
        logger.exception("skill_loads 写入失败，不影响本轮回答")


def _build_refs(raw: Any) -> list[CitationRef]:
    """把 Agent 产出的引用字典收敛成契约模型；不合规的丢弃并记日志。"""
    refs: list[CitationRef] = []
    if not isinstance(raw, list):
        return refs

    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            refs.append(CitationRef(**item))
        except ValidationError:
            logger.warning("Agent 产出的引用不符合契约，已丢弃：%r", item)
    return refs


async def run_qa(
    question: str,
    history: Sequence[Message | dict] | None = None,
    top_k: int = 5,
) -> AsyncIterator[QaEvent]:
    """一次完整问答。`history` 暂未使用（多轮不在本阶段范围），保留以兼容调用方。"""
    if history:
        logger.debug("收到 %d 条历史消息，当前版本暂不使用", len(history))

    orchestrator = _orchestrator()

    try:
        events = orchestrator.run_qa(question, top_k)
    except Exception as exc:  # noqa: BLE001 - 参数错误在开流前抛出
        raise _to_llm_error(exc) from exc

    done_sent = False

    # 注意：Agent 的致命错误（模型鉴权失败、超时等）是在**迭代过程中**抛出的，
    # 不是 run_qa() 调用时。所以这里必须再包一层 try/except，
    # 否则 AgentError 会被 main.py 的兜底 except 吃掉，变成笼统的 STREAM_ABORTED，
    # 前端就分不清"密钥配错了"和"服务挂了"。
    try:
        async for name, data in _aiter_blocking(events):
            if not isinstance(data, dict):
                data = {}

            if name == "token":
                delta = str(data.get("delta", ""))
                if delta:
                    yield QaEvent(kind="chunk", chunk=StreamChunk(kind="content", delta=delta))

            elif name == "citation":
                refs = _build_refs(data.get("refs"))
                if refs:
                    yield QaEvent(kind="citation", refs=refs)

            elif name in ("tool_call", "tool_result"):
                yield QaEvent(kind=name, tool=dict(data))

            elif name == "error":
                # 非致命错误：工具失败、达到调用上限等。发出去，流继续。
                logger.info("Agent 非致命错误 code=%s", data.get("code"))
                yield QaEvent(kind="error", tool=dict(data))

            elif name == "done":
                done_sent = True
                yield QaEvent(
                    kind="done",
                    chunk=StreamChunk(
                        kind="finish",
                        finish_reason=str(data.get("finish_reason") or "stop"),
                    ),
                )
    except LLMError:
        raise
    except Exception as exc:  # noqa: BLE001 - 迭代期异常统一转成契约错误码
        logger.warning("Agent 执行中断：%s: %s", type(exc).__name__, exc)
        raise _to_llm_error(exc) from exc

    # 兜底：Agent 正常结束却没发 done 时补一个，否则前端会一直转圈
    if not done_sent:
        logger.warning("Agent 未发送 done 事件，已补发 finish_reason=error")
        yield QaEvent(
            kind="done",
            chunk=StreamChunk(kind="finish", finish_reason="error"),
        )
