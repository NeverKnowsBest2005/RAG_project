# RAG 项目第二阶段前端交付说明

> 成员一 · 前端与交互  
> 文档对应《RAG 项目第二阶段六人分工与实施计划》v2.0-plan，第 4.1 节。  
> 当前为本地联调交付版本；最终构建及团队集成结果以实际运行记录为准。

## 1. 项目简介

本前端基于 Vue 3、Vite、JavaScript / TypeScript，提供企业知识库问答、知识库文档管理、会话管理、引用查看及用户偏好管理等交互功能。通过 HTTP REST API 和 SSE 与团队 FastAPI 后端通信。

第二阶段在保留第一阶段流式聊天、引用来源、错误提示与重试能力的基础上，将原有主要模拟数据和模拟请求替换为真实后端接口。聊天、知识库、记忆与偏好视图通过应用内部状态切换，不依赖 Vue Router。

当前测试使用本地 FastAPI 服务（端口 8000），此前联调环境为 Mock 模式、契约版本 1.1。前端已针对第二阶段计划中的扩展字段及事件进行适配，不代表最终 v2 契约或整个 RAG 业务闭环已经验收。

## 2. 启动与构建

### 2.1 前置条件

- 已安装 Node.js、npm，使用项目现有依赖版本。
- 团队后端可运行，并已安装其所需 Python 依赖。
- 示例使用 Windows PowerShell；路径根据实际仓库位置调整。

### 2.2 启动后端

在团队仓库的 `backend` 目录执行（依赖及配置以团队后端文档为准）：

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

验证 `http://127.0.0.1:8000/health` 返回正常状态。若后端使用其他端口，同步调整前端配置。

联调时曾遇到 Agent 导入 `openai` Python SDK 失败。若再次出现 `ModuleNotFoundError: No module named 'openai'`，请在启动后端的同一 Python 环境中按团队依赖要求补装 SDK。这不等于必须配置 OpenAI 模型密钥。

### 2.3 配置前端

在前端项目根目录设置 `.env` 或 `.env.local`：

```dotenv
VITE_API_BASE=http://127.0.0.1:8000
VITE_KB_API_BASE=http://127.0.0.1:8000
VITE_USER_ID=u_demo
```

| 配置 | 用途 |
| --- | --- |
| `VITE_API_BASE` | 聊天、会话、用户偏好等接口基础地址 |
| `VITE_KB_API_BASE` | 文档和任务相关接口基础地址 |
| `VITE_USER_ID` | 演示用户 ID，默认 `u_demo` |

本期演示身份通过 `X-User-Id` 传递，聊天请求还携带 `user_id` 和选中的 `session_id`。这不是生产鉴权或安全隔离机制。Vite 环境变量会进入客户端构建产物，不应存放模型 API Key 等秘密。

修改环境变量后重启开发服务；生产构建需要重新执行 build。

### 2.4 安装依赖并运行

在 `RAG_frontend` 或合入后团队 `frontend` 根目录运行：

```powershell
npm.cmd install
npm.cmd run dev
```

打开终端提示的前端地址（本地联调为 `http://localhost:5173`）。后端 CORS 应允许实际前端来源，包括协议、主机和端口。

### 2.5 构建

```powershell
npm.cmd run build
```

Vite 将构建产物输出至 `dist/`。若使用 npm 的 preview 命令，需先确认项目脚本及后端 CORS 配置允许对应端口。

## 3. 主要代码结构

以下为主要文件的职责说明，非完整仓库清单。

| 文件 | 职责 |
| --- | --- |
| `src/App.vue` | 应用视图、会话状态、统一聊天回调、引用抽屉控制 |
| `src/views/KnowledgeBaseView.vue` | 文档列表、查询条件、分页、操作请求、列表轮询 |
| `src/components/DocumentUpload.vue` | 文件选择/拖拽、格式与大小校验、XHR 上传进度、上传重试和去重提示 |
| `src/components/DocumentTable.vue` | 文档状态、进度、错误信息、删除确认、重建索引与重试入口 |
| `src/components/SessionSidebar.vue` | 会话列表及新建、重命名、切换、删除交互 |
| `src/components/MessageList.vue` | 消息列表及组件事件传递 |
| `src/components/MessageBubble.vue` | Markdown 消息、加载/错误/工具/记忆提示、正文引用点击 |
| `src/components/InputArea.vue` | 提问输入与发送交互 |
| `src/components/SourcePanel.vue` | 引用编号和来源标题列表 |
| `src/components/CitationDrawer.vue` | 引用片段、真实原文请求、文本高亮及 PDF 文件链接 |
| `src/components/MemoryPanel.vue` | 手动偏好管理、自动推断开关、记忆状态展示 |
| `src/api/client.ts` | 基础地址、统一 REST 请求、用户身份、错误处理 |
| `src/api/services.ts` | 文档、任务、会话、偏好和系统业务接口封装 |
| `src/api/protocol.ts` | SSE 事件类型、解析、流式聊天及扩展事件回调 |

