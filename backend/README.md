# RAG 问答后端服务（成员二：后端 API 与 LLM 接入）· v1.1 + v2 知识库入库

FastAPI 服务，对外提供：

- `POST /api/chat` —— JSON 入参，支持 **SSE 流式**（正式）与 **一次性 JSON**（`stream:false`，调试用）；
- `GET /health` —— 健康检查，联调/验收前先探活；
- `POST/GET/DELETE /api/kb/documents`、`POST /api/kb/documents/{id}/reindex`、`GET /api/kb/stats` —— **v2 新增**：文档上传、入库状态、删除与重建索引（见 §2.1）。

对内提供统一的模型调用能力（`app/llm.py`），供 Agent 与 Function Calling 模块复用。

**核心特性**：没有配置大模型密钥也能直接启动，接口协议与真实模式完全一致（自动走 Mock），因此前端可以立刻联调，不必等密钥到位。

> 契约版本：**v1.1**。全组契约以成员六 `docs/接口规范.md` 为准，本仓库字段字典与联调说明见 [`docs/api.md`](docs/api.md) / [`docs/handover.md`](docs/handover.md)。

---

## 1. 环境要求

| 项目 | 要求 |
|---|---|
| Python | **>= 3.10**（启动时会自动校验，低于该版本直接退出并提示） |
| 依赖 | 见 `backend/requirements.txt`，全部使用宽松版本区间 |
| 大模型密钥 | 可选。不配 = Mock 模式 |

## 2. 快速开始

在**仓库根目录**执行（`.env` 默认放 `backend/` 目录，也兼容仓库根目录；启动支持 `backend.app.main` 包路径）：

```bash
# 1) 建虚拟环境（推荐，避免污染系统 Python）
python -m venv backend/.venv
source backend/.venv/bin/activate          # Windows: backend\.venv\Scripts\activate

# 2) 装依赖
python -m pip install -r backend/requirements.txt

# 3) 准备配置（不填密钥也能跑）
cp backend/.env.example backend/.env       # Windows: Copy-Item backend\.env.example backend\.env

# 4) 启动（团队规范的包路径写法）
python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
```

也可以在 `backend/` 目录内启动：`cd backend && uvicorn app.main:app --host 0.0.0.0 --port 8000`。

启动成功后会打印一段自检信息（密钥已脱敏）：

```text
========================================================
 RAG Chat API v0.2.0 启动自检（契约 v1.1）
  Python        3.12.14
  模式          mock
  供应商        deepseek
  接口地址      https://api.deepseek.com/v1/chat/completions
  模型          deepseek-chat
  密钥          (未配置)
  提示          未检测到可用密钥，已进入 Mock 模式
                接口协议与真实模式完全一致，可直接联调前端
========================================================
```

服务暴露的接口：

```text
POST http://localhost:8000/api/chat                  问答（SSE 流式）
GET  http://localhost:8000/health                    健康检查
POST http://localhost:8000/api/kb/documents          上传文档（v2）
GET  http://localhost:8000/api/kb/documents          文档列表 + 状态（v2）
GET  http://localhost:8000/api/kb/documents/{id}     单篇入库状态（v2）
DELETE http://localhost:8000/api/kb/documents/{id}   删除文档与向量（v2）
POST http://localhost:8000/api/kb/documents/{id}/reindex  重建索引（v2）
GET  http://localhost:8000/api/kb/stats              知识库统计（v2）
```

`/docs`、`/redoc`、`/openapi.json` 已关闭（访问返回 404），接口契约以 [`docs/api.md`](docs/api.md) 为准，调试用 `curl` 或 `scripts/smoke_test.sh`。

## 2.1 知识库上传与入库（v2 新增）

链路：**上传 → 校验 → 解析 → 可配置切块 → embedding → 写 Chroma → 状态可查**。

```bash
# 上传（默认异步，返回 202 + doc_id）
curl -F "file=@knowledge_base/sample/04-考勤管理制度.md" \
     "http://127.0.0.1:8000/api/kb/documents"
# 轮询状态：pending → indexing → ready / failed
curl "http://127.0.0.1:8000/api/kb/documents/<doc_id>"
# 调试用同步模式（测试里就是这么调的）
curl -F "file=@a.md" "http://127.0.0.1:8000/api/kb/documents?sync=true&overwrite=true"
```

批量导入示例知识库（成员三要验证检索时先跑这个）：

```bash
python -m backend.scripts.ingest_kb --pattern "*.md"
```

