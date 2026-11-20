# 后端对接开发文档（前端 / Function Calling / Agent 共用）

> 维护人：成员二（后端 API 与 LLM 接入）
> 适用对象：成员一（前端）、成员三（Function Calling）、成员五（Agent）
> 状态：后端 **v1.1 已实现并通过自测**（契约见团队 `docs/接口规范.md` v1.0 + 本文件 v1.1 增量），可直接开工
> 版本：v1.1（事件名/引用结构/错误码/心跳/`/health` 已对齐团队契约）

---

## 0. 阅读指引

| 你的角色 | 只想知道"要做什么" | 要动手时读 |
|---|---|---|
| 成员一（前端） | 第 0.1 节 | 第 2、3、6、8 节 |
| 成员三（Function Calling） | 第 0.1 节 | 第 2、5、6 节 |
| 成员五（Agent） | 第 0.1 节 | 第 2、4、6、7 节 |
| 其他成员（集成/测试） | 第 0.1 节 | 第 1、7、8 节 |

- 完整字段字典与可运行示例：见 [`api.md`](api.md)；
- 全组唯一契约：成员六 `docs/接口规范.md`；本文是**作业单**，两者冲突以实现/团队文档为准，并立刻告知后端修正。

---

## 0.1 速览（可直接转发给成员一 / 成员五）

### 给前端（成员一）

**你只对接两个接口**：`POST /api/chat`（问答，SSE）和 `GET /health`（探活）。根路径返回 404 是正常的。

必须知道的 7 件事：

1. **请求字段**：`question`（必填，1–2000 字）、`session_id`（可选，原样回显；旧的 `conversation_id` 已弃用但仍兼容）、`top_k`（可选，默认 5）、`history`（可选，数组）、`stream`（默认 true）。
2. **服务端不存对话历史**，每轮都要把 `history` 带上，否则模型不记得上文。
3. **事件顺序固定**：`start`（存 `session_id`/`message_id`）→ `token`（拼 `delta` 边收边渲染）→ `citation`（**有引用才发**，载荷是 `refs` 数组）→ `done`；异常走 `error`（带 `fatal`，`fatal:true` 之后不会再有 done）。
4. **绝对不能用 `EventSource`**（只支持 GET）。必须 `fetch` + `getReader()`，按 `\n\n` 切帧并保留半帧；**遇到以 `:` 开头的心跳注释帧要直接跳过**。完整代码抄 `api.md` 第 7.2 节。
5. **两种错误都要处理**：请求阶段失败 → HTTP 400 + `{"error":{"code","message"}}`；流已开始后失败 → `event: error`（此时 HTTP 仍是 200）。
6. **按 `code` 分支，不要解析中文文案**。
7. **四个界面状态**：空闲、流式中（按钮置灰，禁止重复提交）、完成、出错（带重试按钮）。引用卡片展示 `refs` 里的文档名 + 原文片段，正文 `[n]` 与 `ref_id` 对应。

**现在就能开工**：不配密钥也能跑通（自动 Mock，返回模拟答案 + 2 条示例引用），不用等 Agent 和检索。

**需要回给后端**：前端的访问地址（协议+域名+端口），否则跨域会被拦（写进 `.env` 的 `CORS_ALLOW_ORIGINS`）。

### 给 Agent（成员五）

**你只改一个函数**：`backend/app/agent_bridge.py` 里的 `run_qa(question, history) -> AsyncIterator[QaEvent]`。`main.py` 和前端契约都不用动。

必须知道的 7 件事：

