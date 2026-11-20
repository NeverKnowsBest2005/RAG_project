# 协作规范（CONTRIBUTING）

> 维护人：成员六（项目统筹 / 集成测试 / 质量保障）
> 本文件是**强制约定**。有异议请在群里提，确认后由成员六修改本文件；不要各自按自己的习惯来。

---

## 1. 目录结构

```
RAG_project/
├── README.md                  # 分工说明（原始文档，勿改）
├── CONTRIBUTING.md            # 本文件：协作规范
├── requirements-test.txt      # 集成测试的可选增强依赖
├── .gitignore
│
├── frontend/                  # ── 成员一：前端
│   ├── src/
│   ├── package.json
│   └── README.md              # 启动说明 + 接口对接说明
│
├── backend/                   # ── 成员二：后端 API + LLM 接入（单层目录）
│   ├── .env.example           # 环境变量模板（只放占位符）
│   ├── requirements.txt       # 后端运行依赖
│   ├── pytest.ini
│   ├── __init__.py            # 让仓库根可用 backend.app.* 导入
│   ├── app/
│   │   ├── main.py            # FastAPI 入口 / SSE / 心跳
│   │   ├── config.py          # 读 .env + 启动自检
│   │   ├── schemas.py         # 契约数据模型
│   │   ├── sse.py             # SSE 编码
│   │   ├── errors.py          # 错误码 + 异常处理
│   │   ├── llm.py             # 统一模型调用
│   │   ├── mock_llm.py        # Mock 流
│   │   ├── providers.py       # 供应商预设
│   │   ├── agent_bridge.py    # Agent 挂载点
│   │   └── agent_mock_llm.py  # 无密钥时的 Agent 模型替身
│   ├── docs/                  # handover.md / api.md
│   ├── scripts/               # smoke_test.sh
│   ├── tests/                 # 后端 pytest 用例
│   └── README.md              # 后端启动 / 接口 / 测试说明
│
├── agent/                     # ── 成员五：Agent 调度
│   ├── orchestrator.py        # 问答主循环
│   ├── _env.py                # 模型调用与消息类型
│   └── README.md
│
├── tools/                     # ── 成员三：Function Calling
│   ├── registry.py            # 工具注册表（name → schema + handler）
│   ├── function_calling.py    # ★ 对外入口：TOOLS_SCHEMA + execute_tool
│   ├── __init__.py
│   └── README.md
│
├── retrieval/                 # ── 成员四：文档处理与朴素检索
│   ├── loader.py              # 读取 + 清洗
│   ├── chunker.py             # 切分
│   ├── index.py               # 倒排索引 / 打分
│   ├── searcher.py            # 统一检索入口
│   ├── selfcheck.py           # 检索自检
│   └── README.md
│
├── knowledge_base/            # 知识库数据
│   └── sample/                # 示例文档
│
├── tests/                     # ── 成员六：集成测试
│   ├── README.md              # 测试指南：怎么跑、怎么加用例
│   ├── protocol.py            # 接口契约的可执行定义
│   ├── base.py                # 测试基座：启动假后端 / 连真后端
│   ├── fake_server.py         # 契约参考实现（假后端）
│   ├── mocks/                 # 可脚本化 LLM / 检索替身
│   └── fixtures/              # 测试知识文档 + 问题集
│
└── docs/                      # ── 成员六
    ├── 接口规范.md             # ★ 全组契约，改代码前先看这个
    ├── 测试报告模板.md
    ├── 验收清单.md
    └── 部署与启动说明.md
```

**包导入约定：** 业务模块从**仓库根目录**导入；后端既可从根目录用包路径导入，也可在 `backend/` 目录内用 `app.*` 导入：

```python
from agent.orchestrator import run_qa
from retrieval.searcher import search
from tools.function_calling import execute_tool
from backend.app.main import app          # 仓库根目录
# 在 backend/ 目录内也可以：from app.main import app
```

因此启动业务脚本默认在仓库根目录执行，或把根目录加入 `PYTHONPATH`；后端按上面的两种方式之一启动。不要写 `sys.path.append('../..')` 这类相对路径 hack。

---

## 2. Git 分支模型

### 分支列表

| 分支 | 用途 | 谁能推 | 保护 |
|---|---|---|---|
| `main` | 可运行、可演示的稳定版本 | **只有成员六合并** | ✅ 禁止直接 push |
| `dev` | 集成分支，每天汇总 | 成员六 | ✅ |
| `feat/frontend` | 成员一长期分支 | 成员一 | — |
| `feat/backend` | 成员二长期分支 | 成员二 | — |
| `feat/tools` | 成员三长期分支 | 成员三 | — |
| `feat/retrieval` | 成员四长期分支 | 成员四 | — |
| `feat/agent` | 成员五长期分支 | 成员五 | — |
| `chore/qa` | 成员六（测试/文档） | 成员六 | — |

