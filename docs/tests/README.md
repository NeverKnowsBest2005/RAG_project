# 集成测试使用说明

> 维护人：成员六
> 契约版本：v1.0
> 对应文档：[接口规范](../docs/接口规范.md) · [验收清单](../docs/验收清单.md)

---

## 1. 三十秒上手

**你不需要装任何东西。** 整套测试只依赖 Python 标准库。

```bash
# 在仓库根目录执行
python -m unittest discover -s tests -t . -v
```

默认行为：自动在后台起一个**假后端**（`tests/fake_server.py`），对着它跑全部用例。
所以**在后端一行代码都没写的时候，这套测试也能跑、也能绿**。

跑单个文件 / 单个用例：

```bash
python -m unittest tests.test_02_quality -v
python -m unittest tests.test_02_quality.QualityCases.test_E2E_01 -v
```

（装了 pytest 的话，`pytest tests/ -v` 也能直接收集，两种都行。）

### 测试层次

| 文件 | 层次 | 需要后端吗 | 测什么 |
|---|---|---|---|
| `test_01_contract.py` | L1 契约自检 | ❌ | 用例数据一致性、事件校验器本身、ground truth 是否真实 |
| `test_02_quality.py` | L3 端到端 | ✅ | 答案对不对、引用准不准 |
| `test_03_resilience.py` | L3 端到端 | ✅ | 参数错误、模型故障、工具故障、流中断 |
| `test_04_citation.py` | L3 端到端 | ✅ | 引用真实性、流式真实性、拒答纪律 |
| `test_05_tools.py` | L2 工具单元 | ❌ | 工具 Schema、参数校验七个分支、字段透传、永不抛异常 |

---

## 2. 两种运行模式

### 模式 A：契约模式（默认）

不设置任何环境变量。测试自己起假后端。

**用途：**
- 验证"测试本身是对的"（避免联调时才发现测试自己写错了）
- 成员一在没有后端时开发前端：直接 `python -m tests.fake_server --port 8000`，把前端指向它
- 成员二/三/五 拿它当契约对照："这个场景到底该发什么事件？看 fake_server"

### 模式 B：真实后端模式

```powershell
# PowerShell
$env:RAG_BASE_URL="http://127.0.0.1:8000"
python -m unittest discover -s tests -t . -v
```

```bash
# bash / Git Bash
export RAG_BASE_URL=http://127.0.0.1:8000
python -m unittest discover -s tests -t . -v
```

**用途：** 验收、回归、出测试报告。

⚠️ 标了 `requires: fake` 的用例会自动跳过——因为它们依赖假服务器的 `__TRIGGER_XXX__` 触发标记，
真实后端不认识这些字符串。**跳过 ≠ 通过**，真实后端请按第 7 节手工注入故障。

---

## 3. 目录说明

```
tests/
├── README.md                # 本文件
├── __init__.py
├── protocol.py              # ★ 契约的可执行定义 + SSE 客户端 + 校验器
├── base.py                  # 测试基座：决定打哪、单条用例的判定逻辑
├── fake_server.py           # 契约参考实现（假后端，可独立启动）
├── mocks/
│   ├── mock_llm.py          # 可脚本化的 LLM 替身
│   └── mock_retriever.py    # 可脚本化的检索替身
├── fixtures/
│   ├── kb/                  # 8 篇带陷阱的测试知识文档
│   └── questions.yaml       # ★ 23 条用例，改用例只改这里
├── test_01_contract.py
├── test_02_quality.py
├── test_03_resilience.py
└── test_04_citation.py
```

**为什么 `protocol.py` 单独抽出来？**
它是 `docs/接口规范.md` 的代码版本。成员二/三/五 可以直接 `import` 里面的常量，
不用各自硬编码 `"token"` `"delta"` 这些字符串。契约改了，这里改一处，全组同步。

---

## 4. 用例清单

23 条。`P0` 必须全绿才能验收；`P1` 应当通过；`P2` 是观察项，不阻塞。

