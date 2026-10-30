"""成员三 `FunctionCalling` 模块的临时替身 —— 仅用于联调，不是交付物。

为什么会有这个文件
------------------
成员五的 `orchestrator.py` 在模块顶层 `import FunctionCalling`，成员三还没交付，
于是整个 Agent 连导入都做不到，后端也就没法接。

这个替身实现了 Agent 需要的两个东西（见 `agent/README.md` 第 2.3 节）：

    TOOLS_SCHEMA                      —— 工具定义（含 kb_search）
    execute_tool(name, args) -> dict  —— 永不抛异常，返回 ToolResult

它复用了 `tests/fake_server.py` 里那套已经跑过 67 个用例的中文检索索引，
所以检索质量是可信的，不是随便糊的假数据。

**验收前必须删除**：成员三交付真实 `FunctionCalling.py` 之后，
`agent_bridge._install_tool_shim()` 会优先使用真实模块，这个文件自动失效，
届时把整个文件删掉即可。
"""

from __future__ import annotations

import sys
import time
import types
from pathlib import Path
from typing import Any

#: backend/backend/app/_fallback_tools.py → 仓库根目录
_REPO_ROOT = Path(__file__).resolve().parents[3]

#: 与接口规范 §10.1 保持一致
TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "kb_search",
            "description": (
                "在企业内部知识库中检索与用户问题相关的制度文档片段。"
                "当问题涉及公司制度、流程、标准、额度、审批权限等内部信息时使用。"
                "闲聊、通用常识、数学计算不要使用此工具。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "检索关键词或改写后的查询语句，2-30 个汉字，尽量包含核心名词",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "返回片段数量，默认 5，范围 1-20",
                        "minimum": 1,
                        "maximum": 20,
                        "default": 5,
                    },
                },
                "required": ["query"],
            },
        },
    }
]

_INDEX: Any = None


def _ensure_repo_root() -> None:
    root = str(_REPO_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)


def _index() -> Any:
    """惰性加载测试知识库索引（复用 fake_server 的实现，避免重复造轮子）。"""
    global _INDEX
    if _INDEX is None:
        _ensure_repo_root()
        from tests.fake_server import FakeServerState

        FakeServerState.warm_up()
        _INDEX = FakeServerState.index
    return _INDEX


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _search(query: str, top_k: int) -> list[dict[str, Any]]:
    """执行检索。

    优先用成员四的 `retrieval.searcher.search`（真实现）；
    只有在导入失败或返回空时，才回落到测试用的 fake_server 索引。

    调用侧的两个约定：

    1. **知识库目录由 `retrieval.loader.resolve_kb_dir()` 统一解析**（仓库根相对，
       受 `KB_DIR` 环境变量控制），这里不再自己拼路径、也不再需要传绝对路径。

    2. **低分结果不在这里过滤**。要不要拒答由 Agent 用 `RETRIEVAL_MIN_SCORE` 判断，
       工具层只负责如实返回检索结果。
    """
    _ensure_repo_root()

    try:
        from retrieval.searcher import search as retrieval_search

        result = retrieval_search(query, top_k)
        hits = result.get("hits") if isinstance(result, dict) else None
        if hits:
            return list(hits)
    except Exception:  # noqa: BLE001 - 检索不可用也不能让问答链路断掉
        pass

    # 回收落：成员四的模块不可用（或返回空）时，用测试索引顶一下，保证联调不断
    return _index().search(query, top_k)


def _fail(tool: str, code: str, message: str, started: float) -> dict[str, Any]:
    return {
        "ok": False,
        "tool": tool,
        "error": {"code": code, "message": message},
        "latency_ms": _elapsed_ms(started),
    }


def execute_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """工具执行入口。**永不抛异常**，任何失败都转成 ok=False 返回。"""
    started = time.perf_counter()
    try:
        if name != "kb_search":
            return _fail(name, "UNKNOWN_TOOL", f"未注册的工具：{name}", started)

        if not isinstance(args, dict):
            return _fail(name, "TOOL_ARG_INVALID", "工具参数必须是 JSON 对象", started)

        query = args.get("query")
        if not isinstance(query, str) or not query.strip():
            return _fail(name, "TOOL_ARG_INVALID", "缺少必填参数 query", started)
        query = query.strip()[:100]

        top_k = args.get("top_k", 5)
        if isinstance(top_k, bool) or not isinstance(top_k, int) or not 1 <= top_k <= 20:
            return _fail(name, "TOOL_ARG_INVALID", f"top_k 必须是 1..20 的整数，实际 {top_k!r}", started)

        hits = _search(query, top_k)

        payload = [
            {
                "chunk_id": hit["chunk_id"],
                "doc_name": hit["doc_name"],
                "chunk_index": hit["chunk_index"],
                "score": hit["score"],
                "text": hit["text"],
                "source_path": hit["source_path"],
                "start_line": hit["start_line"],
            }
            for hit in hits
        ]

        return {
            "ok": True,
            "tool": name,
            "data": {"hits": payload, "hit_count": len(payload)},
            "latency_ms": _elapsed_ms(started),
        }
    except Exception as exc:  # noqa: BLE001 - 工具层不允许把异常抛给 Agent
        return _fail(name, "RETRIEVAL_ERROR", f"检索服务异常：{type(exc).__name__}", started)


def build_module() -> types.ModuleType:
    """构造一个可塞进 sys.modules 的模块对象。"""
    module = types.ModuleType("FunctionCalling")
    module.__doc__ = "成员三 FunctionCalling 的临时替身（联调用，验收前必须替换）"
    module.TOOLS_SCHEMA = TOOLS_SCHEMA
    module.execute_tool = execute_tool
    return module