### 流程

```
任务分支  feat/backend-sse
    │  PR
    ▼
成员长期分支  feat/backend
    │  PR（由成员六审查）
    ▼
集成分支  dev        ←── 在这里跑 tests/ 全套
    │  验收通过
    ▼
稳定分支  main
```

**规则：**

1. **绝不直接在 `main` 上提交。** 成员六负责合并，其他人在自己的分支上工作。
2. 一个功能一个分支，命名 `feat/<scope>-<简短描述>`，例如 `feat/retrieval-bm25`、`fix/backend-sse-keepalive`。
3. 分支生命周期不超过 5 天。超过就说明任务切得太大，拆开。
4. 每天下班前把自己的长期分支推到远端（哪怕没写完，加个 `wip:` 提交也行），避免最后一天大爆炸。
5. **合并前必须先 rebase 最新 `dev`**，冲突自己解，不要让成员六去猜你想保留哪一边。

### 提交信息规范

格式（Conventional Commits 精简版）：

```
<type>(<scope>): <一句话说明>

<可选：为什么要改，而不是改了什么>
```

* `type` 只能是：`feat` `fix` `docs` `test` `refactor` `chore` `perf`
* `scope` 只能是：`frontend` `backend` `tools` `retrieval` `agent` `qa` `docs`

**好的例子：**

```
feat(backend): 实现 /api/chat 的 SSE 流式响应
fix(retrieval): 修正 BM25 分词在中文短句上召回为空的问题
test(qa): 补充检索结果为空的兜底用例
docs(qa): 冻结接口规范 v1.0
```

**禁止的提交信息：**

```
update                          ← 看不出改了什么
修改                          ← 同上
fix bug                         ← 哪个 bug
最终版 / 真的最终版 / 最终版2  ← 无法回溯
```

### 绝对不要提交的东西

- `.env`（只提交 `.env.example`）
- 任何 API Key / token / 密码
- `node_modules/`、`.venv/`、`__pycache__/`
- 本机绝对路径（比如 `C:\Users\MECHREVO\...`）
- 大文件（>5MB 的知识库样本、模型权重）

---

## 3. 接口变更流程（最容易出事的地方）

**核心原则：接口是六个人的公共财产，任何人不得单方面修改。**

要改接口，必须按这个顺序：

1. 先改 `docs/接口规范.md`，并把 `契约版本` 从 `v1.0` 升到 `v1.1`
2. 在群里说明：**改什么 / 为什么改 / 影响哪几个人 / 需要谁配合**
3. 受影响的人**回复确认**（至少要有成员一、二、五中的一个）
4. 确认之后，才允许动代码

> 反面案例：成员二自己把 SSE 的 `token` 字段从 `delta` 改成了 `content`，前端没跟上，联调当天白干一下午。这种事发生一次就够了。

---

## 4. 每个成员提交代码前必须自查

- [ ] 在**干净环境**下按自己的 README 能启动
- [ ] 自己的模块**能独立运行**（不依赖别人还没写完的代码，缺的地方用 mock）
- [ ] 自己的单测能跑通
- [ ] 没有提交 `.env` / key / 绝对路径
- [ ] 自己的 README 更新了（启动命令、依赖、环境变量）

---

## 5. 代码审查（Pull Request）

* 目标分支是 `dev` 的 PR，**必须**由成员六审查后才能合并
* PR 描述里必须写：**改了什么 / 怎么验证的 / 有没有影响接口**
* 审查不通过的标准（成员六会直接打回）：
  * 接口与 `docs/接口规范.md` 不一致
  * `tests/` 里的 P0 用例有回归
  * 提交里含密钥
  * 单文件超过 800 行（说明该拆了）

---

## 6. 进度同步

**每天在群里发三条**（不要写小作文，三行就够）：

```
已完成：xxx
当前卡点：xxx（没有就写"无"）
明天计划：xxx
```

**卡点超过 4 小时没人理，直接 @ 成员六。** 统筹的价值就在这里，不要自己硬扛到截止日。

---

## 7. 测试准入规则

`dev` 合并到 `main` 的唯一标准：

```bash
# 在仓库根目录执行
python -m unittest discover -s tests -t . -v
```

**P0 用例必须 100% 通过，否则不许合并。**

测试使用说明见 `tests/README.md`。
