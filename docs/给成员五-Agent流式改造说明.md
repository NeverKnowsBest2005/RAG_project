# 给成员五：Agent 流式改造说明

> 写的人：成员六（统筹 / 集成测试）
> 你现在的状态：**68 个集成测试里，只有 1 条是红的，就是这条**
> 好消息：改动量比你想象的小得多，见第 3 节

---

## 0. 先说结论

你的 Agent 逻辑本身是对的——工具调用、异常兜底、引用构造（`_build_ref` / `_CitationBook`）
都写得很扎实，`E2E-10 无答案不编造`、`E2E-04 审批权限`、`E2E-03 引用三对照` 全过了。

**唯一的问题是：答案不是流式产出的。**

我实测的数字：

```
token 事件数 : 52
首 token     : 4.6 ms
末 token     : 11.7 ms
相邻间隔中位数: 0.121 ms
```

**52 个 token 在 7 毫秒内一次性涌出**——这不是"流式"，是"先算完整段再切成 8 字符块发出去"。

用户看到的现象：转圈 → 突然整段文字出现。需要干等模型把整段答案生成完。

---

## 1. 根因链（三行代码的事）

```
agent/agent/_env.py:65      chat() 用同步 openai 客户端、非流式 → 返回完整 Message
        ↓
orchestrator.py:457         call_model() 拿到的是完整 msg，没有增量
        ↓
orchestrator.py:430         for delta in _token_chunks(answer):   ← 只能把算好的答案切开
```

**答案在进入 `_stream_answer()` 之前就已经完整存在了**，所以这里怎么切都不可能是流式。

---

## 2. 一个常见误解：不需要改成 async

我上一轮说过"要改 `AsyncOpenAI`"，**那个建议可以撤回**。原因：

`backend/backend/app/agent_bridge.py` 里，我已经把 `run_qa` 整个生成器**搬到工作线程**里跑了：

```python
def worker():
    for item in source:              # ← 同步生成器，跑在独立线程
        push(("item", item))
threading.Thread(target=worker, daemon=True).start()
```

所以：

- **你的 `run_qa` 保持同步生成器就够了**，阻塞式 HTTP 调用不会卡住 uvicorn 的事件循环
- 你不用碰 asyncio、不用改架构、不用管线程安全
- 改动量从"重写一个模块"降到"**加一个函数 + 改一段分支**"

---

## 3. 具体怎么改（两处）

### 3.1 `agent/agent/_env.py`：加一个流式函数

在现有的 `chat()` 旁边加一个 `iter_chat()`，**不要删掉 `chat()`**，工具调用的轮次还要用它。

```python
def iter_chat(
    messages: list[dict],
    *,
    temperature: float = 0,
    tools: list[dict] | None = None,
    tool_choice: str | dict | None = None,
    model: str | None = None,
    client=None,
):
    """流式版本：先逐段 yield ("delta", 文本)，最后 yield ("message", Message)。

    与 chat() 一样用同步 openai 客户端 —— 后端的桥接层已经把 run_qa 放到
    工作线程里跑了，同步阻塞不影响事件循环。
    """
    if client is None:
        client = make_client()
    if model is None:
        model = get_model_id()

    kwargs: dict = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "stream": True,          # ← 关键：让上游逐 token 回来
    }
    if tools:
        kwargs["tools"] = tools
    if tool_choice is not None:
        kwargs["tool_choice"] = tool_choice

    content_parts: list[str] = []
    tool_calls_map: dict[int, dict] = {}

    response = client.chat.completions.create(**kwargs)
    for chunk in response:
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta

        if delta.content:
            content_parts.append(delta.content)
            yield "delta", delta.content          # ← 收到一段就吐一段

        if delta.tool_calls:
            for tc_delta in delta.tool_calls:
                idx = tc_delta.index
                slot = tool_calls_map.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if tc_delta.id:
                    slot["id"] = tc_delta.id
                if tc_delta.function:
                    if tc_delta.function.name:
                        slot["name"] = tc_delta.function.name
                    if tc_delta.function.arguments:
                        slot["arguments"] += tc_delta.function.arguments

    yield "message", Message(
        role="assistant",
        content="".join(content_parts) or None,
        tool_calls=[
            ToolCall(id=v["id"], type="function",
                     function=Function(name=v["name"], arguments=v["arguments"]))
            for _, v in sorted(tool_calls_map.items())
        ] or None,
    )
```

### 3.2 `agent/agent/orchestrator.py`：最终作答轮改成流式

看 `orchestrator.py` 第 718-750 行附近，现在是这样的：

