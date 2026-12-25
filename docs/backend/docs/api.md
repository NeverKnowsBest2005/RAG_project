# 后端接口契约（v1.1 · 字段字典与联调速查）

> 面向：前端（成员一）、Function Calling（成员三）、Agent（成员五）
> 服务地址示例：`http://localhost:8000`
> 团队总契约：**以成员六 `docs/接口规范.md` 为准**；本文是后端实现的字段字典与联调速查，二者冲突时以团队文档为准并立刻告知后端修正。
> 契约版本：**v1.1**（v1.0 + 吸收 LLM_AUTH_ERROR/LLM_RATE_LIMIT、心跳帧、非流式调试接口三项）

---

## 1. 接口总览

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/chat` | 问答（SSE 流式；`stream:false` 为可选调试接口） |
| GET | `/health` | 健康检查（联调/验收前先探活） |

`/docs`、`/redoc`、`/openapi.json` 已关闭（访问返回 404）；**只有这两个接口**，本文件就是字段字典。

---

## 2. POST /api/chat

### 2.1 请求

```http
POST /api/chat
Content-Type: application/json; charset=utf-8
Accept: text/event-stream
```

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `question` | string | 是 | — | 去除首尾空白后 **1–2000 字符** |
| `session_id` | string | 否 | 服务端生成 UUID | 会话标识，≤64 字符；服务端仅回显，不存会话 |
| `top_k` | int | 否 | `5` | 检索条数，允许 `1–20`（待检索模块接入后生效，当前用于回显/透传） |
| `history` | array | 否 | `[]` | 历史消息，≤100 条；服务端按 `MAX_HISTORY_TURNS`（默认 10 轮）截断 |
| `stream` | boolean | 否 | `true` | `true` 返回 SSE 流；`false` 返回一次性 JSON（调试用） |
| `conversation_id` | string | 否 | — | **已弃用**：v1.0 之前的旧字段名，保留兼容；传了它而没传 `session_id` 时，服务端把它当作 `session_id` 回显 |

`history` 元素结构：

```json
{ "role": "user", "content": "年假有几天？" }
```

- `role` 仅允许 `system` / `user` / `assistant`；
- `content` 最长 8000 字符；
- 未知字段会被忽略，不报错（向后兼容）。

请求示例：

```json
{
  "question": "员工年假有多少天？",
  "session_id": "s-20261028-001",
  "top_k": 5,
  "history": [
    { "role": "user", "content": "你好" },
    { "role": "assistant", "content": "你好，请问想了解哪方面制度？" }
  ],
  "stream": true
}
```

### 2.2 流式响应（`stream: true`）

响应头：

```text
Content-Type: text/event-stream; charset=utf-8
Cache-Control: no-cache
X-Accel-Buffering: no
```

**事件必须按顺序出现**：

| # | 事件名 | 是否必发 | 时机 | data 结构 |
|---|---|---|---|---|
| 1 | `start` | ✅ 必须第一个 | 开流后立即 | `{"message_id","session_id","contract_version"}` |
| 2 | `token` | ✅ 成功时至少 1 个 | 每产生一段答案 | `{"delta": "员工"}` |
| 3 | `tool_call` | 可选 | 模型请求调用工具（待 Agent 接入） | 见团队规范 §4.3 |
| 4 | `tool_result` | 可选 | 工具执行结果（待 Agent 接入） | 见团队规范 §4.3 |
| 5 | `citation` | 有引用时必发 | 答案结束前 | `{"refs": [ {...} ]}`，**refs 必须非空** |
| 6 | `error` | 任意时刻异常 | — | `{"code","message","fatal"}` |
| 7 | `done` | ✅ 正常结束必须最后 | 流结束 | `{"finish_reason": "stop"}` |

#### `start`

```json
{"message_id":"m-3f2a9c1b","session_id":"s-20261028-001","contract_version":"1.1"}
```

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `message_id` | string | ✅ | 本条回答的唯一 ID，便于日志与前端调试 |
| `session_id` | string | ✅ | 回显请求中的 `session_id`；未传则服务端生成 |
| `contract_version` | string | ✅ | 当前 `"1.1"`，联调时先对版本再看行为 |

#### `token`

```json
{"delta":"根据《员工手册（2024 版）》，"}
```

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `delta` | string | ✅ | **增量**文本，前端做字符串拼接。字段名固定是 `delta`，不是 `content`/`text` |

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

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `refs` | array | ✅ | **非空**；没有引用时**不要发**该事件（不是发空数组） |
| `refs[].ref_id` | int | ✅ | 从 **1** 开始连续编号，与正文 `[1]` `[2]` 对应 |
| `refs[].chunk_id` | string | ✅ | 必须与检索模块返回的 `chunk_id` 完全一致 |
| `refs[].doc_name` | string | ✅ | 文档名（含扩展名） |
| `refs[].chunk_index` | int | ✅ | 片段在文档内的序号（0 起） |
| `refs[].score` | float | ✅ | 相关性分数，`[0,1]` |
| `refs[].source_path` | string | ✅ | **仓库相对路径**（正斜杠），用于验证引用真实性 |
| `refs[].start_line` | int | ✅ | 片段起始行号（1 起） |
| `refs[].text` | string | ❌（建议带） | 引用原文片段，前端展示用 |

> `source_path` + `start_line` 是硬性要求：没有它们，"引用真实性"只能靠肉眼，验收无法自动判定。

#### `error`

```json
{"code":"LLM_TIMEOUT","message":"模型响应超时（60s）","fatal":true}
```

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | string | ✅ | 必须是 §5 错误码表里的值 |
| `message` | string | ✅ | 给人看的中文说明，不得含堆栈、内部路径、API Key |
| `fatal` | bool | ✅ | `true` = 流到此结束；`false` = 可恢复，流继续（工具类错误） |

#### `done`

```json
{"finish_reason":"stop"}
```

`finish_reason` 取值：`stop` / `max_iterations` / `error`。

### 2.3 事件顺序规则（测试逐条检查）

1. `start` 必须是**第一个**事件；
2. `done` 必须是**最后一个**事件，`done` 之后不允许再有任何事件；
3. 成功时 `token` 至少出现 1 次；
4. `citation` 必须在 `done` **之前**发出；
5. 每个 `tool_call` 必须有相同 `call_id` 的 `tool_result` 配对（当前后端未发这两个事件，Agent 接入后启用）；
6. 发出 `fatal: true` 的 `error` 之后**不得**再发 `token`；可以再发 `done(finish_reason="error")`；
7. 同一轮回答内 `ref_id` 从 1 开始、连续、不重复；
8. 流正常结束时必须发 `done`。

### 2.4 心跳帧（v1.1 新增）

长任务期间（例如等待模型首 token），服务端**空闲超过 15 秒**会发送一帧 SSE 注释：

```text
: ping

