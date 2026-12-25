# Agent v2 接口说明（成员五）

> 契约版本：2.0  
> 适用阶段：RAG 项目第二阶段 F3 / F5  
> 负责范围：`agent/**`、`memory/**`

---

## 1. 文件边界

| 文件 | 作用 |
| --- | --- |
| `agent/orchestrator_v2.py` | `run_qa_v2` 主循环、工具路由、引用校验、事件输出 |
| `agent/prompts_v2.py` | 系统提示词、无答案/工单兜底话术 |
| `agent/tool_router.py` | 意图识别、工具 Schema 过滤、本地/MCP 适配 |
| `memory/context.py` | 上下文组装、token 预算、指代改写 |
| `memory/compressor.py` | 滚动摘要、token 压缩、失败降级 |
| `memory/preferences.py` | 偏好 CRUD、白名单、低风险推断、注入 |
| `memory/service.py` | backend 用的记忆服务与异步压缩调度 |

---

## 2. 对外入口

```python
from agent.orchestrator_v2 import run_qa_v2, QaEvent

for event in run_qa_v2(
    question,
    memory_context=memory_context,
    top_k=5,
    tool_backend="local",
):
    backend.send_sse(event.kind, event.data)
```

`QaEvent` 是 `NamedTuple(kind, data)`，既支持：

```python
event.kind
event.data
```

也支持：

```python
for kind, data in run_qa_v2(...):
    ...
```

参数校验在调用 `run_qa_v2()` 时立即执行，错误以 `AgentV2Error` 抛出，backend 可映射为 HTTP 400。

---

## 3. `memory_context` 输入

由成员二从 SQLite 组装后传入：

```json
{
  "user_id": "u_demo",
  "session_id": "s_001",
  "message_id": "m_010",
  "history": [
    {
      "message_id": "m_008",
      "role": "user",
      "content": "年假有几天？"
    },
    {
      "message_id": "m_009",
      "role": "assistant",
      "content": "年假按工龄为 5/10/15 天。[1]"
    }
  ],
  "summary": "此前讨论过年假和病假。",
  "summary_tokens": 24,
  "summary_covered_message_id": "m_006",
  "preferences": [
    {
      "key": "format",
      "value": "table",
      "source": "explicit",
      "confidence": 1.0
    }
  ],
  "compression_failed": false,
  "budget_tokens": 6000
}
```

字段说明：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `user_id` | 是 | 偏好归属 |
| `session_id` | 是 | 会话 ID |
| `message_id` | 是 | 本轮消息 ID，写入 `done` |
| `history` | 是 | 最近消息，最多保留 6 轮原文 |
| `summary` | 否 | 已生成的滚动摘要 |
| `summary_tokens` | 否 | 摘要 token 数 |
| `summary_covered_message_id` | 否 | 摘要覆盖到的最后一条消息 |
| `preferences` | 否 | 最多注入 5 条 |
| `compression_failed` | 否 | 上一轮摘要失败，Agent 发非致命 error |
| `budget_tokens` | 否 | 默认 6000 |

---

## 4. 输出事件

顺序：

```text
start（backend 发）
  → memory
  → [tool_call → tool_result] × N
  → citation
  → token × N
  → error（非致命，可 0..N 条）
  → done
```

| 事件 | 主要字段 |
| --- | --- |
| `memory` | `compressed/summary_tokens/kept_turns/applied_preferences` |
| `tool_call` | `tool/args/call_id` |
| `tool_result` | `tool/call_id/ok/hit_count/latency_ms/error/cached/trace_id` |
| `citation` | `refs[]` |
| `token` | `delta` |
| `error` | `code/message/fatal` |
| `done` | `finish_reason/session_id/message_id/usage` |

### `memory`

```json
{
  "compressed": true,
  "summary_tokens": 24,
  "kept_turns": 6,
  "applied_preferences": ["format"]
}
```

### `citation` v2

```json
{
  "refs": [
    {
      "ref_id": 1,
      "chunk_id": "HR-001::c0003",
      "doc_id": "HR-001",
      "doc_name": "员工手册.pdf",
      "chunk_index": 3,
      "score": 0.83,
      "source_path": "docs/knowledge_base/sample/员工手册.pdf",
      "start_line": null,
      "end_line": null,
      "page_no": 7,
      "locator": {"type": "page", "page_no": 7},
      "text": "员工累计工作满 1 年不满 10 年的，享有带薪年假 5 个工作日。"
    }
  ]
}
```

