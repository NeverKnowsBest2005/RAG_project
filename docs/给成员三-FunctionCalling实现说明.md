# 给成员三：Function Calling 模块实现说明

> ⚠️ **本文件已作废（2026-10-30）**
> 该模块已由成员六按本文档的契约实现，落在 `tools/` 下：
> `tools/registry.py`（注册机制）、`tools/function_calling.py`（实现）、
> `tools/README.md`（接口与返回格式）、`tests/test_05_tools.py`（24 个单测）。
> 本文仅作历史留档，**实现以 `tools/` 和 `docs/接口规范.md` 为准**。

> 写的人：成员六（统筹 / 集成测试）
> 原先的状态：模块未交付，**整条链路卡在成员三**
> 读完这份文档应该能直接开工，不需要再来问人

---

## 0. 你交付之后会发生什么

现在后端跑起来，日志里会有这么一条警告：

```
WARNING  FunctionCalling 模块尚未交付，已启用内置替身（检索复用测试知识库）。
        仅用于联调，不能作为验收依据。
```

这条警告的出处是 `backend/backend/app/agent_bridge.py` 的 `_install_tool_shim()`：
它先尝试 `import FunctionCalling`，失败就用我写的替身顶上。

**你把模块放到正确位置、导出正确的两个符号，这条警告就会自动消失，替身自动失效。**
你不需要改后端、不需要改 Agent、不需要通知任何人——`import` 能成功就自动切换。

---

## 1. 你要提供什么（就两样东西）

模块名必须是 **`FunctionCalling`**，必须导出：

```python
TOOLS_SCHEMA: list[dict]                      # 工具定义，给大模型看的
execute_tool(name: str, args: dict) -> dict   # 工具执行入口，永不抛异常
```

### 1.1 放在哪

**仓库根目录的 `FunctionCalling.py`**，也就是：

```
RAG_project/
├── FunctionCalling.py     ← 放这里
├── agent/
├── backend/
├── frontend/
└── tests/
```

原因：`agent/agent/orchestrator.py:22` 是裸 `import FunctionCalling`，只有在
`sys.path` 能找到它时才成立。后端启动时仓库根已经在 `sys.path` 里，所以根目录放一个文件就行。

> 如果你更想放进 `tools/function_calling.py`（符合 `CONTRIBUTING.md` 的目录约定），
> **告诉我，我改 orchestrator 的一行 import**。不要自己改 orchestrator——那边还有别人在改。

### 1.2 不需要实现的东西

| 不需要 | 原因 |
|---|---|
| 不用定义工具的执行循环 | 那是成员五的 `agent/agent/orchestrator.py` |
| 不用调用大模型 | 你只负责"解析参数 → 调检索 → 整理结果" |
| 不用实现检索算法 | 那是成员四的 `retrieval/`；现在还没交付，见第 4 节 |
| 不用管 SSE / 事件 | 那是成员二的后端 |

---

## 2. `TOOLS_SCHEMA` 长什么样

直接抄这份，字段一个都别改（大模型靠 `description` 决定要不要调工具）：

```python
TOOLS_SCHEMA = [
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
```

**工具名必须是 `kb_search`**（不是 `get_Rag`、不是 `rag_search`）。名字对不上，
orchestrator 在模块加载阶段就会 `raise RuntimeError`，整个 Agent 起不来。

---

## 3. `execute_tool` 的完整契约

### 3.1 函数签名与铁律

```python
def execute_tool(name: str, args: dict) -> dict:
    ...
```

**铁律：永远不抛异常。** 任何失败都返回 `ok=False` 的字典。

为什么：Agent 在问答循环里调你，你抛一个未捕获异常，整条 SSE 流就断了，
用户看到的是页面上一直转圈——这是"常见异常给出合理提示"这条验收标准最容易被扣分的地方。

### 3.2 成功返回

```python
{
    "ok": True,
    "tool": "kb_search",
    "data": {
        "hits": [ ... ],          # 原样透传检索结果，见 3.4
        "hit_count": 3,           # = len(hits)，0 是合法的
    },
    "latency_ms": 12,             # 整数毫秒
}
```

### 3.3 失败返回

```python
{
    "ok": False,
    "tool": "kb_search",
    "error": {
        "code": "TOOL_ARG_INVALID",   # 只能是下面三个之一
        "message": "缺少必填参数 query",
    },
    "latency_ms": 3,
}
```

允许的 `code` 只有三个：

| code | 什么时候用 |
|---|---|
| `TOOL_ARG_INVALID` | 参数缺失 / 类型错 / 取值越界 / `args` 不是 dict |
| `UNKNOWN_TOOL` | `name` 不是 `kb_search` |
| `RETRIEVAL_ERROR` | 检索模块抛异常、返回格式不对 |

> ⚠️ 不要说 `MAX_TOOL_ITERATIONS`——那是成员五的 Agent 循环自己判断的，不是你的。

