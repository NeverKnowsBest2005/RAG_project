# 企业知识库智能问答系统 — 前端模块

> 实验四：基础容器化与 Agent 扩展
> 负责模块：成员一 · 前端开发

## 1. 项目简介

本模块基于原有企业知识库智能问答系统前端进行扩展，在保留知识库问答、文档管理、引用展示、历史会话及记忆偏好等功能的基础上，完成前端容器化部署、运行时动态配置、认证交互、角色权限控制以及 Agent 扩展组件开发。

采用前后端分离架构，通过 Nginx 反向代理实现同源 API 请求及 SSE 流式响应。

## 2. 技术栈

| 技术                      | 用途               |
| ----------------------- | ---------------- |
| Vue 3                   | 前端应用框架           |
| Vite 5                  | 开发与生产构建          |
| JavaScript / TypeScript | 业务逻辑与类型定义        |
| Lucide Vue Next         | 界面图标             |
| Fetch API / SSE         | HTTP 请求与流式通信     |
| Docker                  | 容器化部署            |
| Nginx                   | 静态资源托管与 API 反向代理 |
| JWT                     | 前端认证会话与请求鉴权机制    |
| RBAC                    | 前端角色权限控制         |

## 3. 实验四开发内容

### S1-01 前端 Docker 容器化

* 使用 Node.js 与 Nginx 实现 Docker 多阶段构建。
* 配置 API 反向代理及 SSE 流式响应支持。
* 支持 SPA 路由回退。
* 使用非 root 用户运行 Nginx。
* 优化镜像体积及容器资源占用。

### S1-02 运行时动态配置

* 通过容器环境变量动态生成 config.js。
* 支持 API 地址、应用名称、版本及部署环境配置。
* 支持 LDAP、TOTP、NPC、SKILL 功能开关。
* 实现同一镜像在不同环境下的差异化部署。
* 提供部署状态及后端健康检查展示。

### S1-03 LDAP 与 TOTP 认证交互

* 实现 LDAP 用户名及密码登录组件。
* 实现六位 TOTP 验证码输入组件。
* 支持自动聚焦、粘贴及键盘操作。
* 实现登录、二次认证、失败处理及退出登录状态机。
* 提供独立开发环境认证模拟页面。
* 预留真实后端认证接口适配层。

### S1-04 JWT 会话与 RBAC 权限控制

* 实现认证会话管理及有效期检查。
* 支持 Authorization Bearer Token 请求头。
* 支持 HTTP、SSE、文件上传及原文下载的认证处理。
* 实现 admin、kb_admin、editor、employee 角色的前端权限控制。
* 支持认证失效处理及退出登录数据清理。
* 防止旧会话异步响应污染新用户界面。
* 提供独立的权限及会话隔离测试。

当前角色权限矩阵与后端第三阶段 RBAC 对齐（admin、kb_admin、editor、employee）。

### S1-05 NPC、SKILL 与 Agent 扩展

* 实现 NPC 角色选择及角色信息展示组件。
* 实现 SKILL 技能状态徽标及执行过程组件。
* 接入后端 SSE 工具结果事件。
* 支持工具成功、失败、耗时及命中数量展示。
* 实现工具事件标准化及调用编号关联。
* 实现结构化工单结果适配及 NPC 回写展示组件。
* 支持 NPC 与 SKILL 独立功能开关。
* 开发模拟数据与正式生产构建隔离。

NPC 角色目录、真实 SKILL 执行事件及持久化回写仍需后端联调。

## 4. 目录结构

```text
RAG_project/
├── backend/
├── agent/
├── deploy/
│   ├── frontend.Dockerfile
│   └── frontend.Dockerfile.dockerignore
└── frontend/
    ├── dev/               # 独立开发预览与测试
    ├── docker/            # 容器运行时配置脚本
    ├── nginx/             # Nginx 配置及代理模板
    ├── public/
    │   └── config.js      # 默认运行时配置
    ├── src/
    │   ├── agent/         # Agent 类型及事件适配
    │   ├── api/           # HTTP 与 SSE 接口
    │   ├── auth/          # 认证、会话及权限控制
    │   ├── components/    # 前端业务组件
    │   ├── config/        # 运行时配置管理
    │   ├── views/         # 业务视图
    │   └── App.vue        # 应用入口及业务集成
    ├── package.json
    └── README.md
```

## 5. 本地开发

环境要求：

* Node.js 20（与容器构建环境一致）
* npm
* 可访问的后端服务
* Docker Desktop（容器部署时需要）

在项目根目录执行：