```

- 注释帧以 `:` 开头、没有 `event:`/`data:` 行，**前端/测试解析器必须忽略它**，不能当成错误；
- 作用：防止代理/浏览器把长时间静默误判成断流；
- 心跳不改变事件顺序，也不占用 `token` 计数。

### 2.5 完整流示例

```text
event: start
data: {"message_id":"m-3f2a9c1b","session_id":"s-1","contract_version":"1.1"}

event: token
data: {"delta":"根据《员工手册（2024 版）》，"}

event: token
data: {"delta":"累计工作满 1 年不满 10 年的员工"}

event: token
data: {"delta":"享有带薪年假 5 个工作日[1]。"}

event: citation
data: {"refs":[{"ref_id":1,"chunk_id":"01-员工手册-2024版.md::c0003","doc_name":"01-员工手册-2024版.md","chunk_index":3,"score":0.83,"source_path":"tests/fixtures/kb/01-员工手册-2024版.md","start_line":42,"text":"员工累计工作满 1 年不满 10 年的，享有带薪年假 5 个工作日。"}]}

event: done
data: {"finish_reason":"stop"}
```

---

## 3. 非流式响应（`stream: false`，可选调试接口）

```http
HTTP/1.1 200 OK
Content-Type: application/json; charset=utf-8
```

```json
{
  "answer": "根据《员工手册（2024 版）》……[1]",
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
  ],
  "message_id": "m-3f2a9c1b",
  "session_id": "s-1"
}
```

> 仅作为调试/脚本调用用，**不参与验收用例**；前端正式链路请用 SSE。

---

## 4. 错误处理：两条通道必须分清

> **服务端在写出第一帧之前发现的错误 → HTTP 状态码 + JSON。
> 写出第一帧之后发现的错误 → SSE `error` 事件（HTTP 仍是 200）。**

### 4.1 开流前错误（JSON body）

参数校验失败返回 **HTTP 400**：

```json
{
  "error": {
    "code": "EMPTY_QUESTION",
    "message": "question 不能为空",
    "detail": [{ "loc": "body.question", "msg": "Field required", "type": "missing" }]
  }
}
```

- `detail` 是调试扩展字段，前端**只按 `code` 分支，不要解析 `message`/`detail` 文案**；
- `EMPTY_QUESTION`：`question` 缺失/空串/全空白；
- `QUESTION_TOO_LONG`：长度 > 2000 字符；
- `INVALID_PARAMS`：其他参数不合法（`history` 结构错、`stream` 非 bool、`top_k` 越界等）。

### 4.2 开流后错误（SSE `error` 事件）

```text
event: error
data: {"code":"LLM_TIMEOUT","message":"模型响应超时（60s）","fatal":true}
```

### 4.3 错误码表（v1.1）

| `code` | HTTP | `fatal` | 触发场景 |
|---|---|---|---|
| `EMPTY_QUESTION` | 400 | — | `question` 缺失或空白 |
| `QUESTION_TOO_LONG` | 400 | — | 长度 > 2000 字符 |
| `INVALID_PARAMS` | 400 | — | 其他参数不合法 |
| `LLM_TIMEOUT` | — | `true` | 模型调用超时 |
| `LLM_UPSTREAM_ERROR` | — | `true` | 模型返回 4xx/5xx、连接失败 |
| `LLM_AUTH_ERROR` | — | `true` | 密钥无效或无权限（上游 401/403） |
| `LLM_RATE_LIMIT` | — | `true` | 触发限流（上游 429） |
| `STREAM_ABORTED` | — | `true` | 流中未预期异常/客户端断开 |
| `TOOL_ARG_INVALID` | — | `false` | 工具参数缺失/类型错（待 Agent 接入） |
| `UNKNOWN_TOOL` | — | `false` | 模型请求了未注册工具（待 Agent 接入） |
| `MAX_TOOL_ITERATIONS` | — | `false` | 工具调用轮次达上限（待 Agent 接入） |
| `RETRIEVAL_ERROR` | — | `false` | 索引未加载/文件读取失败（待检索接入） |

> `LLM_AUTH_ERROR` / `LLM_RATE_LIMIT` 是 v1.1 从成员二实现吸收进契约的细分码，比笼统的 502 更准确。
> **检索为空（0 条命中）不是错误**：正常返回 200 + 兜底话术，不发 `error`。

---

## 5. GET /health

```json
{
  "status": "ok",
  "contract_version": "1.1",
  "kb_loaded": true,
  "llm_reachable": true,
  "mode": "mock"
}
```

| 字段 | 说明 |
|---|---|
| `status` | 恒为 `ok`（能响应即健康） |
| `contract_version` | 当前契约版本 `"1.1"` |
| `kb_loaded` | Mock 模式为 `true`（内置示例知识）；真实模式下需检索模块接入后才可能为 `true` |
| `llm_reachable` | Mock 恒 `true`；真实模式要求密钥与接口地址已配置 |
| `mode` | `mock` / `forced_mock` / `real` |

用途：前端/测试/验收前先探活，避免把"服务没起来"误判成"功能挂了"。

---

## 6. curl 调用示例

```bash
# 健康检查
curl http://localhost:8000/health