1. **只产出三种事件**：`chunk`（逐段答案增量）、`citation`（真实引用）、`done`（结束）。`tool_call` 增量可以产生，但 HTTP 层会内部消费、不下发前端。
2. **答案必须真流式**：边调模型边产出 `delta`，不能"先拿到完整答案再切块"，否则组长套件 E2E-02 判假流式。
3. **`tool_call.arguments` 是分片下发的**，不能逐片 `json.loads`，必须拼完再解析。
4. **`citation` 的 refs 必须 8 个字段齐全**：`ref_id / chunk_id / doc_name / chunk_index / score / source_path / start_line / text`，且来自真实检索结果；验收要求"引用可追溯"，不许编造。
5. **`SYSTEM_PROMPT` 里"资料不足必须明说、禁止编造制度条款"不能删**；查不到资料时答案必须包含固定串 `知识库中暂无相关信息`，且不发 citation。
6. **这些你自己控制**：工具调用次数上限 **≤3**（团队契约 `MAX_TOOL_ITERATIONS=3`）、检索结果为空时的兜底话术、工具执行失败的降级路径。
7. **工具 Schema 不是你写的**（成员三负责），你只管透传 schema、把工具结果回填进 `messages`。

**需要回给后端**：预计可联调的时间，以及 `citation` 数据能否拿到完整 8 字段（拿不到要先和成员三/四对齐）。

### 两人共同注意

| 事项 | 说明 |
|---|---|
| 服务接口 | 只有 `POST /api/chat` + `GET /health`；打开其他路径返回 404 是正常的 |
| 联调三部曲 | ①现在 Mock 联调 → ②后端配 Key 变真实 → ③Agent 接入才有真实来源 |
| 改 `.env` 必须重启 | 配置只在进程启动时读一次；`.env` 放**仓库根目录** |
| 云容器启动要 `--host 0.0.0.0` | 否则容器外一律 `connection refused` |
| 心跳帧 | 长任务空闲超过 15s 会收到 `: ping` 注释帧，解析器忽略即可 |

### 两句话总结

- **前端**：把流读对、把空 `citation` 和 `error` 事件处理掉，就能交活儿；
- **Agent**：守住「三态事件 + 真流式 + 8 字段引用 + 拒答固定串 + 轮次 ≤3」，其余自由发挥。

---

## 1. 链路与分工

```text
①前端(成员一) ──HTTP/SSE──> ②后端(成员二) ──> ③Agent(成员五) ──> ④检索(成员四)
                                   │                  │
                                   └──> ⑤Function Calling(成员三) ──> ④
```

| 段 | 负责人 | 当前状态 | 说明 |
|---|---|---|---|
| ① 前端页面 | 成员一 | 待开发 | 只需对接两个接口 |
| ② 后端 + LLM | 成员二 | ✅ **v1.1 已就绪** | 双接口、SSE、契约错误码、心跳、Mock 降级 |
| ③ Agent 编排 | 成员五 | 待接入 | 接入点：`app/agent_bridge.py` 的 `run_qa` |
| ④ 检索 | 成员四 | 待接入 | 产出文本片段 + 完整来源字段 |
| ⑤ 工具调用 | 成员三 | 待接入 | 定义 Schema，后端只做透传 |

**结论**：前端现在就能开工（后端 v1.1 可用）；Agent 可接入；真实"引用来源"要等 ④/⑤ 就绪。

---

## 2. 唯一接口契约（速查）

服务只暴露两个接口；`/docs`、`/redoc`、`/openapi.json` 仍关闭（404）。

```text
POST /api/chat    问答（SSE 流式；stream:false 为调试接口）
GET  /health      健康检查
```

### 2.1 请求体

| 字段 | 类型 | 必填 | 约束 | 说明 |
|---|---|---|---|---|
| `question` | string | ✅ | 去空白后 1–2000 字符 | 用户问题 |
| `session_id` | string | ❌ | ≤64 字符 | 会话标识，服务端仅回显，**不存会话** |
| `top_k` | int | ❌ | 1–20，默认 5 | 检索条数（待检索接入后生效） |
| `history` | array | ❌ | ≤100 条 | 历史消息，服务端按 `MAX_HISTORY_TURNS`（默认 10 轮）截断 |
| `stream` | bool | ❌ | 默认 true | `false` 返回一次性 JSON（调试用） |
| `conversation_id` | string | ❌ | ≤64 字符 | **已弃用**旧字段名，兼容保留 |