当前采用 `services.ts` 集中封装业务 REST 接口，未按计划书建议拆成多个 API 文件；聊天视图也集中在 `App.vue`，未额外拆出 `ChatView.vue`。这是保持现有结构、减少联调改动的实现选择。

## 4. 任务书对照及验收状态

| 任务 | 已完成或已接入的内容 | 尚待验证或接入 |
| --- | --- | --- |
| M1-01 应用壳 | 默认聊天、知识库及记忆偏好视图切换 | 最终回归 |
| M1-02 上传 | 选择/拖拽、PDF/DOCX/MD/TXT/HTML 格式前置校验、20MB 前置限制、XHR 上传进度、去重提示、错误重试、真实状态查询 | 五种格式全部入库、完整处理阶段及处理失败详情待联合验收 |
| M1-03 文档表 | 真实列表、状态/进度、搜索、状态筛选、后端分页、删除确认、删除及重建请求接入 | ready/failed 文档上的重建及重试按钮端到端验收；处理异常状态覆盖 |
| M1-04 多会话 | 会话 CRUD、历史查询接口、真实 session_id、恢复上次选中会话、后端消息回放 | 跨浏览器/跨设备同步待验证 |
| M1-05 引用 | 引用名称与真实片段、正文编号及来源标题点击、抽屉、原文接口适配、PDF 页码链接 | 有效 doc_id 下的真实原文高亮、PDF 跳页及已删除原文场景待验证 |
| M1-06 记忆 | 手动偏好增删改查、刷新恢复、自动推断开关（`/api/users/{id}/memory-settings`）、记忆来源标识、隐私说明、memory 事件提示 | 长会话压缩摘要的 UI 展示仍以事件字段为准，需继续观察 |
| M1-07 协议 | REST 封装、SSE 类型及回调扩展、加载/错误/重试交互、构建及手测 | 最新源码最终类型检查、非致命事件真实联调、最终 v2 契约复核 |

工单协作：前端预留 `ticket_create`、`ticket_query` 工具调用和结果状态提示；独立工单编号及业务状态卡片需要最终工具事件字段，不生成模拟工单。

## 5. 主要接口

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/health` | 后端健康检查 |
| POST | `/api/chat` | SSE 问答 |
| POST | `/api/documents` | multipart 上传，`file` 为文件字段，`kb_id` 为可选查询参数 |
| GET | `/api/documents` | 文档列表，支持 `q/status/limit/offset` 等查询参数 |
| GET | `/api/documents/{doc_id}` | 文档详情 |
| DELETE | `/api/documents/{doc_id}` | 文档删除 |
| POST | `/api/documents/{doc_id}/reindex` | 创建重建索引任务 |
| GET | `/api/jobs/{job_id}` | 独立任务状态查询 |
| GET | `/api/documents/{doc_id}/content` | 原文上下文，文本引用使用 `around_line` |
| GET | `/api/documents/{doc_id}/file` | 原始文件，PDF 链接可带 `#page=N` |
| GET / POST | `/api/sessions` | 会话列表、新建 |
| PATCH / DELETE | `/api/sessions/{session_id}` | 重命名、删除 |
| GET | `/api/sessions/{session_id}/messages` | 会话历史 |
| GET | `/api/users/{user_id}/preferences` | 偏好列表 |
| PUT / DELETE | `/api/users/{user_id}/preferences/{key}` | 保存、删除偏好 |

上传接口以 `202` 表示新任务创建，当前联调版本用 `200` 返回重复文件的已有记录。前端不将文件接收成功或传输 100% 等同于文档入库完成。

知识库列表当前通过约 5 秒一次的列表刷新获取任务摘要，页面卸载后停止轮询；独立任务查询方法保留。实际进度以服务器返回为准。