# 流式（-N 关闭缓冲，否则看不到逐帧效果）
curl -N -X POST http://localhost:8000/api/chat \
  -H "Content-Type: application/json" \
  -d '{"question": "员工年假有多少天？", "stream": true}'

# 非流式（调试接口）
curl -X POST http://localhost:8000/api/chat \
  -H "Content-Type: application/json" \
  -d '{"question": "员工年假有多少天？", "stream": false}'
```

---

## 7. 前端接入（成员一必读）

### 7.1 不能用 `EventSource`

`EventSource` 只支持 GET，无法发送 POST JSON。必须使用 `fetch` + `ReadableStream`。

### 7.2 完整可运行示例（v1.1 事件名）

```javascript
/**
 * 发起一次流式问答
 * @param {string} question 用户问题
 * @param {Array} history   历史消息 [{role, content}]
 * @param {object} handlers { onStart, onDelta, onCitation, onDone, onError }
 */
export async function streamChat(question, history = [], handlers = {}) {
  const { onStart, onDelta, onCitation, onDone, onError } = handlers;

  const response = await fetch("http://localhost:8000/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, history, stream: true }),
  });

  // 非 2xx：后端返回统一 JSON 错误体 {"error": {code, message}}
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const err = body.error || {};
    onError?.({ code: err.code || "HTTP_ERROR", message: err.message || "请求失败" });
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    // stream: true 保证多字节中文不会被截断成乱码
    buffer += decoder.decode(value, { stream: true });

    // 关键：按 "\n\n" 切帧；网络可能把多帧合并成一个 chunk
    const frames = buffer.split("\n\n");
    buffer = frames.pop(); // 最后一段可能不完整，留到下一轮

    for (const frame of frames) {
      if (!frame.trim()) continue;

      let eventName = "message";
      const dataLines = [];

      for (const line of frame.split("\n")) {
        if (line.startsWith(":")) continue;          // 心跳注释帧，直接忽略
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
      }
      if (!dataLines.length) continue;

      let data;
      try {
        data = JSON.parse(dataLines.join("\n"));
      } catch {
        continue; // 忽略解析失败的单帧，不中断整体流
      }

      switch (eventName) {
        case "start":    onStart?.(data); break;
        case "token":    onDelta?.(data.delta); break;
        case "citation": onCitation?.(data.refs); break;
        case "done":     onDone?.(data); break;
        case "error":    onError?.(data); break;
      }
    }
  }
}
```

### 7.3 使用示例

```javascript
await streamChat("员工年假有多少天？", [], {
  onStart: (m) => setSessionId(m.session_id),
  onDelta: (d) => setAnswer((prev) => prev + d),
  onCitation: (refs) => setRefs(refs),
  onDone: () => setLoading(false),
  onError: (e) => { setLoading(false); setError(e.message); },
});
```

### 7.4 前端注意事项

1. **不要把密钥写进前端**，前端只访问本后端；
2. 一轮对话结束后再把本轮 `{role, content}` 追加进 `history` 一起发回；
3. `citation` 事件总是在 `done` 之前到达，正文里的 `[n]` 要能对上 `ref_id`；
4. 遇到 `error` 事件要立即停止读取流并显示提示（`fatal:true` 时不会再有 `done`）；
5. 开发阶段若后端跑在 `localhost:8000`，需确认 `.env` 的 `CORS_ALLOW_ORIGINS` 包含你的前端地址（默认已含 5173 / 3000）。

---

## 8. Agent 接入（成员五必读）

### 8.1 唯一接入点

`backend/app/agent_bridge.py` 的 `run_qa()`：

```python
async def run_qa(
    question: str,
    history: Sequence[Message | dict] | None = None,
) -> AsyncIterator[QaEvent]:
    ...