`history` 元素：`{"role": "user"|"assistant"|"system", "content": "..."}`，`content` ≤8000 字符；未知字段忽略、不报错。

### 2.2 流式事件（`stream: true`）

| 顺序 | 事件名 | data | 说明 |
|---|---|---|---|
| 1 | `start` | `{"message_id","session_id","contract_version":"1.1"}` | 必须第一帧 |
| 2..N | `token` | `{"delta": "员工"}` | 增量文本，拼接即完整答案 |
| 可选 | `tool_call` | `{"tool","args","call_id"}` | 待 Agent 接入后启用 |
| 可选 | `tool_result` | `{"tool","call_id","ok","hit_count","latency_ms"}` | 待 Agent 接入后启用 |
| N+1 | `citation` | `{"refs":[{"ref_id","chunk_id","doc_name","chunk_index","score","source_path","start_line","text"}]}` | 有引用才发，refs 必须非空 |
| 任意 | `error` | `{"code","message","fatal"}` | fatal:true 后不会再有 token |
| N+2 | `done` | `{"finish_reason":"stop"}` | 必须最后一帧 |

原始帧样子（帧之间以空行分隔；`: ping` 是心跳注释，可能出现）：

```text
event: start
data: {"message_id":"m-001","session_id":"s-1","contract_version":"1.1"}

event: token
data: {"delta": "员工"}

event: citation
data: {"refs":[{"ref_id":1,"chunk_id":"01-员工手册-2024版.md::c0003","doc_name":"01-员工手册-2024版.md","chunk_index":3,"score":0.83,"source_path":"tests/fixtures/kb/01-员工手册-2024版.md","start_line":42,"text":"员工累计工作满 1 年不满 10 年的，享有带薪年假 5 个工作日。"}]}

event: done
data: {"finish_reason": "stop"}
```

### 2.3 非流式响应（`stream: false`，调试接口）

```json
{
  "answer": "根据《员工手册（2024 版）》……[1]",
  "refs": [ { "ref_id": 1, "chunk_id": "...", "doc_name": "...", "chunk_index": 3, "score": 0.83, "source_path": "...", "start_line": 42, "text": "..." } ],
  "message_id": "m-001",
  "session_id": "s-1"
}
```

### 2.4 错误处理

**开流前（HTTP 400 + JSON）**：

```json
{"error": {"code": "EMPTY_QUESTION", "message": "question 不能为空"}}
```

| code | HTTP | 场景 |
|---|---|---|
| `EMPTY_QUESTION` | 400 | 问题缺失/空白 |
| `QUESTION_TOO_LONG` | 400 | 长度 > 2000 |
| `INVALID_PARAMS` | 400 | 其他参数不合法 |

**开流后（SSE `error` 事件，HTTP 仍是 200）**：

| code | fatal | 场景 |
|---|---|---|
| `LLM_TIMEOUT` | true | 模型调用超时 |
| `LLM_UPSTREAM_ERROR` | true | 上游 4xx/5xx、连接失败 |
| `LLM_AUTH_ERROR` | true | 密钥无效/无权限 |
| `LLM_RATE_LIMIT` | true | 触发限流 |
| `STREAM_ABORTED` | true | 流中未预期异常 |
| `TOOL_ARG_INVALID` / `UNKNOWN_TOOL` / `MAX_TOOL_ITERATIONS` / `RETRIEVAL_ERROR` | false | 工具/检索类错误，Agent 应降级继续作答 |

### 2.5 三条硬约束（违反就会出问题）