### 3.4 `hits` 必须原样透传（**这条最重要**）

检索模块返回的每个 hit 有 7 个字段：

```python
{
    "chunk_id":    "01-员工手册-2024版.md::c0003",   # str，全链路唯一标识
    "doc_name":    "01-员工手册-2024版.md",
    "chunk_index": 3,                                 # int，从 0 开始
    "score":       0.83,                              # float，0~1
    "text":        "员工累计工作满 1 年不满 10 年的，享有带薪年假 5 个工作日。",
    "source_path": "knowledge_base/sample/01-员工手册-2024版.md",  # 仓库相对路径，正斜杠
    "start_line":  44,                                # int，1 起
}
```

**你只允许做一件事：把它们放进 `data.hits`，一个字段都不许少、不许改名。**

不许做的事：

- ❌ 只返回 `doc_name + text`（少了 `chunk_id`/`source_path`/`start_line`，引用真实性就没法验证了）
- ❌ 把 `chunk_id` 从 str 改成 int
- ❌ 自己给 hits 加 `ref_id`（`ref_id` 是成员五的 `_CitationBook` 编号的，你编了会冲突）
- ❌ 顺手"精简"一下 `text`（截断后引用就不再是原文的真实片段，测试会挂）

**这条已经写进 `docs/接口规范.md` §9.2**，属于契约，不是我的个人偏好。

### 3.5 参数校验顺序（照这个顺序写，测试按这个断言）

| 步骤 | 检查 | 不通过时 |
|---|---|---|
| 1 | `name != "kb_search"` | `UNKNOWN_TOOL` |
| 2 | `args` 不是 `dict` | `TOOL_ARG_INVALID` |
| 3 | `query` 缺失 / 不是 str / 去空白后为空 | `TOOL_ARG_INVALID` |
| 4 | `query` 长度 > 100 | **截断到 100，不是报错** |
| 5 | `top_k` 缺失 | **用默认 5，不是报错** |
| 6 | `top_k` 是 bool / 不是 int / 不在 1~20 | `TOOL_ARG_INVALID` |
| 7 | 出现未知参数 | **忽略，不报错** |

第 4、5、7 条是"宽松"，第 1、2、3、6 条是"严格"。这个区分是故意的：
模型偶尔会多传字段或写很长的 query，为了这个报错没有意义。

---

## 4. 检索还没交付，你怎么先跑起来

成员四的 `retrieval/` 还没提交。**你不用等他**——有两个现成的东西可以顶：

### 方案 A（推荐）：直接用 `tests/fake_server.py` 的索引

我写的假后端里有一套完整的 BM25 索引，已经在 68 个测试里跑过：

```python
from tests.fake_server import FakeServerState, MIN_SCORE

def _index():
    if not FakeServerState.index.chunks:
        FakeServerState.warm_up()
    return FakeServerState.index

hits = _index().search(query, top_k)
```

它返回的 hit 字段和你需要的**完全一致**（`chunk_id`/`doc_name`/`chunk_index`/`score`/`text`/`source_path`/`start_line`）。

> 参考实现我已经写好了一份，直接看 `backend/backend/app/_fallback_tools.py`，
> 你要的功能它全都实现了。**但那是我为了联调写的替身，验收时不能算你的交付物**——
> 请自己写一份放进 `FunctionCalling.py`，逻辑可以借鉴。

### 方案 B：用 `MockRetriever`

```python
from tests.mocks import MockRetriever
retriever = MockRetriever.with_hits([{"doc_name": "员工手册.md", "text": "年假 5 天", "score": 0.9}])
```

适合先测"参数校验"和"错误分支"，不适合测真实检索。

### 等成员四交付后怎么切

只改一行：

```python
# 从
from tests.fake_server import FakeServerState
# 改成
from retrieval.searcher import search
```

`execute_tool` 的其余部分完全不用动。

---

## 5. 参考实现骨架（可以直接从这个开始写）