SSE 适配 `start`、`memory`、`token`、`tool_call`、`tool_result`、`citation`、`error`、`done` 等事件。记忆和工具状态独立于回答正文；非致命警告继续接收流，致命错误提供重试入口。Markdown 渲染保留 DOMPurify 安全过滤。

用户偏好支持 `answer_style`、`format`、`language`、`detail_level`、`department`。当前仅保留最后选中的会话 ID 于 localStorage，不将聊天内容或偏好伪装成本地持久化数据。

## 6. 手动验收步骤

以下结果来自本地联调过程中的实际反馈，并非全组自动化测试报告。最终交付前应在最新代码上再执行一次。

| 场景 | 操作 | 当前结果 |
| --- | --- | --- |
| 文档上传 | 选择或拖拽测试文件，检查上传提示与下方列表 | 已通过 |
| 去重 | 再次上传相同内容，检查提示及总数 | 已通过 |
| 文档查询 | 搜索名称、切换状态筛选、调整分页 | 已通过 |
| 状态刷新 | 检查列表请求与后端状态一致 | 已通过；文本入库可到 ready |
| 删除 | 删除个人测试文档并刷新，确认不再出现 | 已通过 |
| 重建索引 | 调用 reindex，检查 202 和任务记录 | 后端 API 已通过；前端按钮完整联调待验 |
| 会话 CRUD | 新建、重命名、删除会话并刷新列表 | 已通过 |
| 会话恢复 | 选择非首个会话后刷新，检查选中会话 | 第三轮前端适配完成，据反馈主要操作正常 |
| 聊天 | 提问，查看加载、流式回复和引用 | 已通过（本地联调） |
| 错误与重试 | 关闭后端后提问，恢复后端后重试 | 已通过 |
| 引用 | 点击正文有效编号或来源标题，打开抽屉查看片段 | 第三轮交互已完成，据反馈主要操作正常 |
| 历史消息 | 正常问答后查询同 session_id 的 messages 接口，再切换/刷新 | 未通过，返回空历史；不缓存聊天内容 |
| 手动偏好 | 添加 `answer_style`，编辑，刷新，删除 | 已通过 |
| 最终构建 | 运行 `npm.cmd run build`，检查控制台 | 之前构建成功；最终版本需再次执行 |

补充联合验收：上传 PDF 并进入 ready 后检索和跳页；带有效 doc_id 的文本原文高亮；后台处理失败与重试；多轮历史隔离；偏好设置/删除影响下一轮回答；真实 memory 和非致命错误事件；真实工单调用。

## 7. 已知限制与团队协作

| 限制 | 已观察到的事实 / 前端处理 | 需协作方向 |
| --- | --- | --- |
| 入库流程 | 上传后任务队列推进到 ready；模板/扫描件仍可能因解析器或 OCR 失败 | 成员四补 OCR、模板解析 |
| 历史消息 | 后端已返回消息与 refs；跨设备同步尚未验证 | 成员二、五做多端联调 |
| 原文定位 | v1 Agent 的 citation 仍可能缺 doc_id；v2 引用字段已支持 | 成员五完成 v2 Agent 的 `/api/chat` 灰度切换 |
| PDF 精确定位 | 已提供文件地址和页码链接；需真实 PDF 与浏览器验证 | 成员二、四提供样例文件 |
| 自动偏好推断与压缩 | 后端已接开关、推断、压缩；前端展示来源和 memory 事件 | 观察长会话压缩质量，必要时接 LLM 摘要 |
| 工单 | 工具名称及调用状态适配；无真实工单卡片数据 | 成员三、五确认事件中的 ticket_id/status 等字段 |
| 契约版本 | 此前健康检查为 1.1，前端已适配计划中的 v2 扩展 | 成员六统筹最终契约及 E2E 验收 |

PowerShell 联调时曾出现中文响应乱码，可能与请求或响应编码有关；浏览器手动偏好及中文会话交互已报告可用，但编码仍应在团队集成时复核。

## 8. 交付与集成注意事项

- 本地前端独立开发，未直接修改或合并团队后端代码；由组长统一集成。
- 保留项目现有依赖清单和锁文件、前端源码、环境变量示例及本文档。
- 不提交 `node_modules/`、本地秘密配置、临时测试文档或运行日志。`dist/` 是否提交遵循组长要求。
- 团队的 fake server 和测试脚本用于协议回归，不应因前端已接入真实后端而删除。
- 本文不将“接口已接入”“Mock 模式可运行”视作完整业务 E2E 已通过。待后端相关能力就绪后，可继续用现有界面进行联合验收。