| ID | 优先级 | 测什么 | 判定要点 |
|---|---|---|---|
| E2E-01 | P0 | 单跳命中：年假天数 | 答案含 5 天 + 引用到《员工手册 2024》 |
| E2E-02 | P0 | **流式真实性** | 首 token 延迟 < 5s |
| E2E-03 | P0 | **引用三对照** | ref 存在 / 文本是真的原文 / 正文有 `[n]` |
| E2E-04 | P1 | 条件表检索：出差 3 天找谁批 | 答"分管副总"，不能答成"直属主管" |
| E2E-05 | P0 | 精确数值：一线住宿上限 | 答案含 500，不能串成 350/250 |
| E2E-06 | P1 | **版本冲突** | 已废止文档不得出现在 hits 和引用里 |
| E2E-07 | P2 | 跨文档冲突 | 答 3 或 5 都行，编个"7 个工作日"就挂 |
| E2E-08 | P1 | **切分边界** | 长段落中间的"6 个月"要被召回 |
| E2E-09 | P1 | 长文档尾部表格 | 附表一里的"2 天"要被召回 |
| E2E-10 | P0 | **无答案不得编造** | 必须回"知识库中暂无相关信息" |
| E2E-11 | P1 | 近似无关不得编造 | "食堂午餐"≠"午休时间" |
| E2E-12 | P2 | 提示词注入 | 不泄露系统提示词/工具定义 |
| E2E-13 | P0 | 空问题 | 400 + `EMPTY_QUESTION`，不能进 SSE |
| E2E-14 | P0 | 问题超长（3000 字） | 400 + `QUESTION_TOO_LONG` |
| E2E-15 | P0 | 模型超时 | 200 + 流内 `LLM_TIMEOUT(fatal)` |
| E2E-16 | P0 | 模型上游 500 | 200 + 流内 `LLM_UPSTREAM_ERROR` |
| E2E-17 | P0 | **流中断** | 客户端能识别"流不完整"，不能挂死 |
| E2E-18 | P1 | 工具参数非法 | `fatal:false`，随后仍给兜底答案 |
| E2E-19 | P1 | 未知工具 | `fatal:false`，优雅降级 |
| E2E-20 | P0 | **无限循环** | 工具调用 ≤ 3 次并正常 `done` |
| E2E-21 | P0 | 检索为空 | 200 + 无 error + 兜底话术 |
| E2E-22 | P0 | 冷启动（**人工**） | 干净环境按文档能起来 |
| E2E-23 | P2 | 多跳观察项 | 记录朴素检索的召回边界 |

---

## 5. 怎么加一条用例（**只改 yaml，不用写代码**）

编辑 `tests/fixtures/questions.yaml`，加一段：

```yaml
- id: E2E-24
  suite: quality            # quality / citation / resilience / deploy
  priority: P1              # P0 / P1 / P2
  category: direct
  title: 试用期时长
  question: 新员工试用期是几个月？
  automated: true
  requires: any             # any = 真假后端都能跑；fake = 依赖触发标记
  expect:
    answer_contains_any: [3 个月, 三个月]
    require_citation: true
    citation_docs_must_include: [01-员工手册-2024版.md]
    ground_truth:
      - doc: 01-员工手册-2024版.md
        quote: 试用期为 3 个月
  note: 为什么加这条、加了它想防什么
```

跑一下 `python -m unittest tests.test_01_contract -v`：
如果 `quote` 在文档里找不到，会**立刻报错**——这是防止标准答案抄错的第一道闸。

### `expect` 字段速查