```

你的 Agent 实现替换这个函数的内部逻辑，但**保持签名与返回类型不变**；`main.py` 与前端契约都不需要改。

### 8.2 必须产出的三种事件

| `QaEvent.kind` | 内容 | HTTP 层如何转 SSE |
|---|---|---|
| `chunk` | `chunk=StreamChunk(kind="content", delta="...")` | 转成 `token` 事件；`tool_call` 增量不下发前端 |
| `citation` | `refs=[CitationRef(...), ...]` | refs 非空时转 `citation` 事件；空列表则不发 |
| `done` | `chunk=StreamChunk(kind="finish", finish_reason="stop")` | 转 `done` 事件 |

- `citation` 必须在 `done` 之前产出；
- `CitationRef` 的 8 个字段缺一不可（`ref_id/chunk_id/doc_name/chunk_index/score/source_path/start_line/text`）；
- **答案要真流式**：边调模型边产出 `delta`，不要"先拿完整答案再切块"，否则 E2E-02 会判假流式；
- **拒答纪律**：检索结果为空/明显不相关时，答案必须包含固定串 `知识库中暂无相关信息`，且不发 citation；
- **工具调用轮次上限 ≤3**（团队契约 `MAX_TOOL_ITERATIONS=3`），达到上限后强制兜底作答；
- 正文用 `[n]` 标注引用，`n` 与 `refs[].ref_id` 一一对应。

### 8.3 模型调用

```python
from backend.app.llm import stream_chat   # 仓库根运行；backend/ 目录内运行时用 from app.llm import ...