```powershell
cd frontend
npm ci
npm run dev
```

Windows PowerShell 环境下，如果 npm 脚本受到执行策略限制，可使用：

```powershell
npm.cmd ci
npm.cmd run dev
```

默认前端访问地址：

```text
http://localhost:5173
```

默认后端地址：

```text
http://127.0.0.1:8000
```

后端启动方式以团队后端模块说明为准。

健康检查：

```powershell
curl.exe http://127.0.0.1:8000/health
```

本地生产构建：

```powershell
npm.cmd run build
```

构建产物位于 frontend/dist。

## 6. Docker 部署

以下命令在项目根目录执行。

### 6.1 构建镜像

```powershell
docker build -f deploy/frontend.Dockerfile -t rag-frontend:1.4 .
```

### 6.2 普通业务模式

```powershell
docker run -d --name rag-final-off `
  -p 127.0.0.1:8088:80 `
  -e APP_VERSION=1.4.0 `
  -e DEPLOY_ENV=testing `
  -e ENABLE_LDAP=false `
  -e ENABLE_TOTP=false `
  -e ENABLE_NPC=false `
  -e ENABLE_SKILL=false `
  rag-frontend:1.4
```

访问：http://localhost:8088

### 6.3 Agent 扩展模式

```powershell
docker run -d --name rag-final-on `
  -p 127.0.0.1:8089:80 `
  -e APP_VERSION=1.4.0 `
  -e DEPLOY_ENV=testing `
  -e ENABLE_LDAP=false `
  -e ENABLE_TOTP=false `
  -e ENABLE_NPC=true `
  -e ENABLE_SKILL=true `
  rag-frontend:1.4
```

访问：http://localhost:8089

两个容器使用同一镜像，通过运行时环境变量控制功能差异，无须重新构建镜像。

默认通过 host.docker.internal:8000 访问宿主机后端服务。该地址适用于当前 Docker Desktop 开发环境，其他部署环境需根据实际网络配置调整。

## 7. 运行时环境变量

| 环境变量         | 默认值                  | 说明           |
| ------------ | -------------------- | ------------ |
| BACKEND_HOST | host.docker.internal | Nginx 后端代理地址 |
| BACKEND_PORT | 8000                 | 后端服务端口       |
| API_BASE     | /                    | 通用 API 基础地址  |
| KB_API_BASE  | /                    | 知识库 API 基础地址 |
| APP_NAME     | 企业知识库智能问答系统          | 应用名称         |
| APP_VERSION  | 1.0.0                | 镜像默认应用版本，可覆盖 |
| DEPLOY_ENV   | docker               | 部署环境         |
| ENABLE_LDAP  | false                | LDAP 认证开关    |
| ENABLE_TOTP  | false                | TOTP 认证开关    |
| ENABLE_NPC   | false                | NPC 功能开关     |
| ENABLE_SKILL | false                | SKILL 功能开关   |

当前交付测试通过环境变量将 APP_VERSION 设置为 1.4.0。

容器启动时生成：

```text
/tmp/runtime-config/config.js
```

浏览器通过 /config.js 获取运行时配置。

该文件采用 no-store、no-cache 等缓存控制策略。

功能开关只控制前端功能启用状态，不代表对应后端服务已经实现或通过权限认证。

## 8. 前后端接口对接

### 8.1 已有业务接口