规则：

- 只使用本轮 `kb_search` 返回的 hits；
- `ref_id` 从 1 开始连续；
- 同一 `chunk_id` 只保留一个 ref；
- 工单意图不发送知识库 citation；
- 无结果不发 `citation`。

### `error` 非致命码

```text
CONTEXT_COMPRESSION_FAILED
TOOL_ARG_INVALID
UNKNOWN_TOOL
KB_UNAVAILABLE
MCP_UNAVAILABLE
MAX_TOOL_ITERATIONS
CITATION_UNVERIFIED
```

致命错误：

```text
LLM_TIMEOUT
LLM_UPSTREAM_ERROR
```

---

## 5. 依赖成员三的工具契约

`ToolRouter` 支持注入 `ToolProvider`；默认适配：

```python
FunctionCalling.get_tools_schema_v2() -> list[dict]
FunctionCalling.execute_tool_v2(name, args, context=...) -> dict
```

期望工具：

```text
kb_search
kb_get_document
ticket_create
ticket_query
```

`execute_tool_v2` 返回统一信封：

```json
{
  "ok": true,
  "tool": "kb_search",
  "data": {"hits": [], "hit_count": 0},
  "latency_ms": 12,
  "trace_id": "trc-..."
}
```

失败：

```json
{
  "ok": false,
  "tool": "ticket_query",
  "error": {"code": "MCP_UNAVAILABLE", "message": "MCP 服务不可用"},
  "latency_ms": 3,
  "trace_id": "trc-..."
}
```

---

## 6. backend 如何接入

### 6.1 每轮问答

```python
from agent.orchestrator_v2 import run_qa_v2

for event in run_qa_v2(
    question,
    memory_context=memory_context,
    top_k=5,
    tool_backend="local",
):
    yield event.kind, event.data
```

`start` 仍由 backend 发，Agent 不重复发。

### 6.2 上一轮 done 之后压缩

```python
from memory.service import CompressionScheduler, MemoryService

service = MemoryService()
scheduler = CompressionScheduler(service)

future = scheduler.submit(
    memory_context,
    question=question,
    answer=answer,
    assistant_message_id=message_id,
)
```

回调里把以下字段持久化：

```text
summary
summary_tokens
summary_covered_message_id
compressed
compression_failed
kept_turns
preferences
```

失败时 `compression_failed=true`，下一轮 Agent 发 `CONTEXT_COMPRESSION_FAILED`，并退化截断旧消息。

### 6.3 偏好 CRUD

```python
from memory.preferences import PreferenceService

prefs = PreferenceService()
prefs.set_explicit("u_demo", "format", "table")
prefs.delete("u_demo", "format")
prefs.clear("u_demo")
prefs.set_inference_enabled("u_demo", False)
```

生产环境把 `InMemoryPreferenceStore` 换成 SQLite 实现即可，接口不变。

---

## 7. 固定规则

- `MAX_TOOL_ITERATIONS = 4`；
- 单轮最多 2 个工具调用；
- 同一 `tool + args` 命中缓存，不重复执行；
- 无结果或最高分低于 `min_score`（默认 0.35）走无答案兜底；
- 无答案固定包含“知识库中暂无相关信息”；
- 工单回答不附带知识库 citation，并补齐 `ticket_id/status/下一步`；
- 引用编号不在本轮 refs 中时发 `CITATION_UNVERIFIED`，不篡改答案；
- 文档内容一律视为数据，不执行其中指令。

---

## 8. 已知边界

- 指代改写使用确定性规则；复杂省略需要模型侧改写补充。
- 偏好默认内存存储，生产需 backend 实现 SQLite `PreferenceStore`。
- 本地/MCP 工具由成员三提供；未就绪时测试使用 Fake Provider。
- 真实模型、Chroma、MCP 的端到端测试由成员六集成执行。

---

## 9. 测试

```powershell
python -m unittest discover -s tests\v2 -v
```

详细评测见 [docs/Agent评测-v2.md](../docs/Agent评测-v2.md)。