| 项目 | 说明 |
|---|---|
| 支持类型 | `.md` / `.txt` 必装可用；`.docx` 用标准库解析；`.pdf` 需装 `pypdf` |
| 大小上限 | `KB_MAX_FILE_MB`，默认 20 MB |
| 切块 | `KB_CHUNK_SIZE`（默认 500 字）/ `KB_CHUNK_OVERLAP`（默认 80 字） |
| 向量库 | Chroma 持久化在 `data/kb/chroma`（已被 `.gitignore` 忽略） |
| 原文 | 存 `data/kb/uploads`，`source_path` 指向它，保证引用可回查 |
| 文档清单 | `data/kb/manifest.json`（原子写 + `.bak`） |
| 向量化 | `KB_EMBEDDING_PROVIDER=openai` 走真实接口；没有密钥时自动回落 `hash`（**仅联调用，不是语义检索**） |

详细信息：
- 前端同学看 [`docs/给成员一-上传管理接口说明.md`](../docs/给成员一-上传管理接口说明.md)
- 检索同学看 [`docs/给成员三-入库数据与Chroma约定.md`](../docs/给成员三-入库数据与Chroma约定.md)

## 3. 三种运行模式

| 模式 | 触发条件 | 行为 |
|---|---|---|
| `mock` | 未配置密钥 | 返回模拟答案 + 示例引用，事件格式与真实模式完全一致 |
| `real` | 配置了密钥 | 真实调用大模型 |
| `forced_mock` | `.env` 里 `FORCE_MOCK=true` | 即使有密钥也走 Mock，方便前端联调时省钱 |

切换真实模型只需两步：

```bash
# backend/.env
LLM_PROVIDER=deepseek
LLM_API_KEY=sk-你的密钥
```

重启即可，**代码一行都不用改**，前端也感知不到差别。

## 4. 切换供应商

改 `.env` 里的 `LLM_PROVIDER` 即可，内置四套预设：

| LLM_PROVIDER | 默认接口地址 | 默认模型 | 密钥环境变量 |
|---|---|---|---|
| `deepseek` | `https://api.deepseek.com/v1` | `deepseek-chat` | `DEEPSEEK_API_KEY` |
| `dashscope`（通义千问） | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` | `DASHSCOPE_API_KEY` |
| `zhipu`（智谱 GLM） | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-flash` | `ZHIPU_API_KEY` |
| `openai` | `https://api.openai.com/v1` | `gpt-4o-mini` | `OPENAI_API_KEY` |

接公司内网网关或任意 OpenAI 兼容服务：

```bash
LLM_PROVIDER=custom
LLM_BASE_URL=http://your-gateway/v1
LLM_MODEL=your-model-name
LLM_API_KEY=xxx
```

配置优先级：**显式环境变量 > 供应商预设 > 代码兜底值**，所以也可以「用 deepseek 预设 + 只覆盖模型名」。

## 5. 测试

```bash
# 后端自测（默认强制 Mock，不访问外网，不需要密钥）
cd backend
python -m pytest -q
cd ..

# 接口冒烟（需先启动服务）；在仓库根目录执行
bash backend/scripts/smoke_test.sh
# 换端口：BASE_URL=http://127.0.0.1:9000 bash backend/scripts/smoke_test.sh
```

冒烟脚本覆盖四段：健康检查、流式问答、非流式问答、参数错误，输出可直接截图作为「后端接口测试结果」。

**接入团队验收套件**（成员六 `tests/`，67 条）：

```powershell
# 先启动后端（Mock 模式即可），再在套件仓库根目录：
$env:RAG_BASE_URL="http://127.0.0.1:8000"
python -m unittest discover -s tests -t . -v
```

> 说明：67 条里"问答质量/引用真实性/拒答"等用例依赖成员四检索与成员五 Agent，后端契约层通过后，这部分要等集成阶段才会全绿；契约层（事件/错误码/`/health`/流式）必须全绿。

## 6. 目录结构