1. **只能用 POST**，浏览器地址栏直接敲会返回 404/405，这不是故障。
2. **流式一旦开始，错误只能通过 `error` 事件表达**——响应头已发出，HTTP 状态码改不了。所以前端既要处理"请求阶段的 4xx"，也要处理"流中的 error 事件"。
3. **服务端不保存对话历史**，每次请求都要把 `history` 带上；`session_id` 只是回显。

### 2.6 健康检查

```bash
curl http://127.0.0.1:8000/health
```

```json
{"status":"ok","contract_version":"1.1","kb_loaded":true,"llm_reachable":true,"mode":"mock"}
```

---

## 3. 前端作业单（成员一）

### 3.1 页面状态机

```text
idle ──发送──> streaming ──done──> done ──再次发送──> streaming
                  │
                  └──error──> error ──点击重试──> streaming
```

必须实现的 4 个状态：**空闲 / 流式中 / 完成 / 出错**。流式过程中禁止重复提交（按钮置灰）。

### 3.2 必须处理的 4 个边界

| 边界 | 处理方式 |
|---|---|
| `citation` 事件没来（无引用） | 来源区域整体隐藏或显示"暂无引用"，**不能崩** |
| `error` 事件到达 | 立即停止读取流，展示错误提示，保留已显示的答案片段；`fatal:true` 时不会再有 done |
| 用户中途关页面 | 后端会自动停止生成，前端无需额外处理 |
| 连续提问 | 每轮结束后把 `{role, content}` 追加进 `history` 再发下一轮 |

### 3.3 读流方式（关键）

**不能用 `EventSource`**——它只支持 GET，无法发 POST JSON。必须用 `fetch` + `response.body.getReader()`，按 `\n\n` 切帧并保留残帧，**跳过 `:` 开头的心跳注释帧**。

完整可运行代码见 [`api.md` 第 7.2 节](api.md)，直接复制即可，其中已处理：

- 多字节中文被 TCP 分包截断的问题（`TextDecoder(..., {stream: true})`）；
- 一次读到多帧 / 半帧的拆包问题；
- 心跳注释帧；
- 非 2xx 时的统一错误体解析。

### 3.4 展示要求（对应验收）

| 位置 | 要求 |
|---|---|
| 答案区 | 增量渲染，像打字机一样逐步出现 |
| 来源区 | 显示文档名 + 片段文本，可折叠；分数可作次要信息显示；正文 `[n]` 与 `ref_id` 对应 |
| 加载态 | 发送后立即显示，首帧到达后可换成打字效果 |
| 错误态 | 显示可读文案 + 重试按钮，不要直接把 `code` 甩给用户 |

### 3.5 需要你提供

**前端运行地址（协议 + 域名 + 端口）**，例如 `https://xxx-5173.cnb.run`。写进仓库根目录 `.env` 的 `CORS_ALLOW_ORIGINS`，否则浏览器会拦截跨域请求。

> 本地开发默认已放行 `http://localhost:5173` 与 `http://localhost:3000`。

---

## 4. Agent 作业单（成员五）

### 4.1 唯一接入点

文件：`backend/app/agent_bridge.py`

```python
async def run_qa(question: str, history: Sequence[Message | dict] | None = None) -> AsyncIterator[QaEvent]:
```

现在的实现是"组装 messages → 直接调模型"。你把它替换成 Agent 循环即可：

```text
判断是否需要检索 → 需要则调工具 → 拿片段 → 回传模型 → 生成答案
```

**`main.py` 与前端契约都不用改**，这是当初分层的意义。

### 4.2 必须产出的三种事件

```python
QaEvent(kind="chunk",    chunk=StreamChunk(kind="content", delta="..."))   # 逐段答案（真流式）
QaEvent(kind="citation", refs=[CitationRef(ref_id=1, chunk_id="...", doc_name="...", chunk_index=3, score=0.83, source_path="...", start_line=42, text="...")])
QaEvent(kind="done",     chunk=StreamChunk(kind="finish", finish_reason="stop"))
```