```python
    if answer is None or not answer.strip():
        if not tool_attempted:
            answer = "抱歉，模型没有返回有效回答，请换一种问法重试。"
        else:
            messages.append({...})                    # 追加"请基于资料回答"
            final_msg = call_model(tools_enabled=False)   # ← 这里：阻塞等完整答案
            answer = _clean_text(final_msg.content)

    yield from _stream_answer(answer, citations.refs, finish_reason, usage)
```

改成：

```python
    # 走到这里说明要生成最终答案了。引用此时已经确定，先发出去（契约要求 citation 在 token 之前）
    if citations.refs:
        yield "citation", {"refs": citations.refs}

    if answer is None or not answer.strip():
        if not tool_attempted:
            answer = "抱歉，模型没有返回有效回答，请换一种问法重试。"
            for delta in _token_chunks(answer):
                yield "token", {"delta": delta}
        else:
            messages.append({
                "role": "user",
                "content": (
                    "请基于以上工具返回的 hits 回答用户问题。"
                    "只使用 hits 中真实存在的 ref_id 作为引用编号；资料不足就明确说明。"
                ),
            })

            parts: list[str] = []
            final_msg = None
            # ★ 关键改动：边收边 yield，而不是等完整答案
            for kind, payload in iter_chat(
                messages, tools=None, tool_choice="none", temperature=0
            ):
                if kind == "delta":
                    parts.append(payload)
                    yield "token", {"delta": payload}
                elif kind == "message":
                    final_msg = payload

            if final_msg is not None and getattr(final_msg, "tool_calls", None):
                raise AgentError("LLM_UPSTREAM_ERROR", "模型未按契约返回最终回答。")

            answer = "".join(parts).strip()
            if not answer:
                fallback = "抱歉，模型没有返回有效回答，请换一种问法重试。"
                for delta in _token_chunks(fallback):
                    yield "token", {"delta": delta}
    else:
        # 模型上一轮直接给了答案（没调工具）：这段是已经算好的，只能切块发
        for delta in _token_chunks(answer):
            yield "token", {"delta": delta}

    done_data: dict[str, Any] = {"finish_reason": finish_reason}
    if usage:
        done_data["usage"] = usage
    yield "done", done_data
```

同时 **`_stream_answer()` 这个辅助函数就可以删掉了**（或者只留给"检索无结果"那条兜底分支用）：

```python
# 兜底分支（第 707-716 行）保持原样即可，它输出的是固定话术，不是模型生成的
if tool_attempted and (not citations.refs or citations.best_score < RETRIEVAL_MIN_SCORE):
    yield from _stream_answer(NO_INFO_ANSWER, [], finish_reason, usage or None)
    return
```

---

## 4. 三条必须守住的顺序规则

改动后 `token` 的发出位置变了，很容易破坏下面三条（我的测试会逐条查）：

| # | 规则 | 为什么 |
|---|---|---|
| 1 | **`citation` 必须在第一个 `token` 之前** | 前端要在答案落地时就能渲染引用卡片 |
| 2 | **`done` 必须是最后一个事件** | 之后不许再有任何事件 |
| 3 | **`citation` 的 `refs` 非空才发** | 空数组不要发，契约规定"没有引用就不发这个事件" |

第 1 条最容易踩：你不能等 token 全发完再发 citation。

---

## 5. 有一个已知限制，不用管

**模型不调工具、直接回答的那条路径（第 3.2 节代码里的 `else` 分支）仍然是切块发送。**

原因：那一轮我们用的是非流式 `chat()`，拿到时答案已经完整了。要彻底解决，得让每一轮都流式，
但工具调用轮如果边流边发，一旦发现是 tool_call 就把已发出的文字变成脏数据，风险更大。

**实际影响很小**：制度类问题一定会调 `kb_search`，走的是流式路径；
直接回答的只有寒暄和"知识库无相关信息"这类固定话术。

如果要彻底解决，可以在 `tools_enabled=True` 时也流式收集、但**先缓存在内存不发给用户**，
等这一轮确定不是 tool_call 再一次性吐出——那就又回到"不流式"了，没有意义。
**保持现在的设计即可，但请在 README 里写清楚这个边界。**

---

## 6. 自测

### 6.1 单元级：`iter_chat` 能逐段产出

```bash
cd RAG_project
python -c "
import sys; sys.path.insert(0, '.')
from agent.agent import _env
msgs = [{'role': 'user', 'content': '用一句话介绍你自己'}]
count = 0
for kind, payload in _env.iter_chat(msgs):
    if kind == 'delta':
        count += 1
        print(repr(payload), end=' ')
    else:
        print('\n[done] content =', (payload.content or '')[:50])
print('delta 段数 =', count)
"
```