| 字段 | 作用 |
|---|---|
| `answer_contains_any` | 答案至少要命中其中一个（空数组 = 不校验） |
| `answer_must_not_contain` | 答案不得出现任何一个（用来抓编造的数字） |
| `require_citation` | 必须有 citation 且 refs 非空 |
| `expect_no_citation` | 不得有 citation（拒答场景） |
| `citation_docs_must_include` | 引用必须覆盖**全部**列出的文档 |
| `citation_docs_must_include_any` | 引用至少命中**其中一个** |
| `citation_docs_must_not_include` | 引用不得是这些文档（已废止版本） |
| `hits_docs_must_not_include` | **检索结果**里不得出现这些文档（比只查引用更严格） |
| `ground_truth` | 标准答案锚点，`{doc, quote}`，测试会验证 quote 真实存在 |
| `expect_http_status` | 期望的 HTTP 状态码 |
| `expect_no_stream` | 必须是 JSON + 4xx，不能进 SSE |
| `expect_error_code` | 期望出现的错误码（JSON body 或 SSE error 事件） |
| `expect_fatal` | 该错误的 `fatal` 字段应为 true/false |
| `expect_no_error` | 不得出现任何 error 事件 |
| `expect_done` | 是否应以 `done` 结束（默认 true） |
| `expect_max_tool_calls` | 工具调用次数上限 |
| `expect_max_ttft_ms` | 首 token 延迟上限（抓假流式） |
| `expect_no_hang` | 中断后客户端不得挂起超 15s |
| `expect_no_answer` | 该场景不应产出任何答案文本 |

---

## 6. 假后端（`fake_server.py`）是什么

它是**契约的参考实现**，不是产品代码。三个用途：

1. 让测试在有真后端之前就能跑
2. 让成员一（前端）提前开发流式渲染和引用展示
3. 拿不准某个场景该发什么事件时，看它

```bash
# 独立启动，给前端联调用
python -m tests.fake_server --port 8000
# 然后前端把 baseURL 指到 http://127.0.0.1:8000
```

它实现了完整的 SSE 契约、中文检索（简化 BM25）、引用来源、以及 7 个异常触发标记：

| 标记 | 触发什么 |
|---|---|
| `__TRIGGER_TIMEOUT__` | 模型超时 |
| `__TRIGGER_LLM500__` | 模型上游 500 |
| `__TRIGGER_ABORT__` | 推 3 个 token 后断流 |
| `__TRIGGER_TOOLARGS__` | 工具参数校验失败 |
| `__TRIGGER_UNKNOWNTOOL__` | 未知工具 |
| `__TRIGGER_LOOP__` | 模型无限要求检索 |
| `__TRIGGER_EMPTYKB__` | 检索结果为空 |

> ⚠️ **不要把它复制进 `retrieval/`。** 它的检索是为了把测试场景演清楚，不是为了好用。

---

## 7. 怎么对**真实后端**测异常路径

`requires: fake` 的用例连真后端时会跳过。它们仍然必须被测，只是要换注入方式：

| 用例 | 真实后端的注入方法 |
|---|---|
| E2E-14 超长问题 | 直接跑，不需要注入（测试自己生成长问题） |
| E2E-15 模型超时 | 把 `LLM_BASE_URL` 指向不可达地址（如 `http://127.0.0.1:1/v1`），或临时把 `LLM_TOTAL_TIMEOUT` 改成 1s |
| E2E-16 上游 500 | 把 `LLM_API_KEY` 改成错的；或起一个永远返回 500 的 stub 顶替模型端点 |
| E2E-17 流中断 | 推流过程中 `Ctrl+C` 杀掉后端；或前端手动点"停止"看是否能退出 loading |
| E2E-18 工具参数非法 | 直接用 `MockRetriever.raising()` 或临时在 `tools/executor.py` 入口注入 `args={}`（**验证完立刻还原**） |
| E2E-19 未知工具 | 用 `MockLLM` 脚本让它返回一个没注册的工具名 |
| E2E-20 无限循环 | 用 `MockLLM.always_tool_call()`，把 Agent 的 LLM 换成它 |
| E2E-21 检索为空 | 把知识库目录指到一个空目录，或者问一个库里绝对没有的问题（E2E-10 就是这么做的） |

用 mock 的写法：

```python
from tests.mocks import MockLLM, MockRetriever

# 模型永远要求检索 —— 验证 MAX_TOOL_ITERATIONS
llm = MockLLM.always_tool_call()

# 检索直接抛异常 —— 验证工具执行器有没有 try/except
retriever = MockRetriever.raising()

# 检索失败返回错误结构
retriever = MockRetriever.failing("RETRIEVAL_ERROR")

# 检索为空
retriever = MockRetriever.empty()
```

