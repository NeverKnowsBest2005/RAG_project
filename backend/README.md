# RAG 问答后端服务（成员二：后端 API 与 LLM 接入）· v3.0

FastAPI 服务，对外提供：

- `POST /api/chat` —— JSON 入参，支持 **SSE 流式**（正式）与 **一次性 JSON**（`stream:false`，调试用）；
- `GET /health` —— 健康检查（v2 起含 database / vector_store / mcp / documents 子状态）；
- **v2 平台层** —— `/api/documents`、`/api/jobs`、`/api/sessions`、`/api/users/{user_id}/preferences`、`/api/users/{user_id}/memory-settings`，见下文第 0 节。

对内提供统一的模型调用能力（`app/llm.py`），供 Agent 与 Function Calling 模块复用。

**核心特性**：没有配置大模型密钥也能直接启动，接口协议与真实模式完全一致（自动走 Mock），因此前端可以立刻联调，不必等密钥到位。

> 问答契约版本：**v3.0**（最低客户端 2.1；v2.0 字段只增不改）。全组契约以 [`../RAG项目第三阶段（实验四）五人分工与实施计划(2).md`](../RAG项目第三阶段（实验四）五人分工与实施计划(2).md) §7 为准，v2 字段字典见 [`../docs/接口规范-v2.md`](../docs/接口规范-v2.md)，本仓库联调说明见 [`docs/api.md`](docs/api.md) / [`docs/handover.md`](docs/handover.md)。

---

## v3.0 增量（第三阶段，成员二）

- **认证**：`POST /api/auth/login` → `POST /api/auth/login/totp` 两步登录（LDAP + TOTP），JWT Bearer；`/api/auth/me`、`/logout`、密码修改、TOTP 绑定/激活。
- **数据层**：`DB_BACKEND=sqlite|mysql` 可切换；文档带 `department`，按角色/部门可见性过滤（跨部门读写按 404 处理）。
- **对象存储**：`STORAGE_BACKEND=local|s3`，上传/读取/删除经存储抽象层；存量 `data/uploads` 可用 `scripts/migrate_uploads_to_s3.py` 迁入 MinIO。
- **健康检查**：`/health.contract_version="3.0"`、`min_client_version="2.1"`，追加 `auth`（`mode/ldap/locked_users`）与字符串 `retrieval`；依赖故障只降级 `status`，HTTP 仍 200。
- **容器与部署**：`deploy/backend.Dockerfile`（多阶段、uid 10001、HEALTHCHECK）、`deploy/env/backend.env.example`、`deploy/run-backend.ps1`（从环境文件读取配置）、MySQL/LDAP 初始化脚本、`scripts/verify_member2.py`。
- **数据初始化**：`deploy/mysql/init/01_schema.sql` 由 `app/db_mysql.py` 的 `_SCHEMA_STATEMENTS` 生成，`02_seed.sql` 为 LDAP 用户缓存行，`deploy/ldap/seed.ldif` 为目录种子。

**过渡期策略（计划 §7.1）**：

- 默认 `AUTH_MODE=off`：保持 v2.0 行为，不校验 Bearer，`X-User-Id` 可用（缺省 `demo-user`）；`/api/auth/login` 走虚拟管理员模拟登录，TOTP 绑定接口返回 400。
- `AUTH_MODE=ldap`：除 `/health`、`/api/auth/login`、`/api/auth/login/totp` 外全部接口必须 Bearer；启动时强制校验 `JWT_SECRET`（缺失或不足 32 字节拒绝启动）及 `LDAP_URL/LDAP_BASE_DN`。
- 启动日志会打印生效的数据/存储/认证模式（不含密钥明文），并在 `off` 模式给出明确提示。

---

## 0. 第二版新增：平台层

在原有问答链路之外，新增文档上传与管理、入库任务记录、会话、偏好四组能力。解析、分块、向量化由其他模块负责，本节不涉及。

### 0.1 代码位置

| 路径 | 作用 |
|---|---|
| `app/db.py` | SQLite `data/app.db`：建表与文档/版本/任务/会话/消息/偏好读写 |
| `app/routers/documents.py` | 上传、列表、详情、删除、重建、内容、原文件 |
| `app/routers/jobs.py` | 入库任务查询 |
| `app/routers/sessions.py` | 会话与消息 |
| `app/routers/preferences.py` | 用户偏好 |
| `app/config.py` | 新增 `UploadSettings`（数据目录、上传上限、后缀白名单） |
| `app/main.py` | 挂 4 个路由、启动建表、`/health` 子状态 |
| `tests/v2/test_api_documents.py` | 10 条路由测试 |

