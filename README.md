# RAG 企业知识库问答系统

上传企业文档后，用户可以用自然语言提问，查看流式回答，并通过引用回到原文。系统使用 Vue 3 和 FastAPI，支持多轮会话、用户偏好、Agent 工具调用和 NPC 角色问答。

首次体验可用 **本地模拟模式**，无需模型密钥。要验证文档检索和引用，请继续完成[真实知识库问答](#真实知识库问答)。要一起运行数据库、对象存储和登录服务，可使用 [Docker 部署](#docker-部署)。

## 本地快速启动

准备 Python 3.10 或更高版本、Node.js 和 npm。以下命令使用 Windows PowerShell，两个终端都从仓库根目录开始。

### 1. 启动后端

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt -r backend/requirements-platform.txt -r requirements-test.txt
$env:FORCE_MOCK = "true"
$env:AUTH_MODE = "off"
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

打开 [健康检查](http://127.0.0.1:8000/health) 查看服务状态。此模式关闭身份验证，仅用于本机开发。模拟回答可用于检查页面和接口，无法证明知识库检索命中。

### 2. 启动前端

在第二个终端执行以下命令。

```powershell
Set-Location frontend
npm ci
npm run dev -- --host 127.0.0.1
```

打开 [问答页面](http://127.0.0.1:5173)，输入问题并观察回答是否逐步显示。如果 Vite 提示端口已占用，以终端打印的地址为准，并检查后端的 `CORS_ALLOW_ORIGINS` 是否允许该地址。

### 3. 单独验证问答接口

也可以在另一个 PowerShell 窗口直接请求后端。默认响应为 SSE 事件流，设置 `stream=false` 可一次性查看 JSON。

```powershell
$body = @{ question = "如何申请年假？"; user_id = "u_demo"; stream = $false } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/chat" -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

返回值中的 `answer` 是回答，`refs` 是引用列表。继续追问时，在请求体中传回上一次的 `session_id`。

## 真实知识库问答

1. 在后端终端按 Ctrl+C 停止服务，安装本地文档解析、ChromaDB 和向量模型依赖，取消强制模拟。

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r requirements-rag.txt
   Remove-Item Env:FORCE_MOCK -ErrorAction SilentlyContinue
   if (!(Test-Path backend/.env)) { Copy-Item backend/.env.example backend/.env }
   ```

2. 编辑 `backend/.env`，设置 `FORCE_MOCK=false`、`RETRIEVAL_BACKEND=local`，按模型服务商填写 `LLM_PROVIDER`、`LLM_API_KEY` 和 `LLM_MODEL`。默认服务商为 DeepSeek。请勿提交真实密钥。
3. 重新执行上面的 Uvicorn 启动命令。检查启动日志中的模型模式。首次使用本地向量模型可能需要联网下载权重。
4. 在知识库页面上传一份测试文档，例如写有“年假申请需提前 3 个工作日提交”的 TXT 文件。等待入库任务完成后，提问“年假申请要提前多久提交？”。核对回答中的天数，并打开引用确认来源是刚上传的文件。

默认允许上传 Markdown、TXT、PDF、DOCX、HTML 和 HTM，单文件上限为 50 MB。若没有引用，先检查入库任务是否成功、文件能否提取出文本，再检查检索服务和模型配置。

## 配置与存储

后端依次查找 `backend/.env`、根目录 `.env` 和当前工作目录的 `.env`，只加载首个找到的文件。进程环境变量优先。前端开发配置见 [frontend/.env.example](frontend/.env.example)。

| 配置项 | 默认值 | 用途 |
| --- | --- | --- |
| `APP_DATA_DIR` | `data` | 本地数据目录，相对路径从仓库根目录解析 |
| `DB_BACKEND` | `sqlite` | 切换到 `mysql` 时需配置数据库连接 |
| `STORAGE_BACKEND` | `local` | 选择 `s3` 可接入 MinIO 等兼容存储 |
| `RETRIEVAL_BACKEND` | `local` | 选择 `http` 时设置 `RETRIEVAL_SERVICE_URL` 和对应的服务令牌 |
| `AUTH_MODE` | `off` | 选择 `ldap` 可启用目录登录、TOTP 和 JWT 鉴权 |
| `UPLOAD_MAX_MB` | `50` | 单个上传文件的大小限制 |

## Docker 部署

**第四阶段推荐使用 [Compose 部署与验收指南](docs/phase4.md)**，包含本地模型、Portainer、MCP 工单机器人和[逐题实测结果](docs/phase4-results.json)。当前机器可运行 `powershell -File deploy/phase4/start.ps1`。

### 第三阶段独立容器脚本

下方脚本与 Compose 共用前端端口 8080，请勿同时运行。

准备 Docker 和 PowerShell 7。先检查 [部署配置模板](deploy/env/) 和 [启动脚本](deploy/run/start.ps1)。脚本会为缺失的配置生成演示文件，并删除重建同名容器，保留数据卷。已有同名容器时请先确认数据已持久化。演示凭据仅适合隔离的开发环境。

```powershell
pwsh -File deploy/run/start.ps1
pwsh -File deploy/run/status.ps1
```

启动后访问 [前端](http://localhost:8080)、[后端健康检查](http://localhost:8002/health) 和 [检索服务健康检查](http://localhost:8100/health)。演示账号见启动脚本输出，首次登录需绑定 TOTP。停止服务可运行 `pwsh -File deploy/run/stop.ps1`。

## 代码导航

| 目录 | 主要职责 |
| --- | --- |
| [frontend](frontend/) | Vue 3 问答界面、文档管理、登录和引用展示 |
| [backend/app](backend/app/) | FastAPI 路由、流式响应、入库任务、权限和存储 |
| [ingestion](ingestion/) · [retrieval](retrieval/) | 文档解析、分块、建索引和混合检索 |
| [retrieval_service](retrieval_service/) | 独立的 HTTP 检索服务 |
| [agent](agent/) · [tools](tools/) · [skills](docs/skills/) | 问答流程、工具路由和技能定义 |
| [memory](memory/) · [npc](npc/) | 对话记忆和角色配置 |
| [mcp_server](mcp_server/) | MCP 工具服务 |
| [scripts](scripts/) · [tests](tests/) · [backend/tests](backend/tests/) | 评测、迁移、集成验证和自动化测试 |

## 测试与构建

在根目录执行以下命令。涉及外部服务的测试需准备相应环境。

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests tests -q
npm --prefix frontend run build
```

更多实现细节见 [Agent 说明](docs/agent/README-v3.md)、[检索模块说明](docs/retrieval/README.md) 和 [各阶段开发计划](docs/各阶段开发.md)。