- `kind="chunk"` 里的 `chunk.kind="tool_call"` **不会下发前端**，可以放心产出；
- `citation` 必须在 `done` 之前产出，refs 非空才发；
- `CitationRef` 的 8 个字段缺一不可；
- 答案正文用 `[n]` 标注引用，`n` 与 `ref_id` 一一对应；
- 检索为空/不相关时，答案包含固定串 `知识库中暂无相关信息`，且不发 `citation`；
- 工具调用轮次上限 **≤3**。

### 4.3 模型调用用现成封装

```python
from backend.app.llm import stream_chat   # 仓库根运行；backend/ 目录内用 from app.llm import ...

async for chunk in stream_chat(messages, tools=my_tools, tool_choice="auto"):
    if chunk.kind == "content":
        yield QaEvent(kind="chunk", chunk=chunk)
    elif chunk.kind == "tool_call":
        ...
    elif chunk.kind == "finish":
        ...
```

要点：

- `tools` / `tool_choice` **原样透传**，后端不解析、不校验——Schema 归成员三；
- `tool_call.arguments` 是**增量拼接后的 JSON 字符串**，需要自己 `json.loads`；
- 有密钥走真实模型，无密钥自动走 Mock，**你本地不配 Key 也能跑通流程**；
- 流式：`stream_chat` 本身是 async generator，天然支持边收边 yield。

工具调用增量的典型拼接方式（OpenAI 兼容协议）：

```python
buffer: dict[int, dict] = {}
async for chunk in stream_chat(messages, tools=tools):
    if chunk.kind == "tool_call" and chunk.tool_call:
        idx = int(chunk.tool_call.get("index", 0))
        slot = buffer.setdefault(idx, {"name": "", "arguments": ""})
        slot["name"] = chunk.tool_call.get("name") or slot["name"]
        slot["arguments"] = chunk.tool_call.get("arguments") or slot["arguments"]

for idx in sorted(buffer):
    call = buffer[idx]
    args = json.loads(call["arguments"] or "{}")
    result = dispatch(call["name"], args)      # 调成员三/四的模块
    messages.append({"role": "tool", "tool_call_id": ..., "content": json.dumps(result, ensure_ascii=False)})
```

### 4.4 两条不能碰的红线

1. **`citation` 必须真实来自检索结果**，8 个字段与检索返回一一对应。验收明确要求"引用来源真实、可追溯"，不要为了界面好看编造。
2. **`SYSTEM_PROMPT` 里"资料不足必须明说、禁止编造制度条款"不能删**。这是验收硬要求（"不得凭空编造企业制度"），你可以调整措辞，但这条语义必须保留。

### 4.5 你需要自己控制的事

- **工具调用次数上限 ≤3 轮**，防止死循环；
- 检索结果为空时的兜底话术（固定串 `知识库中暂无相关信息`）；
- 工具执行失败时的降级路径（继续答 or 明确报错）。

这些都发生在 `run_qa` 内部，后端不介入。

---

## 5. Function Calling 边界（成员三）

| 事项 | 归属 |
|---|---|
| 工具 Schema 定义（名称、描述、参数类型、必填项） | **你** |
| 工具注册与查找 | **你** |
| 参数解析与校验、未知工具处理 | **你** |
| 工具执行结果整理为模型可消费格式 | **你** |
| 把 `tools` 参数传给模型 | 后端（原样透传） |
| 解析模型返回的 `tool_calls` | 后端已解析成增量，Agent 负责拼接 |
| 决定何时调用工具、调几轮 | Agent（成员五） |

你只需要保证：**Schema 是合法的 OpenAI function calling 结构**，后端会把它原样放进请求体。

**重要**：`citation` 的 8 个字段来自检索结果，`get_Rag`/工具返回值不能只给编号，必须把完整 hits（含 `source_path/start_line/text`）透传给 Agent。