### 0.2 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/documents` | 上传，202；同 `kb_id` 内容重复返回 200 |
| GET | `/api/documents` | 列表：`kb_id / status / q / limit / offset` |
| GET | `/api/documents/{doc_id}` | 详情 + 最新任务 |
| DELETE | `/api/documents/{doc_id}` | 软删 + 删原文，202 |
| POST | `/api/documents/{doc_id}/reindex` | 重置状态并新建任务，202 |
| GET | `/api/documents/{doc_id}/content` | 按 `around_line` 返回上下文（前后 8 行，上限 200 行） |
| GET | `/api/documents/{doc_id}/file` | 仅 ready PDF 内联预览 |
| GET | `/api/jobs/{job_id}` | 任务阶段、进度、重试次数、错误 |
| GET / POST | `/api/sessions` | 会话列表 / 新建 |
| PATCH / DELETE | `/api/sessions/{session_id}` | 重命名 / 软删 |
| GET | `/api/sessions/{session_id}/messages` | 消息分页 |
| GET | `/api/users/{user_id}/preferences` | 偏好列表（含 source/confidence） |
| PUT / DELETE | `/api/users/{user_id}/preferences/{key}` | 写入 / 删除 |
| GET / PUT | `/api/users/{user_id}/memory-settings` | 自动推断开关 |

身份用请求头 `X-User-Id`，缺省 `demo-user`（非鉴权边界）。错误体统一 `{"error": {"code", "message"}}`；偏好 key 白名单：`answer_style`、`format`、`language`、`detail_level`、`department`，值长度 ≤ 200。

### 0.3 数据表与文件

`data/app.db`（SQLite，WAL）：`documents`、`document_versions`、`ingest_jobs`、`sessions`、`messages`、`preferences`、`session_memories`、`memory_settings`、`schema_meta`。

上传流程：写 `data/uploads/.tmp/*.part` → 校验类型/大小 → 移到 `data/uploads/{doc_id}/original.{ext}` → 同一事务写入文档、版本、任务三行。

### 0.4 配置

```ini
APP_DATA_DIR=data
UPLOAD_MAX_MB=50
# UPLOAD_ALLOWED_EXT=.md,.txt,.pdf,.docx,.html
```

### 0.5 当前能力与剩余依赖

已实现：

- 单进程 `ThreadPoolExecutor` 任务队列：`queued → parsing → chunking → embedding → indexing → ready | failed`，`deleting` 任务异步清理文件/chunk；不可重试错误直接失败，可重试错误最多 2 次，启动时把 `processing` 任务重新入队。
- 入库已接成员四 `ingestion.pipeline.ingest_document`：PDF/DOCX/MD/TXT/HTML 解析 → 480 字分块 → hash/BGE/OpenAI embedding → Chroma 或 JSON 向量；chunk 写 `data/chunks/{doc_id}.json`，向量写 `data/chroma`（Chroma 可用时）或 `data/vectors/`。默认 `hash-256`；Chroma 客户端每次入库/检索后显式 `close()`，避免 Windows 临时目录锁。
- `/content` 仅服务 `ready` 文档；PDF 指定页需要可选的 `pypdf`，DOCX 文本需要可选的 `python-docx`，缺失时返回 409 `CONTENT_UNAVAILABLE`，不会伪装成功。
- `/file` 仅服务 `ready` 的 PDF，返回 `inline` + `X-Content-Type-Options: nosniff`。
- SSE v2：`start(user_id, contract_version=2.0) → memory? → tool_call/tool_result* → citation → token* → done`；用户/助手消息落 `messages` 表，`citation` 的 ref 支持 `doc_id/end_line/page_no/locator`。
- 记忆链路已接成员五 `MemoryService`：请求前读 `session_memories` 摘要、最近消息和偏好；回合结束后按开关自动推断偏好，并按 token 预算压缩、把摘要写回 SQLite。偏好 GET 会返回 `source=explicit|inferred` 和 `confidence`。
- `/health` 增加 `min_client_version`，并持续返回 `database/vector_store/mcp/documents` 子状态；`vector_store` 现在报告 `chroma` / `json` / `unavailable`。

仍依赖其他成员：