| 接口                       | 方法         | 用途          |
| ------------------------ | ---------- | ----------- |
| /health                  | GET        | 后端健康检查      |
| /api/chat                | POST       | SSE 流式问答    |
| /api/sessions            | GET / POST | 会话查询与创建     |
| /api/sessions/*          | 按具体操作定义    | 会话及历史消息管理   |
| /api/documents           | GET        | 文档列表        |
| /api/documents/*         | 按具体操作定义    | 上传、详情、索引及删除 |
| /api/documents/{id}/file | GET        | PDF 原文获取    |
| /api/jobs/*              | 按具体操作定义    | 文档处理任务      |
| /api/preferences/*       | 按具体操作定义    | 用户记忆及偏好管理   |

接口详细参数及返回结构以团队后端协议和实际路由定义为准。

### 8.2 SSE 事件

前端支持以下事件类型：

| 事件          | 用途       |
| ----------- | -------- |
| start       | 问答开始     |
| memory      | 记忆及上下文信息 |
| tool_call   | 工具调用开始   |
| tool_result | 工具执行结果   |
| token       | 流式文本输出   |
| citation    | 知识库引用    |
| error       | 异常信息     |
| done        | 问答结束     |

Agent 工具结果适配器支持直接接收 tool_result 的情况，不强制要求此前已经收到 tool_call。

工具执行成功不等同于工单回写成功。缺少结构化工单数据时，前端显示结果未确认，而不生成虚假的工单编号或状态。

### 8.3 待联调接口

* LDAP 用户登录及认证结果。
* TOTP 二次认证挑战与验证码校验。
* JWT 签发、过期及服务端权限校验。
* NPC 角色目录及角色驱动问答协议。
* SKILL 技能目录、加载及执行事件。
* 工单结构化结果及 NPC 持久化回写。
* 真实 MCP 服务调用及完整工具事件生命周期。

前端已经实现相应组件或适配机制，但不将开发环境模拟结果视为真实后端联调结果。

## 9. 开发环境测试

项目提供独立的认证、会话、权限及 Agent 开发测试。

Agent 综合预览页面：

```text
http://localhost:5173/dev/agent.html
```

支持 NPC 角色切换、技能状态展示、工具执行模拟、工单结果展示及事件适配器测试。

Agent 事件适配器测试结果：24/24 通过。

开发模拟页面仅用于前端独立开发验证，不作为正式生产应用入口。

## 10. 容器验收

当前 rag-frontend:1.4 镜像验收结果：

| 验收项目         | 实际结果            |
| ------------ | --------------- |
| 最终镜像体积 | 31.32 MB（31316857 字节），满足小于 60 MB 的验收要求 |
| 双容器运行        | 通过              |
| 同一镜像动态配置     | 通过              |
| 非 root 运行    | uid=101(nginx)  |
| Nginx 配置检查   | 通过              |
| 后端健康检查       | status: ok      |
| 配置文件缓存控制     | 通过              |
| 开发目录隔离       | 通过              |
| 指定模拟数据关键词检查  | 无匹配             |
| 普通模式内存占用     | 7.438 MiB       |
| Agent 模式内存占用 | 6.258 MiB       |
| CPU 占用       | 两个容器采样时均为 0.00% |
| 容器进程数        | 各 3 个           |

内存及 CPU 数据为本次 docker stats 单次采样结果，不代表高并发负载下的性能。

验收命令：

```powershell
docker ps
docker exec rag-final-on id
docker exec rag-final-on nginx -t
docker exec rag-final-on cat /tmp/runtime-config/config.js
docker image inspect rag-frontend:1.4 --format '{{.Size}}'
docker stats --no-stream rag-final-off rag-final-on
```

## 11. 当前限制与交接事项

1. 当前后端健康检查正常，但运行模式为 mock，MCP 状态为 disabled。
2. 正式工作台已经验证 tool_result、token、citation、done 事件及 Agent 执行结果展示，尚未验证完整 tool_call 生命周期。
3. LDAP、TOTP、JWT 及 RBAC 的真实服务端认证授权需要团队统一联调。
4. NPC 角色目录及真实 SKILL 执行协议尚待后端提供。
5. 工单回写组件已经完成，持久化回写及结构化数据返回仍需后端支持。
6. Agent 执行记录目前保存在前端消息状态中，历史记录恢复依赖后端持久化协议。
7. 当前使用轻量化 Nginx Alpine Slim 基础镜像，验收时实际 Nginx 版本为 1.31.11，与初始实施计划版本存在差异。
8. 客户端取消请求不代表服务器端操作已经撤销，涉及工单创建等操作时应避免盲目重复提交。

## 12. 版本记录

| 版本   | 主要内容                   |
| ---- | ---------------------- |
| v1.0 | 前端容器化部署                |
| v1.1 | 运行时动态配置                |
| v1.2 | LDAP 与 TOTP 认证交互       |
| v1.3 | JWT 会话与 RBAC 权限控制      |
| v1.4 | NPC、SKILL 与 Agent 扩展集成 |

以上版本用于记录开发里程碑，实际本地镜像标签以 Docker 镜像列表为准。

## 13. 后续工作

在团队后端认证、NPC、SKILL 及 MCP 服务完成后，统一确认接口协议，接入真实认证适配器、角色目录和技能事件，并完成多用户权限、真实工单操作及完整 Agent 流程的端到端验收。


## 实验四最终交付说明

### 1. 成员一任务完成情况

| 任务编号  | 任务名称           | 实现及验证情况                                                     |
| ----- | -------------- | ----------------------------------------------------------- |
| S1-01 | 前端 Docker 容器化  | 完成多阶段构建、Nginx 反向代理、SSE 配置、SPA 路由回退及非 root 运行，容器验收通过         |
| S1-02 | 运行时动态配置        | 支持 API_BASE_URL、AUTH_MODE、NPC_ENABLED 等运行时配置，无需重新构建镜像即可切换配置 |
| S1-03 | LDAP 与 TOTP 认证 | 完成登录、二次认证、首次绑定二维码、验证码提交及恢复码展示，前端模拟流程验证通过                    |
| S1-04 | JWT 与角色权限控制    | 完成认证状态管理、会话恢复、401/403 处理及角色权限控制，原有功能回归通过                    |
| S1-05 | NPC 与 SKILL 展示 | 完成 NPC 目录接入、技能徽标、SSE 事件适配、回写结果及工单状态展示，原有展示功能回归通过            |

### 2. Docker 构建与运行

在项目根目录执行：

```bash
docker build -f deploy/frontend.Dockerfile -t rag-frontend:1.0 .
```

启动前端容器：

```bash
docker run -d --name rag-frontend-v3 -p 127.0.0.1:8081:80 -e API_BASE_URL=/ -e AUTH_MODE=off -e NPC_ENABLED=false -e ENABLE_SKILL=false -e APP_VERSION=3.0.0 rag-frontend:1.0
```

默认后端地址为 `host.docker.internal:8000`，可通过 BACKEND_HOST 和 BACKEND_PORT 环境变量调整。

容器内部使用 80 端口，以非 root 用户运行。宿主机端口可根据实际部署环境调整。

### 3. 运行时配置

| 环境变量         | 默认值                  | 说明                   |
| ------------ | -------------------- | -------------------- |
| API_BASE_URL | /                    | API 请求基础地址           |
| AUTH_MODE    | off                  | off 为关闭认证，ldap 为启用认证 |
| NPC_ENABLED  | false                | NPC 功能开关             |
| ENABLE_SKILL | false                | SKILL 功能开关           |
| BACKEND_HOST | host.docker.internal | 后端服务地址               |
| BACKEND_PORT | 8000                 | 后端服务端口               |

### 4. 当前验证范围与待联调事项

* 最终 Docker 镜像构建及基础运行验证通过。
* 原有知识库问答及前端功能回归正常。
* LDAP 登录及 TOTP 首次绑定流程已完成前端模拟验证。
* 首次绑定使用 POST /api/auth/login/totp 提交 password_token 与 code，确认保存恢复码后进入工作台。
* 真实 LDAP、TOTP 校验、JWT 会话恢复及账号锁定处理仍需进一步完善或联调验证。
* NPC 目录、SKILL 事件、NPC 回写及工单状态需结合正式 v3 后端进行端到端验证。
* 会话 token 存储键为 rag.token，有效期键为 rag.token.expiresAt，与实施计划一致。
* 运行时配置采用 jq 生成，容器内部采用非 root 80 端口，网页目录 config.js 为动态配置软链接。
* 模拟测试仅用于验证前端交互，不代表真实后端认证或业务执行成功。

### 5. 交付说明

本阶段在原有 RAG 前端基础上完成容器化部署、运行时配置、认证权限及 Agent 扩展功能开发，保留原有业务功能，并为团队后续集成测试提供前端接口支持。


## 复验整改说明（以本节为最新口径）

- 首次绑定使用 POST /api/auth/login/totp，提交 password_token 和 code；确认保存恢复码后进入工作台。
- /api/auth/me 兼容 {user: ...} 响应；角色支持 admin、kb_admin、editor、employee。
- sessionStorage 使用 rag.token 保存原始 token，rag.token.expiresAt 保存有效期。
- 403 统一提示，不退出会话；429 根据 retry_after 禁用登录并显示倒计时。
- NPC 面板仅在目录接口成功且返回可用角色时显示。
- 容器内部端口改为 80，非 root 运行；网页目录 config.js 软链接至动态生成文件。
- 下列命令替代前文旧部署示例；旧镜像测试数据仅为历史记录。

```powershell
docker build -f deploy/frontend.Dockerfile -t rag-frontend:1.0 .
docker run -d --name rag-retest -p 127.0.0.1:8093:80 -e API_BASE_URL=/ -e AUTH_MODE=off -e NPC_ENABLED=true rag-frontend:1.0
docker exec rag-retest cat /usr/share/nginx/html/config.js
docker exec rag-retest id
docker exec rag-retest nginx -t
```

若环境禁止非 root 绑定 80，可在 docker run 中增加 --sysctl net.ipv4.ip_unprivileged_port_start=0，并记录部署要求。
本次整改仍需实际构建、真实 LDAP/TOTP、403/429 和 NPC 后端联调复验，不将源码修改视为验收通过。