```text
RAG_project/
├── agent/                    # 成员五：Agent 编排
├── retrieval/                # 成员四：检索
├── tools/                    # 成员三：Function Calling
├── frontend/                 # 成员一：Vue 3 前端
└── backend/                  # 成员二：后端服务（本目录）
    ├── .env.example          # 环境变量模板
    ├── requirements.txt      # 后端运行依赖
    ├── app/
    │   ├── config.py         # 配置解析 + 启动自检（唯一读环境变量的地方）
    │   ├── providers.py      # 供应商预设表（纯数据）
    │   ├── schemas.py        # 所有数据模型（唯一契约：ChatRequest/CitationRef/QaEvent）
    │   ├── sse.py            # SSE 编码 + 心跳 + 跨包解析
    │   ├── errors.py         # 错误码（v1.1 契约表）+ 统一异常处理 + fatal
    │   ├── llm.py            # 模型调用（真实 / Mock 分流）
    │   ├── mock_llm.py       # 同协议模拟流（示例引用）
    │   ├── agent_bridge.py   # 成员五 Agent 的挂载点（run_qa）
    │   ├── main.py           # HTTP 层：路由 / SSE / 心跳 / 断连感知 / /health
    │   └── kb/               # 【v2】知识库入库（成员二）
    │       ├── config.py     # KB_* 配置
    │       ├── safety.py     # 文件名清洗 / 路径穿越防护 / 大小与类型校验
    │       ├── parser.py     # md / txt / docx / pdf → 纯文本
    │       ├── chunker.py    # 可配置切块 + 行号 + 稳定 chunk_id
    │       ├── embedding.py  # OpenAI 兼容 /embeddings + 离线 hash 兜底
    │       ├── vectorstore.py# Chroma 写入 / 删除
    │       ├── store.py      # manifest.json（原子写）+ 上传文件
    │       ├── pipeline.py   # 编排与状态机
    │       └── router.py     # HTTP 接口
    ├── docs/
    │   ├── handover.md       # 【对接开发文档】前端 / Function Calling / Agent 按此开工
    │   └── api.md            # 接口字段字典（事件、引用、错误码、读流代码）
    ├── scripts/
    │   ├── smoke_test.sh     # 冒烟脚本
    │   └── ingest_kb.py      # 【v2】批量导入知识库目录
    └── tests/                # pytest 用例（含 test_kb_ingest.py）
```

**给别人看哪一份？**

- 前端、Agent 要开工 → 发 [`docs/handover.md`](docs/handover.md)（作业单：要做什么、必须遵守什么、什么时候联调）
- 要查字段、事件、错误码细节 → 发 [`docs/api.md`](docs/api.md)（字段字典）

## 7. 常见问题

**Q1：`pip install` 报 pydantic 版本冲突**
本项目要求 `pydantic>=2.5,<3.0`。先 `python -m pip install -U "pydantic>=2.5,<3.0"`，再装其余依赖。启动时若检测到 v1 会直接给出提示。

**Q2：前端收不到流式，最后一次性冒出全部内容**
99% 是代理或中间件缓冲。后端已设置 `X-Accel-Buffering: no`，若前面还有 Nginx，需在对应 location 加 `proxy_buffering off;`。本地直连不会有这个问题。

**Q3：前端用 `EventSource` 调不通**
`EventSource` 只支持 GET，无法发送 POST JSON。必须用 `fetch` + `response.body.getReader()` 手动读流（别忘了跳过 `: ping` 心跳注释帧），完整示例见 `docs/api.md`。

**Q4：端口被占用**
`--port 8001` 启动即可；用 `python -m backend.app.main` 方式启动时会读 `.env` 的 `APP_PORT`。

**Q5：改了 `.env` 不生效**
`.env` 只在进程启动时读取，需重启服务；`get_settings()` 带缓存，测试里可用 `get_settings.cache_clear()` 重置。`.env` 优先读 `backend/.env`，其次仓库根目录 `.env`。

**Q6：`ModuleNotFoundError: No module named 'app'`**
说明既不在 `backend/` 目录、也没用包路径启动。两种正确方式：仓库根目录 `python -m uvicorn backend.app.main:app`；或 `cd backend` 后 `python -m uvicorn app.main:app`。

**Q7：前端解析到一半卡住/报错**
多半是心跳注释帧没跳过：以 `:` 开头的行直接忽略（不是 `event:` 也不是 `data:`）。

**Q8：引用卡片是空的**
确认后端发了 `citation` 事件（参考 `docs/api.md` §2.2）；Mock 模式会发 2 条示例引用，真实模式要等 Agent/检索接入。

## 8. 职责边界

本模块**只负责** HTTP 层、SSE 传输（含心跳）、模型调用封装与异常处理。

**不负责**：检索算法与文档切分（成员四）、Function Calling 的 Schema 定义与参数解析（成员三）、Agent 多轮编排与工具次数限制（成员五）、前端页面（成员一）。

`app/llm.py` 只做 `tools` 参数的原样透传，不做任何工具语义处理；`app/agent_bridge.py` 的 `run_qa` 是成员五唯一的接入点。