| 项 | 依赖 |
|---|---|
| 真实语义向量 | 成员四的 BGE/OpenAI provider；当前默认 hash-256，Chroma 持久化已用 287 chunks 重开验证 |
| PDF/DOCX 解析质量、页码定位 | 成员四 `ingestion/parsers/`；装 `pypdf` / `python-docx` 可启用；扫描件仍需 OCR |
| 摘要质量 | 默认规则压缩器；可替换为成员五的 LLM 摘要器，接口已预留 |
| `mcp` 健康子状态 | 成员三 MCP 已交付；未配置 MCP backend 时仍报 `disabled` |

> `backend/app/ingest.py` 只是对成员四 pipeline 的适配层；解析/分块/向量实现不在 backend 内。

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
 RAG Chat API v0.2.0 启动自检（契约 v2.0）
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
POST http://localhost:8000/api/chat       问答（SSE 流式）
GET  http://localhost:8000/health         健康检查
POST http://localhost:8000/api/documents  上传文档（v2）
```
其余 v2 接口（文档管理、任务、会话、偏好）见第 0 节。

`/docs`、`/redoc`、`/openapi.json` 已关闭（访问返回 404）。v1 字段字典见 [`docs/api.md`](docs/api.md)，v2 平台接口/SSE 见 [`../docs/接口规范-v2.md`](../docs/接口规范-v2.md)。调试用 `curl` 或 `scripts/smoke_test.sh`。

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

后端当前共 **47 条 pytest**（其中 v2 路由/SSE 14 条）。团队验收套件（成员六 `tests/`）单独运行：

```powershell
# 先启动后端（Mock 模式即可），再在套件仓库根目录：
$env:RAG_BASE_URL="http://127.0.0.1:8000"
python -m unittest discover -s tests -t . -v
```

> 说明：团队套件里"问答质量/引用真实性/拒答"等用例依赖成员四检索与成员五 Agent；契约层（事件/错误码/`/health`/流式）必须全绿。后端 v2 自测已全绿，团队套件在假后端模式下为 92 条通过（1 条跳过）。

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
    │   ├── main.py           # HTTP 层：路由 / SSE v2 / 心跳 / 断连感知 / /health
    │   ├── db.py             # 【v2】SQLite：七张表、迁移、消息/任务仓储
    │   ├── filetypes.py      # 【v2】MIME/magic 校验与文本提取
    │   ├── ingest.py         # 【v2】成员四 ingestion.pipeline 适配层
    │   ├── jobs.py           # 【v2】单进程任务队列、重试、恢复、删除清理
    │   └── routers/          # 【v2】documents / jobs / sessions / preferences
    ├── docs/
    │   ├── handover.md       # 【对接开发文档】前端 / Function Calling / Agent 按此开工
    │   └── api.md            # v1.1 字段字典（事件、引用、错误码、读流代码）
    ├── scripts/smoke_test.sh # 冒烟脚本
    └── tests/                # pytest 用例
```

**给别人看哪一份？**

- 前端、Agent 要开工 → 发 [`docs/handover.md`](docs/handover.md)（作业单：要做什么、必须遵守什么、什么时候联调）
- 要查 v1 字段、事件、错误码细节 → 发 [`docs/api.md`](docs/api.md)（字段字典）
- 要对接 v2 平台接口/SSE → 发 [`../docs/接口规范-v2.md`](../docs/接口规范-v2.md)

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
确认后端发了 `citation` 事件（v2 契约见 `../docs/接口规范-v2.md`）；Mock 模式会发 2 条示例引用，真实模式要等 Agent/检索接入。v2 的 `citation` 保证在第一个 `token` 之前到达，`done` 仍是最后一帧。

## 8. 职责边界

本模块负责 HTTP 层、SSE 传输（含心跳）、模型调用封装与异常处理，以及 v2 平台层（文档/任务/会话/偏好/SQLite）。`app/ingest.py` 只做成员四 pipeline 的适配，不实现解析、分块或向量算法。

**不负责**：向量化/Chroma 与解析质量（成员四）、Function Calling/MCP/工单（成员三）、偏好推断/压缩算法本身（成员五）、前端页面（成员一）。

`app/llm.py` 只做 `tools` 参数的原样透传，不做任何工具语义处理；`app/agent_bridge.py` 的 `run_qa_v2` 是成员五 Agent v2 的接入点（旧 `run_qa` 仅作回退兼容）。
