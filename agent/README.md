# Agent 模块 README

> 契约版本：v1.0  
> 本文件只说明 Agent 与其他模块之间的数据接口和参数形式。  
> 核心文件：`agent/orchestrator.py`

---

## 1. 数据方向

```text
backend        → Agent：question、top_k
LLM            → Agent：content、tool_calls、usage
FunctionCalling→ Agent：ToolResult（含 hits）

Agent          → backend：tool_call、tool_result、citation、token、error、done
Agent          → LLM：role=tool 消息（含 hits、ref_id）
Agent          → FunctionCalling：execute_tool(name, args)
```

Agent 不直接调用检索模块，只通过 FunctionCalling 访问。

---

## 2. Agent 从其他模块获取的数据

### 2.1 backend → Agent

```python
run_qa(question: str, top_k: int = 5)
```

| 参数 | 类型 | 必填 | 约束 | 说明 |
| --- | --- | --- | --- | --- |
| `question` | string | 是 | 1–2000 字符 | 用户问题 |
| `top_k` | int | 否 | 1–20，默认 5 | 每次检索返回片段数 |

说明：

- `session_id`、`message_id` 由 backend 管理，Agent 不接收；
- `start` 由 backend 发送，Agent 不发送；
- 参数错误通过 `AgentError(http_status=400)` 抛给 backend。

---

### 2.2 LLM → Agent

Agent 调用：

```python
chat(messages, tools=TOOLS_SCHEMA, tool_choice="auto", temperature=0)
```

Agent 从返回对象中取：

| 字段 | 类型 | 用途 |
| --- | --- | --- |
| `content` | string/null | 模型文字回答 |
| `tool_calls[].id` | string | 工具调用 ID，用作 `call_id` |
| `tool_calls[].function.name` | string | 工具名，例如 `kb_search` |
| `tool_calls[].function.arguments` | string | JSON 字符串，Agent 负责解析 |
| `usage` | object/null | 汇总进 `done.usage` |

示例：

```json
{
  "content": null,
  "tool_calls": [
    {
      "id": "c-001",
      "function": {
        "name": "kb_search",
        "arguments": "{\"query\":\"年假\",\"top_k\":5}"
      }
    }
  ],
  "usage": {"prompt_tokens": 100, "completion_tokens": 20}
}
```

---

### 2.3 FunctionCalling → Agent

必须提供：

```python
FunctionCalling.TOOLS_SCHEMA              # list，必须包含 kb_search
FunctionCalling.execute_tool(name, args)  # dict，不能抛异常
```

成功返回：

```json
{
  "ok": true,
  "tool": "kb_search",
  "data": {
    "hits": [
      {
        "chunk_id": "01-员工手册-2024版.md::c0003",
        "doc_name": "01-员工手册-2024版.md",
        "chunk_index": 3,
        "score": 0.83,
        "text": "员工累计工作满 1 年不满 10 年的，享有带薪年假 5 个工作日。",
        "source_path": "tests/fixtures/kb/01-员工手册-2024版.md",
        "start_line": 42,
        "end_line": 48
      }
    ],
    "hit_count": 1
  },
  "latency_ms": 12
}
```

失败返回：

```json
{
  "ok": false,
  "tool": "kb_search",
  "error": {
    "code": "TOOL_ARG_INVALID",
    "message": "缺少必填参数 query"
  },
  "latency_ms": 3
}
```

`hits[]` 字段：

| 字段 | 类型 | 必填 | Agent 用途 |
| --- | --- | --- | --- |
| `chunk_id` | string | 是 | 去重、ref_id |
| `doc_name` | string | 是 | 引用展示 |
| `chunk_index` | int | 是 | 从 0 开始 |
| `score` | float | 是 | 0–1，阈值判断 |
| `text` | string | 是 | 回传 LLM、引用原文 |
| `source_path` | string | 是 | 引用真实性校验 |
| `start_line` | int | 是 | 从 1 开始 |
| `end_line` | int | 否 | 可选 |

---

## 3. Agent 提供给其他模块的数据

### 3.1 Agent → FunctionCalling

```python
FunctionCalling.execute_tool(
    "kb_search",
    {
        "query": "员工累计工作满 1 年不满 10 年 带薪年假",
        "top_k": 5,
    },
)
```

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| `name` | string | 固定 `kb_search` |
| `args.query` | string | 非空，超过 100 字符截断 |
| `args.top_k` | int | 1–20，模型未传时用请求的 top_k |

注意：

- `args` 是 dict，不是 JSON 字符串；
- `call_id` 不传给 FunctionCalling，只用于 SSE 事件配对。

---

### 3.2 Agent → LLM

Agent 把工具结果作为 `role=tool` 消息回传：

```json
{
  "role": "tool",
  "tool_call_id": "c-001",
  "name": "kb_search",
  "content": "{\"query\":\"年假\",\"hit_count\":1,\"hits\":[{\"ref_id\":1,\"chunk_id\":\"01-员工手册-2024版.md::c0003\",\"doc_name\":\"01-员工手册-2024版.md\",\"chunk_index\":3,\"score\":0.83,\"source_path\":\"tests/fixtures/kb/01-员工手册-2024版.md\",\"start_line\":42,\"text\":\"员工累计工作满 1 年不满 10 年的，享有带薪年假 5 个工作日。\"}]}"
}
```

关键点：

- `tool_call_id` 必须与 assistant 消息中的 `tool_calls[].id` 一致；
- `hits` 中必须增加 `ref_id`，模型才能输出 `[1]`；
- 完整 hits 只回传 LLM，不放进 `tool_result` 事件。