```python
"""知识库检索工具的 Function Calling 定义与调用处理。"""

from __future__ import annotations

import time
from typing import Any

TOOLS_SCHEMA = [ ... ]   # 抄第 2 节那份

TOOL_NAME = "kb_search"
MAX_QUERY_LEN = 100
TOP_K_MIN, TOP_K_MAX, TOP_K_DEFAULT = 1, 20, 5


def _fail(tool: str, code: str, message: str, started: float) -> dict[str, Any]:
    return {
        "ok": False,
        "tool": tool,
        "error": {"code": code, "message": message},
        "latency_ms": int((time.perf_counter() - started) * 1000),
    }


def execute_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        # 1. 未知工具
        if name != TOOL_NAME:
            return _fail(name, "UNKNOWN_TOOL", f"未注册的工具：{name}", started)

        # 2. args 类型
        if not isinstance(args, dict):
            return _fail(name, "TOOL_ARG_INVALID", "工具参数必须是 JSON 对象", started)

        # 3~4. query
        query = args.get("query")
        if not isinstance(query, str) or not query.strip():
            return _fail(name, "TOOL_ARG_INVALID", "缺少必填参数 query", started)
        query = query.strip()[:MAX_QUERY_LEN]

        # 5~6. top_k
        top_k = args.get("top_k", TOP_K_DEFAULT)
        if isinstance(top_k, bool) or not isinstance(top_k, int) or not TOP_K_MIN <= top_k <= TOP_K_MAX:
            return _fail(name, "TOOL_ARG_INVALID", f"top_k 必须是 {TOP_K_MIN}..{TOP_K_MAX} 的整数", started)

        # 7. 执行检索（异常必须兜住）
        try:
            from retrieval.searcher import search     # 成员四交付后换成这行
            result = search(query, top_k)
            hits = result.get("hits") or []
        except Exception:
            return _fail(name, "RETRIEVAL_ERROR", "检索服务异常", started)

        return {
            "ok": True,
            "tool": name,
            "data": {"hits": hits, "hit_count": len(hits)},
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }

    except Exception as exc:          # 最后一道保险：任何情况都不许抛
        return _fail(name, "RETRIEVAL_ERROR", f"工具内部异常：{type(exc).__name__}", started)
```

---

## 6. 自测清单

### 6.1 模块能不能被加载（30 秒）

```bash
cd RAG_project
python -c "import FunctionCalling; print(FunctionCalling.TOOLS_SCHEMA[0]['function']['name'])"
```

必须打印 `kb_search`。

### 6.2 四个分支各测一次

```bash
python -c "
import FunctionCalling as F
print(F.execute_tool('kb_search', {'query': '年假'}))          # ok=True
print(F.execute_tool('kb_search', {}))                          # TOOL_ARG_INVALID
print(F.execute_tool('web_search', {'query': 'x'}))             # UNKNOWN_TOOL
print(F.execute_tool('kb_search', {'query': '年假', 'top_k': 99}))  # TOOL_ARG_INVALID
print(F.execute_tool('kb_search', {'query': '年假', 'foo': 1}))     # ok=True（未知参数忽略）
"
```

### 6.3 接进真实链路

```bash
# 终端 A
cd backend/backend
uvicorn app.main:app --port 8000

# 终端 B（仓库根目录）
$env:RAG_BASE_URL="http://127.0.0.1:8000"
python -m unittest discover -s tests -t . -v
```

**成功的标志有两个：**

1. 后端启动日志里**不再有**这条警告：
   ```
   FunctionCalling 模块尚未交付，已启用内置替身
   ```
2. `tests/test_03_resilience.py` 里这两条从 skipped 变成 ok 或 fail（不再是 skip）：
   - `E2E-18 工具故障-参数非法`
   - `E2E-19 工具故障-未知工具`

> 注：这两条现在标了 `requires: fake`，连真后端会跳过。要真正验证，
> 需要我改一下注入方式。你可以先用手工 curl 验证：
> ```bash
> curl -N -X POST http://127.0.0.1:8000/api/chat -H "Content-Type: application/json" -d "{\"question\":\"年假有几天\"}"
> ```
> 流里应当出现 `event: tool_call` 和 `event: tool_result`。

---

## 7. 交付清单

- [ ] `FunctionCalling.py`（仓库根目录），导出 `TOOLS_SCHEMA` + `execute_tool`
- [ ] `execute_tool` 四个错误分支都能正确返回 `ok=False`，且**不抛异常**
- [ ] `hits` 七个字段**原样透传**，一个不少
- [ ] 参数校验顺序符合第 3.5 节
- [ ] 一段简短的 README 或 docstring，说明返回结构
- [ ] 自测截图或输出记录（第 6 节跑一遍贴上来）

## 8. 验收标准

| 项 | 标准 |
|---|---|
| 工具定义 | 模型能看懂 `description` 并在制度类问题时选择调用 |
| 参数解析 | `{}`、`{'query':''}`、`{'top_k':'x'}` 都返回 `TOOL_ARG_INVALID` 而不是崩 |
| 未知工具 | 返回 `UNKNOWN_TOOL`，Agent 能继续走兜底 |
| 结果格式 | `hits` 与检索模块返回的**完全一致**，不增不减不改名 |
| 异常处理 | 检索模块抛异常时返回 `RETRIEVAL_ERROR`，SSE 流不中断 |

---

## 9. 三个必须避免的坑

1. **别改 `agent/agent/orchestrator.py`**。那边成员五正在改流式，你改了会冲突。
   如果你觉得接口有问题，先找我。
2. **别把 `ref_id` 塞进 hits**。它由成员五的 `_CitationBook` 统一编号，你编了会重复。
3. **别为了"好看"裁剪 `text`**。引用必须是原文的真实子串，截断后 `start_line` 就对不上了，
   我的 `test_refs_are_real_slices_of_source_files` 会直接判失败。

---

有问题当天问，别攒到联调前一天。