```python
tools = [{
    "type": "function",
    "function": {
        "name": "kb_search",
        "description": "在企业知识库中检索相关文本片段",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "检索关键词"}},
            "required": ["query"],
        },
    },
}]
```

---

## 6. 需要你回给我的三项（不确认会卡住联调）

| # | 事项 | 谁提供 | 不给的后果 |
|---|---|---|---|
| 1 | 前端运行地址（协议+域名+端口） | 成员一 | 浏览器跨域被拦，页面调不通接口 |
| 2 | 检索结果能否直接产出 8 字段（`chunk_id / doc_name / chunk_index / score / source_path / start_line / text`） | 成员四（经成员三/五透传） | `citation` 无法通过"引用真实性"自动校验 |
| 3 | Agent 预计可联调时间 | 成员五 | 无法排期端到端联调，只能各自 Mock |

---

## 7. 联调顺序（三步走，谁都不必等谁）

**第一步：Mock 联调（现在就能做）**

前端直接调后端，后端未配密钥时自动返回模拟答案 + 2 条示例引用。

```bash
curl -N -X POST http://<后端地址>:8000/api/chat \
  -H "Content-Type: application/json" \
  -d '{"question":"员工年假有几天？","stream":true}'
```

验证点：能逐帧收到、事件顺序正确（start→token→citation→done）、前端渲染不崩。

**第二步：真实模型（后端已具备）**

后端 `.env`（仓库根目录）填 `LLM_API_KEY`，重启。行为不变，只是答案变真实。

**第三步：接入 Agent**

成员五替换 `run_qa`，`citation` 开始有真实内容。此时才具备完整问答闭环。

---

## 8. 验收清单

### 前端（成员一）

- [ ] 输入问题后答案逐字出现，不是一次性弹出
- [ ] 答案下方展示文档名与片段文本，正文 `[n]` 与引用卡片对应
- [ ] 没有 `citation` 事件时来源区不崩
- [ ] 请求失败或收到 `error` 事件时有可读提示 + 重试按钮
- [ ] 流式过程中不能重复提交
- [ ] 连续提问时 `history` 正确累积
- [ ] 忽略 `: ping` 心跳注释帧

### Agent（成员五）

- [ ] 输入问题后能触发检索工具（需要时）
- [ ] 检索结果能正确回传模型并生成答案
- [ ] `citation` 与检索结果一一对应，8 字段齐全，不伪造
- [ ] 答案正文 `[n]` 与 `ref_id` 对应
- [ ] 知识库无相关内容时明确说"信息不足"，不编造（固定串 `知识库中暂无相关信息`）
- [ ] 工具调用次数有上限（≤3），不会死循环
- [ ] 答案是真流式（首 token 明显早于流结束）

### 联调（全员）

- [ ] 前端 → 后端 → Agent → 检索 → 模型 → 前端，整条链路跑通
- [ ] 前端展示的引用能追溯到真实文档片段（`source_path` + `start_line` 对得上）
- [ ] 断开浏览器后，后端日志出现"客户端已断开"记录
- [ ] `GET /health` 返回 `status: ok` 且 `contract_version: "1.1"`

---

## 9. 常见坑

| 现象 | 原因 | 解决 |
|---|---|---|
| 前端用 `EventSource` 报错/发不出请求 | 它只支持 GET | 改 `fetch` + `getReader()` |
| `connection refused` | 服务没起，或只绑了 `127.0.0.1` | 启动加 `--host 0.0.0.0` |
| 打开根路径返回 `{"detail":"Not Found"}` | 只有两个注册接口 | 正常现象，用 curl 或前端调 |
| 答案一次性全部出现 | 中间有代理缓冲 | 后端已设 `X-Accel-Buffering: no`；前面若有 Nginx 需 `proxy_buffering off;` |
| 改了 `.env` 不生效 | 配置只在进程启动时读 | 必须重启服务；`.env` 放仓库根目录 |
| 浏览器报 CORS 错误 | 前端地址不在白名单 | 把地址给后端，加进 `CORS_ALLOW_ORIGINS` |
| 前端解析报错/卡住 | 没跳过 `: ping` 心跳帧 | 遇到 `:` 开头的行直接 continue |
| 引用卡片是空的 | 后端没发 `citation` 或字段名不对 | 用 `curl -N` 看原始流，对照 `api.md` §2.2 |
| 问什么都答"年假 5 天" | 还在 Mock 模式 | 配 `LLM_API_KEY` 后重启，或等 Agent 接入 |