async for chunk in stream_chat(messages, tools=my_tools, tool_choice="auto"):
    ...
```

- `tools` / `tool_choice` 会原样透传给模型，本模块不做任何工具语义处理；
- `chunk.kind == "tool_call"` 时，`chunk.tool_call["arguments"]` 是**增量拼接后的 JSON 字符串**，需自行 `json.loads`；
- 无密钥时自动返回 Mock 流，Agent 开发阶段无需密钥也能跑通流程；
- 模型异常统一抛 `LLMError`（带 `code`）。

### 8.4 引用来源要求

`refs` 必须来自真实检索结果（`doc_name / chunk_id / chunk_index / score / source_path / start_line / text`），**禁止为了让界面好看而伪造**。测试会打开 `source_path` 指向的文件，验证 `text` 是不是原文真实子串。

---

## 9. Mock 模式说明

- 未配置 `LLM_API_KEY`（或 `FORCE_MOCK=true`）时自动进入 Mock 模式；
- 接口协议、事件名、字段结构与真实模式**完全一致**，前端/Agent 可先联调；
- Mock 返回的 `citation` 是**示例数据**（`docs/knowledge_base/sample/...` 占位路径），只用于演示引用卡片渲染，**不代表真实知识库**；验收时必须用真实后端 + 检索模块；
- Mock 答案与示例引用都带 `[1][2]` 标记，便于前端把"正文标记 ↔ 引用卡片"先对上。

---

## 10. 变更记录

| 版本 | 日期 | 变更 | 影响 |
|---|---|---|---|
| v0.1 | 2026-10-28 | 初版（meta/answer_chunk/sources 事件） | 前端/Agent 可开工 |
| **v1.1** | 2026-10-28 | 事件名对齐团队契约（start/token/citation）；`Source`→`CitationRef` 8 字段；错误 400 + 契约错误码；`error.fatal`；新增 `GET /health` 与 15s 心跳；吸收 `LLM_AUTH_ERROR/LLM_RATE_LIMIT`；`stream:false` 保留为调试接口 | 前端按新事件名对接；Agent 按 `QaEvent` 三态接入 |