---

### 3.3 Agent → backend

Agent 输出事件：

```python
for event, data in run_qa(question, top_k):
    ...
```

| 事件 | 主要字段 | 说明 |
| --- | --- | --- |
| `tool_call` | `tool/args/call_id` | 模型请求调用工具 |
| `tool_result` | `tool/call_id/ok/hit_count/latency_ms/error` | 工具执行摘要 |
| `citation` | `refs` | 引用来源，非空才发 |
| `token` | `delta` | 答案增量 |
| `error` | `code/message/fatal` | 非致命错误 |
| `done` | `finish_reason/usage` | 结束 |

`start` 由 backend 发送，不在 Agent 输出中。

---

#### `tool_call`

```json
{
  "tool": "kb_search",
  "args": {"query": "年假 天数", "top_k": 5},
  "call_id": "c-001"
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `tool` | string | 当前只允许 `kb_search` |
| `args` | object | 已校验参数 |
| `args.query` | string | 检索关键词 |
| `args.top_k` | int | 1–20 |
| `call_id` | string | 与 tool_result 配对 |

---

#### `tool_result`

```json
{
  "tool": "kb_search",
  "call_id": "c-001",
  "ok": true,
  "hit_count": 3,
  "latency_ms": 12
}
```

失败时：

```json
{
  "tool": "kb_search",
  "call_id": "c-001",
  "ok": false,
  "latency_ms": 3,
  "error": {
    "code": "TOOL_ARG_INVALID",
    "message": "缺少必填参数 query"
  }
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `tool` | string | 工具名 |
| `call_id` | string | 与 tool_call 一致 |
| `ok` | bool | 是否成功 |
| `hit_count` | int | `ok=true` 时必填，0 合法 |
| `latency_ms` | int | 工具耗时 |
| `error` | object | `ok=false` 时必填 |

`tool_result` 不包含完整 hits。

---

#### `citation`

```json
{
  "refs": [
    {
      "ref_id": 1,
      "chunk_id": "01-员工手册-2024版.md::c0003",
      "doc_name": "01-员工手册-2024版.md",
      "chunk_index": 3,
      "score": 0.83,
      "source_path": "tests/fixtures/kb/01-员工手册-2024版.md",
      "start_line": 42,
      "text": "员工累计工作满 1 年不满 10 年的，享有带薪年假 5 个工作日。"
    }
  ]
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `refs` | array | 非空；没有引用不发该事件 |
| `refs[].ref_id` | int | 从 1 开始连续 |
| `refs[].chunk_id` | string | 片段唯一 ID |
| `refs[].doc_name` | string | 文档名，含扩展名 |
| `refs[].chunk_index` | int | 从 0 开始 |
| `refs[].score` | float | 0–1 |
| `refs[].source_path` | string | 仓库相对路径 |
| `refs[].start_line` | int | 从 1 开始 |
| `refs[].text` | string | 引用原文 |

同一个 `chunk_id` 只生成一个 ref。

---

#### `token`

```json
{"delta": "根据《员工手册》，"}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `delta` | string | 本次新增的答案文本 |

前端按顺序拼接 `delta`。

---

#### `error`

```json
{"code": "TOOL_ARG_INVALID", "message": "缺少必填参数 query", "fatal": false}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `code` | string | 错误码 |
| `message` | string | 中文说明 |
| `fatal` | bool | 是否终止流 |

Agent 输出的非致命错误：

```text
TOOL_ARG_INVALID
UNKNOWN_TOOL
RETRIEVAL_ERROR
MAX_TOOL_ITERATIONS
```

致命错误通过 `AgentError` 抛给 backend：

```text
LLM_TIMEOUT
LLM_UPSTREAM_ERROR
```

---

#### `done`

```json
{"finish_reason": "stop", "usage": {"prompt_tokens": 812, "completion_tokens": 96}}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `finish_reason` | string | `stop` / `max_iterations` / `error` |
| `usage` | object | 可选 |
| `usage.prompt_tokens` | int | 输入 token |
| `usage.completion_tokens` | int | 输出 token |
| `usage.total_tokens` | int | 可选 |

---

### 3.4 Agent → CLI / 单测

```python
result = run_qa_result(question, top_k=5)
```

返回：

```python
AgentResult(
    answer="...",
    citations=[...],
    finish_reason="stop",
    usage={...},
    errors=[...],
    tool_events=[...],
)
```

用于不需要 SSE 的场景。

---

## 4. 固定规则

- `start` 由 backend 发，`done` 由 Agent 发，backend 不重复发；
- `tool_call` 和 `tool_result` 通过 `call_id` 配对；
- `citation` 在 `token` 前，`done` 最后；
- 最多调用 3 次工具；
- 有检索结果必须发 `citation`；
- 无结果时可不发 `citation`，答案包含“知识库中暂无相关信息”；
- `ref_id` 从 1 开始连续；
- 工具错误 `fatal=false`，模型错误 `fatal=true`。

---

## 5. 最小流程示例

```text
backend → Agent
  question = "员工累计工作满 1 年不满 10 年，带薪年假是几天？"
  top_k = 5

Agent → LLM
  messages + TOOLS_SCHEMA
LLM → Agent
  tool_calls = [kb_search({query:"年假 天数", top_k:5})]

Agent → FunctionCalling
  execute_tool("kb_search", {"query":"年假 天数","top_k":5})
FunctionCalling → Agent
  {"ok":true,"data":{"hits":[...]},"latency_ms":12}

Agent → backend
  tool_call
  tool_result
  citation
  token × N
  done
```