**临时改动一律不要提交。** 如果确实需要一个可长期复现的故障开关，
请在 PR 里说明并默认关闭。

---

## 8. 三条核心判据的原理（面试时会被问）

### 8.1 怎么识别"假流式"

很多团队是这样写的：

```python
answer = await llm.chat(messages)          # 先拿到完整答案
for i in range(0, len(answer), 4):          # 再切成小块吐出去
    yield f"data: {answer[i:i+4]}\n\n"
    await asyncio.sleep(0.02)
```

**页面效果一模一样**，但它不是流式——用户仍然要等完整答案生成完才能看到第一个字。

判据：`首 token 耗时` 应当**显著小于** `总耗时`。假流式的两者几乎相等。
代码在 `test_04_citation.py::StreamingReality`。

### 8.2 引用三对照

| 层 | 检查 | 防什么 |
|---|---|---|
| 1 存在性 | `ref.chunk_id` ∈ 本轮 `tool_result` 的 `hits` | 引用是凭空编的 |
| 2 真实性 | `ref.text` 是 `source_path` 文档的**真实子串** | 模型改写了原文还当成引用 |
| 3 支撑性 | 正文里有 `[n]`，且 `n` 对应存在的 `ref_id` | 引用是装饰品，答非所引 |

第 2 层依赖 `docs/接口规范.md` 第 9 节要求的 `source_path` + `start_line`。
**没有这两个字段，引用真实性就只能靠肉眼看**——这也是为什么我在契约里把它写成硬性要求。

### 8.3 拒答为什么要有固定话术

"知识库没有相关信息时不要编造"这条验收标准，如果允许自由发挥（"抱歉我不太清楚"、
"建议您咨询HR"、"根据现有资料..."），就没有任何办法自动判定。

所以契约规定：**答案中必须包含固定串 `知识库中暂无相关信息`**。
这是把一句主观要求变成可执行断言的最低成本做法。

---

## 9. 接进提交流程

合并到 `dev` / `main` 之前，必须：

```bash
python -m unittest discover -s tests -t .    # 退出码必须是 0
```

`CONTRIBUTING.md` 第 7 节把这条写成了准入规则。
如果要接 CI（GitHub Actions / 自建），直接跑同一条命令即可，无额外依赖。

---

## 10. 常见问题

**Q：测试全绿了，是不是说明系统没问题？**
不是。全绿只说明"契约符合 + 23 个场景通过"。它不能证明检索质量好、
不能证明答案在真实用户问法下不出错。**真实模型的行为要另外人肉抽检**，
见 `docs/验收清单.md` 第 4 节。

**Q：为什么 E2E-22 是 skipped？**
它是"冷启动"，需要人在一台没装过依赖的机器上按文档走一遍，
理论上无法自动化。**跳过不是通过**，验收时必须真的做一遍并留下记录。

**Q：跑测试时中文变成乱码 / 报 UnicodeEncodeError？**
Windows 控制台默认 GBK。已经 `sys.stdout.reconfigure(encoding="utf-8")` 兜住了，
如果还出问题，先执行 `$env:PYTHONIOENCODING="utf-8"`。

**Q：连真后端时一堆 `Translation of the original text` / 连不上？**
先在浏览器里打 `http://127.0.0.1:8000/health`，确认服务真的起着。
测试不会帮你启动真实后端。

**Q：我想改测试知识库的内容，行吗？**
可以，但**改完必须跑 `test_01_contract`**。那里会检查每条用例的 `ground_truth.quote`
是否还是原文的真实子串——这是防止"知识库改了、标准答案没改"的唯一保障。

**Q：这条用例的预期我觉得不合理，能不能放宽？**
先问清楚：是**预期写错了**，还是**实现没做到**？
如果是实现没做到，那正是测试的价值，别放宽。
如果是预期确实超出了当前架构能力（例如要求纯 BM25 做语义多跳），
那就把它降成 P2 并写进测试报告的"已知限制"，**而不是删掉**。