---

## 附录 A：环境变量（全部为占位符，不要提交真实密钥）

`.env` 放在**仓库根目录**，模板见根目录 [`.env.example`](../../.env.example)。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `LLM_PROVIDER` | `deepseek` | `deepseek` / `dashscope` / `zhipu` / `openai` / `custom` |
| `LLM_API_KEY` | 空 | 留空自动进 Mock 模式；也可用供应商变量（`DEEPSEEK_API_KEY` 等） |
| `LLM_BASE_URL` | 预设值 | 仅 `custom` 或接内网网关时填写 |
| `LLM_MODEL` | 预设值 | 覆盖默认模型名 |
| `LLM_TIMEOUT_SECONDS` | `60` | 秒（旧名 `LLM_TIMEOUT` 兼容） |
| `LLM_MAX_TOKENS` | `1024` | — |
| `LLM_TEMPERATURE` | `0.3` | 0~2 |
| `APP_HOST` / `APP_PORT` | `0.0.0.0` / `8000` | 云容器必须绑 `0.0.0.0` |
| `CORS_ALLOW_ORIGINS` | `localhost:5173,3000` | 逗号分隔（旧名 `CORS_ORIGINS` 兼容） |
| `MAX_HISTORY_TURNS` | `10` | 服务端截断历史轮数 |
| `MOCK_DELAY_MS` | `20` | Mock 每帧延迟 |
| `FORCE_MOCK` | `false` | `true` 时强制 Mock |
| `MOCK_TOOL_CALL` | `false` | `true` 时 Mock 先模拟一次工具调用 |
| `LOG_LEVEL` | `INFO` | — |

本项目要求 **Python ≥ 3.10**。

---

## 附录 B：本地启动（给需要自测的同学）

```bash
# 在仓库根目录执行
python -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt   # Windows: backend\.venv\Scripts\python.exe -m pip ...
cp backend/.env.example backend/.env                                  # 不填密钥也能跑（Mock 模式）

# 方式一（团队规范，推荐）：从仓库根目录启动
backend/.venv/bin/python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000

# 方式二：进入 backend 目录启动（同样支持）
cd backend
.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

自测：

```bash
# 自动化测试（无需密钥、不联网）；在 backend/ 目录执行
.venv/bin/python -m pytest -q

# 接口冒烟（回到仓库根目录；需先启动服务）
cd ..
bash backend/scripts/smoke_test.sh
```

---

## 变更记录

| 版本 | 日期 | 变更 | 影响 |
|---|---|---|---|
| v0.1 | 2026-10-28 | 初版，契约冻结（仅一个接口 `POST /api/chat`） | 前端/Agent 可开工 |
| v0.1.1 | 2026-10-28 | 补充「三十秒速览」：前端 7 条、Agent 7 条 | 可直接转发 |
| **v1.1** | 2026-10-28 | 事件名 `start/token/citation`；`CitationRef` 8 字段；400 契约错误码 + `error.fatal`；新增 `GET /health` 与心跳；吸收 `LLM_AUTH_ERROR/LLM_RATE_LIMIT`；`stream:false` 保留为调试接口；`.env` 优先 `backend/.env`（兼容仓库根）；启动命令支持 `backend.app.main` | 前端按新事件名对接；Agent 按 `QaEvent` 三态接入 |