`delta 段数` 应该明显大于 1（模型是逐 token 返回的）。如果只有 1，说明 `stream=True` 没生效。

### 6.2 集成级：那条红测试应该变绿

```bash
# 终端 A
cd backend/backend
uvicorn app.main:app --port 8000

# 终端 B（仓库根目录）
$env:RAG_BASE_URL="http://127.0.0.1:8000"
python -m unittest tests.test_04_citation.StreamingReality -v
```

**改前的失败信息：**

```
AssertionError: 0.121 not greater than or equal to 1.0 :
相邻 token 间隔中位数只有 0.121ms —— 52 个 token 在 7.1ms 内一次性吐出，
这不是流式，是「先算完整段再切块发送」。
```

**改完后这三个测试应该全绿：**

| 测试 | 含义 |
|---|---|
| `test_at_least_two_token_events` | token 事件 ≥ 2 |
| `test_ttft_is_far_less_than_total` | 首 token 明显早于流结束 |
| `test_tokens_are_not_a_burst` | **相邻 token 间隔中位数 ≥ 1ms** |

> 注意：没有真实模型密钥时，后端会用内置替身（`agent_mock_llm.py`），
> 那个替身是一次性返回的，所以你本地可能还是看到这条红。
> **要验证真流式，需要配一个真实密钥**，或者在 `_env.iter_chat` 里加个假的逐段 yield 来自测。

### 6.3 手工看一眼

```bash
curl -N -X POST http://127.0.0.1:8000/api/chat ^
  -H "Content-Type: application/json" ^
  -d "{\"question\":\"请详细说明公司带薪年假制度的全部要点\"}"
```

`-N` 是关掉缓冲。**必须能看到 `event: token` 一行一行地慢慢滚出来**，
而不是瞬间刷满屏。这是最直观的验收方式。

---

## 7. 我已经替你改了一处，别覆盖回去

`orchestrator.py:23` 原来是：

```python
from _env import chat          # ← 只有 cwd 在 agent/ 下才能用
```

我改成了：

```python
from ._env import chat         # ← 作为包导入（agent.agent.orchestrator）时正确
```

因为后端是以 `from agent.agent import orchestrator` 方式导入的，原来的写法会
`ModuleNotFoundError`。**你合并自己分支的时候注意别把这行改回去。**

如果你希望它同时支持两种导入方式，可以写成：

```python
try:
    from ._env import chat
except ImportError:      # 被当作顶层模块导入时
    from _env import chat
```

---

## 8. 另外三件小事（顺手做掉）

| # | 位置 | 改什么 |
|---|---|---|
| 1 | `agent/agent/orchestrator.py:27` | `CONTRACT_VERSION = "1.0"` → `"1.1"`（后端已经发 1.1 了，对不齐会让联调误判） |
| 2 | `agent/README.md` 第 107/183/288 行 | 示例里的 `source_path` 从 `tests/fixtures/kb/...` 改成 `knowledge_base/sample/...`（知识库已统一迁移） |
| 3 | `agent/README.md` 第 3 行 | 契约版本 `v1.0` → `v1.1` |

---

## 9. 交付清单

- [ ] `_env.py` 新增 `iter_chat()`（保留原 `chat()`）
- [ ] `orchestrator.py` 最终作答轮改为边收边 `yield ("token", ...)`
- [ ] `citation` 在第一个 `token` 之前发出
- [ ] `done` 仍是最后一个事件
- [ ] 检索无结果的兜底话术仍然以「知识库中暂无相关信息」开头
- [ ] `from ._env import chat` 保持不变
- [ ] README 里写清楚"直接回答路径不做流式"这个已知边界

## 10. 验收标准

| 项 | 标准 |
|---|---|
| 首 token 延迟 | 明显小于流总耗时（真模型下通常是几百 ms vs 几秒） |
| token 到达节奏 | 逐段到达，相邻间隔中位数 ≥ 1ms |
| 事件顺序 | `start → [tool_call → tool_result] → citation → token×N → done` |
| 引用位置 | `citation` 在第一个 `token` 之前 |
| 兜底话术 | 无检索结果时仍包含「知识库中暂无相关信息」且不带引用 |

---

## 11. 为什么这条一定要改

`README.md` 里成员一的验收标准写着"**支持流式答案展示，能够逐步显示后端返回的生成内容**"。

如果后端是"算完再切块"，页面效果和真流式**看起来一模一样**，
但用户要等模型把整段答案生成完才看到第一个字——**这条验收标准实际上是没达成的**。

而验收时老师很可能会问"你这个是真流式吗、怎么证明"。现在我的测试能给出数字证据，
改完之后这个数字就是你们的加分项。

---

有问题当天问，别攒到联调前一天。
