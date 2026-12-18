# RAG 项目第三阶段（实验四：基础容器化与 Agent 扩展）五人分工与实施计划

> 版本：v3.0-plan　　日期：2026-12-14
> 基线代码：`C:\Users\MECHREVO\Desktop\Lonestar\lessons\岗位实践\RAG_project`（第二阶段合并版，2026-11-27 冻结）
> 对应报告：`exp4\2026实验报告模板-岗位实践(4).docx`（深圳大学实验报告·岗位实践·实验四）
> 适用范围：2026-12-15 ~ 2027-01-02（15 个工作日，按 §6 排期）

---

## 0. 一页结论

### 0.1 三句话

1. **基线已经够用**：第二阶段交付了「上传→解析→分块→向量化→混合检索→带引用回答→多轮记忆/MCP 工具/工单」的完整链路，`tests/` 与 `backend/tests/` 共 165 个测试函数全绿，但全部跑在本机 Python 进程里，数据落在 `data/` 目录下的单个 SQLite 文件和本地文件夹中。
2. **本阶段只做两件事**：把这条链路**装进容器**（3 个自建镜像 + 5 个数据容器 + 4 个数据卷），并在容器化之后补上实验四新要求的 **TOTP + LDAP 权限控制、SKILL 加载、NPC 答疑模拟与回写**。
3. **硬约束**：本阶段只用 `docker build` / `docker run` 手动编排，**自定义网络、Compose、监控一律留到阶段四**；所有新能力必须能一键退回旧模式（`DB_BACKEND=sqlite`、`RETRIEVAL_BACKEND=local`、`AUTH_MODE=off`、`TOOL_BACKEND=local`），保证旧测试不被破坏。

### 0.2 P0 闭环（本阶段验收的那一条线）

```
① docker build 3 个镜像 → ② docker run 5 个数据容器（挂 4 个卷）→ ③ docker run backend/retrieval/frontend
→ ④ 浏览器 8080 打开 → ⑤ LDAP 账号 + TOTP 登录 → ⑥ 上传文档（落 MinIO）
→ ⑦ 检索服务容器内解析/分块/向量化（写 Chroma 卷）→ ⑧ 提问触发 SKILL 加载 + MCP 工具调用（审计落卷）
→ ⑨ NPC 生成回答并回写 MySQL / 未解决写缺口报告到 MinIO → ⑩ 前端显示回答与引用
→ ⑪ docker rm -f 全部容器后按卷重建，数据仍在 → ⑫ 备份 → 清空 → 恢复 → 计数一致
```

### 0.3 五人分工总览

| 成员 | 角色 | 本阶段主责 | 关键交付 | 人日 |
|---|---|---|---|---:|
| 成员一 | 前端与体验 | 前端镜像、登录与 TOTP 两步页、NPC 对话面板、按角色显隐 | `deploy/frontend.Dockerfile`、`views/LoginView.vue`、`views/TotpEnrollView.vue`、`components/NpcPanel.vue` | 13 |
| 成员二 | 平台与数据 | 后端镜像、SQLite→MySQL 迁移、MinIO、**LDAP+TOTP+JWT 认证服务端** | `deploy/backend.Dockerfile`、`db_mysql.py`、`object_store.py`、`auth/` | 18 |
| 成员三 | 检索服务 | 检索服务拆分为独立镜像、Chroma Server 化、入库接口迁移、指标复测 | `retrieval_service/`、`deploy/retrieval.Dockerfile`、`docs/检索评测-v3.md` | 13 |
| 成员四 | Agent 与 NPC | SKILL 规范与加载注入、NPC 人设/答疑/回写、**MCP 审计落卷、SKILL 的 MCP 暴露** | `agent/skills.py`、`skills/*/SKILL.md`、`npc/service.py`、`tools/audit.py` | 16 |
| 成员五 | 集成与交付 | 容器架构与三张配置表、启停/备份脚本、**Redis 与数据容器运维**、权限矩阵与认证验收、E2E、报告 | `docs/容器架构-v3.md`、`deploy/run/*.ps1`、`scripts/e2e_container.py` | 17 |
| **合计** | | | | **77** |

> **成员三（安全与工具）已退出本组**，其 13 人日按「谁离得最近谁接手」拆分：认证服务端 6 人日 → 成员二（本来就在后端容器里）；登录/绑定页增量 1 人日 → 成员一；MCP 审计落卷 2 + SKILL 的 MCP 暴露 2 → 成员四（工具链所有者）；权限矩阵与认证验收 2 人日 → 成员五。成员二由此成为关键路径，缓冲优先给他。
>
> 与第二阶段相比：成员一从「交互细节」转为「能进容器的运行时配置 + 登录/NPC 两个新页面」；成员二新增 MySQL/MinIO 与整套认证服务端；成员三新增「服务拆分 + Chroma Server」；成员四新增「SKILL/NPC + MCP 审计」；成员五新增「编排脚本 + Redis 运维 + 持久化实验 + 截图归档」。

### 0.4 本周（D0–D+4）必须做完的四件事

- [ ] **Docker Desktop 安装完成**（WSL2 后端），`docker run hello-world` 通过；镜像拉取（mysql/minio/redis/chroma/openldap）在国内网络下先验证可用性——**这是全组唯一的外部阻塞项，成员五今天就要解决**。
- [ ] 5 个数据容器全部起来且 `docker ps` 健康（成员五 + 成员二）。
- [ ] `backend` 镜像先用 SQLite 模式在容器里跑通 `/health` 与一次问答（成员二），证明「代码能进镜像」。
- [ ] `frontend` 镜像先用 mock 数据跑通 nginx 静态页 + `/api` 反代（成员一），证明「前端能独立发布」。

---

## 1. 现状、目标与边界

### 1.1 第二阶段已交付能力（基线盘点）

| 能力 | 实现位置 | 状态 | 第三阶段处置 |
|---|---|---|---|
| 前端对话/知识库/引用抽屉/记忆面板 | `frontend/src/`（Vue3+Vite，已有 `dist` 产物） | 可用 | 加登录页、NPC 面板、运行时配置 |
| `/api/chat` SSE、文档 CRUD、入库任务轮询 | `backend/app/main.py`、`routers/*`、`agent_bridge.py` | 可用 | 不改协议，只增加事件与鉴权依赖 |
| 文档解析/分块/向量化 | `ingestion/pipeline.py`、`ingestion/parsers/*`、`ingestion/chunker_v2.py` | 可用（PDF/DOCX/MD/TXT/HTML） | 迁移到检索服务容器内执行 |
| 混合检索 + Chroma 持久化 | `retrieval/hybrid.py`、`retrieval/vector_store.py`（`PersistentClient`） | 可用（hash-256） | 改 `HttpClient`，Chroma 独立容器 |
| 多轮记忆/摘要/偏好 | `memory/*` | 可用 | 迁移到 MySQL 表 |
| MCP 工具/工单/审计 | `tools/*`、`mcp_server/*`、`data/audit/mcp.jsonl` | 可用（本机 stdio） | 容器内 stdio 不变，审计落卷 |
| 数据存储 | `data/app.db`（SQLite WAL）、`data/uploads/`、`data/chroma/` | 单机文件 | → MySQL / MinIO / Chroma Server |
| 测试 | `tests/`、`tests/v2/`、`backend/tests/`（165 个测试函数） | 全绿 | 必须继续全绿（`AUTH_MODE=off` + sqlite 模式） |
| 鉴权 | 无（`docs/接口规范-v2.md` §9 已声明「身份不是鉴权」） | 缺失 | 本阶段补 TOTP+LDAP |

### 1.2 实验四要求 → 现状 → 差距 → 归属

| # | 实验四要求 | 现状 | 差距（本阶段要补的） | 主责 |
|---:|---|---|---|---|
| 1 | ≥2 个服务写 Dockerfile，多阶段/层合并/.dockerignore/非 root/环境变量注入/对比镜像大小 | 无任何 Dockerfile | 3 个 Dockerfile + 3 个 `.dockerignore` + 非 root + 实测大小表 | 二/一/三 |
| 2 | 容器运行、查看、进入、日志、删除；镜像/容器/仓库/生命周期关系 | 只有本机进程 | `deploy/run/` 启停脚本 + 每条 `docker run` 可复现 + 报告说明段 | 五 |
| 3 | Volume 与 Bind Mount 迁移实验三数据；删容器重建数据仍在；备份恢复 | SQLite 文件 + 本地目录 | 4 卷 + 4 路 bind + 删除重建验证 + mysqldump/tar/mc 备份恢复 | 二/五 |
| 4 | 容器内 MySQL/Redis/MinIO/ChromaDB，建库建表、种子数据、写入查询 | SQLite / 本地文件 / 本地 Chroma 目录 | 5 个数据容器 + `init/*.sql` + 种子 + 迁移脚本 | 二/三/五 |
| 5 | 容器化流程：上传→解析→分块→向量化→检索 | 单进程内完成 | 拆到 retrieval 容器，backend 通过 HTTP 提交任务 | 三/二 |
| 6 | 不同功能分别打包（前端/后端/检索） | 单体仓库 | 3 个镜像按功能域拆分，镜像职责表 | 全员 |
| 7 | TOTP + LDAP 权限控制 | 无 | `auth/` 模块 + OpenLDAP 容器 + 角色矩阵 + 前端登录 | 二/一 |
| 8 | SKILL 加载 | 无 | `SKILL.md` 规范 + 加载匹配注入 + `skill` 事件 + 落库 | 四/二 |
| 9 | NPC 答疑模拟与回写 | 无 | persona 配置 + 问答 + 回写 MySQL + 缺口报告 + 前端面板 | 四/一 |
| 10 | MCP 调用日志截图 | 本机 JSONL | 容器内落卷 + `docker logs` 摘要行 + trace_id 串联 | 四 |
| 11 | 架构图、端口/卷/环境变量表、启动方式、下一阶段计划 | 无 | `docs/容器架构-v3.md` + 报告 §2.3–2.5 + §11 | 五 |

### 1.3 本阶段交付定义（F1–F6）

| 编号 | 交付 | 验收口径 |
|---|---|---|
| **F1** | 容器化交付：`rag-backend:1.0`、`rag-frontend:1.0`、`rag-retrieval:1.0` | 三镜像可从零构建；非 root 运行；镜像大小有实测对比表 |
| **F2** | 数据层容器化与迁移：MySQL 8.0、Redis 7、MinIO、Chroma 1.5.9、OpenLDAP | 4 个卷持久化；迁移后行数/对象数/向量数与原库一致；删容器重建不丢 |
| **F3** | 认证与权限：LDAP 校验 + TOTP 二次验证 + 角色（admin/hr/employee） | 未登录 401、越权 403、`AUTH_MODE=off` 可演示 |
| **F4** | SKILL 机制：`skills/*/SKILL.md` 被加载并注入提示词 | SSE 出现 `skill` 事件；`skill_loads` 表有行；提示词片段可截图 |
| **F5** | NPC 答疑模拟：4 个 NPC 人设、答疑、回写、未解决转工单与缺口报告 | `npc_interactions` 有行；MinIO 有 gap JSON；前端可选 NPC |
| **F6** | 集成与交付：编排脚本、E2E、文档、截图集、下一阶段计划 | `scripts/e2e_container.py` 一条命令全绿；10 张重点截图齐全 |

### 1.4 非目标（明确不做，避免范围蔓延）

- 不做 Docker Compose、自定义 bridge 网络、服务发现、健康检查编排引擎（阶段四）。
- 不做 Prometheus/Grafana/cAdvisor 监控、日志聚合（阶段四）。
- 不做 HTTPS/证书、OAuth2/SSO、多租户、K8s。
- 不做 OCR、真实企业 LDAP 对接（用 OpenLDAP 模拟，LDIF 造 3 个用户）。
- 不重写检索算法；本阶段只有「打包方式」变化，检索指标要求「不下降」而非「提升」。

### 1.5 兼容性红线（违反即回滚）

1. `python -m unittest discover -s tests` 与 `pytest tests/v2` 在 `DB_BACKEND=sqlite`、`RETRIEVAL_BACKEND=local`、`AUTH_MODE=off`、`TOOL_BACKEND=local` 下必须全绿。
2. `/api/chat` 的 SSE 事件与字段**只增不改**（新增 `skill`、`npc`，不改 `token/citation/done` 语义）。
3. 默认值全部保持旧行为：不设环境变量时等价于第二阶段。
4. 任何密钥（`LLM_API_KEY`、`MYSQL_ROOT_PASSWORD`、`JWT_SECRET`、LDAP 密码）**只能通过 `--env-file`/`-e` 注入**，不得出现在 Dockerfile、镜像层、前端产物、git 中。
5. 数据迁移前必须先备份；迁移脚本必须支持 `--dry-run` 与 `--verify`；回滚路径写在文档里。

---

## 2. 目标容器架构

### 2.1 架构图（本阶段：默认 bridge + 宿主端口 + host.docker.internal）

```
┌───────────────────────────── 宿主机 Windows（Docker Desktop / WSL2）─────────────────────────────┐
│                                                                                                │
│   浏览器  http://localhost:8080                                                                │
│      │                                                                                         │
│      ▼                                                                                         │
│  ┌────────────────────┐   8080:80     ┌──────────────────────┐  8000:8000   ┌───────────────┐  │
│  │ rag-frontend       │──────────────▶│ rag-backend          │─────────────▶│ rag-retrieval │  │
│  │ nginx:1.27-alpine  │  /api 反代     │ python:3.12-slim     │  8100:8100   │ FastAPI+Chroma│  │
│  │ （静态 dist）       │               │ FastAPI + uvicorn    │◀─────────────│ client        │  │
│  └────────────────────┘               │ 非 root: appuser     │  /search     └───────┬───────┘  │
│                                       └──────────┬───────────┘                      │          │
│                                                  │ host.docker.internal              │          │
│        ┌───────────────┬───────────────┬─────────┴────────┬─────────────────┐        │          │
│        ▼               ▼               ▼                  ▼                 ▼        ▼          │
│  ┌───────────┐  ┌───────────┐  ┌────────────┐  ┌──────────────┐  ┌──────────────┐ ┌──────────┐ │
│  │ rag-mysql │  │ rag-redis │  │ rag-minio  │  │ rag-chroma   │  │ rag-ldap     │ │（同左）  │ │
│  │ mysql:8.0 │  │ redis:7   │  │ minio      │  │ chroma 1.5.9 │  │ openldap     │ │          │ │
│  │ 3306      │  │ 6379      │  │ 9000/9001  │  │ 8001:8000    │  │ 1389:389     │ │          │ │
│  └─────┬─────┘  └─────┬─────┘  └──────┬─────┘  └──────┬───────┘  └──────┬───────┘ └──────────┘ │
│        │              │               │               │                 │                      │
│   rag-mysql-data  rag-redis-data  rag-minio-data  rag-chroma-data      （ldap 配置卷/无状态）    │
│        │                                                                                       │
│   bind：./data/uploads  ./knowledge_base(ro)  ./skills(ro)  ./backup                             │
└────────────────────────────────────────────────────────────────────────────────────────────────┘
```

要点：

- 本阶段**所有容器都在默认 bridge 网络**，靠「宿主端口发布 + `host.docker.internal`」互通；启动脚本统一加 `--add-host=host.docker.internal:host-gateway` 以兼容 Linux 主机。
- 应用容器之间也走宿主端口（nginx → 8000 → 8100），链路清晰、`docker port` 可查，方便截图；代价是多一跳 NAT，课程演示可接受。
- 阶段四把这张图换成自定义网络 + 服务名 + Compose；本阶段文档要明确写出「这是临时方案」，这正是报告里「下一阶段计划」的伏笔。

### 2.2 镜像清单

| 镜像 | Base | 构建方式 | 关键约束 | 预估大小 |
|---|---|---|---|---:|
| `rag-frontend:1.0` | `nginx:1.27-alpine` | 多阶段：`node:20-alpine` 构建 → nginx 运行 | 只拷贝 `dist/`；`envsubst` 注入运行时配置；非 root（nginx unprivileged） | ~45 MB |
| `rag-backend:1.0` | `python:3.12-slim` | 多阶段：builder 装 wheel → 运行层只拷 wheel | `appuser` 非 root；合并 pip 层；`HEALTHCHECK`；不含 tests/frontend/data | 预估 320 MB（实测回填） |
| `rag-retrieval:1.0` | `python:3.12-slim` | 单阶段（依赖少） | Chroma client + 解析器；非 root；不装 torch | 预估 450 MB |
| （可选）`rag-retrieval-bge:1.0` | 同上 | 单阶段 + 预下载 BGE 模型 | 仅作镜像大小对照组，P1 | 预估 2.4 GB |

> 说明：主镜像用 `HashEmbeddingProvider(dim=256)`（第二阶段已有，确定性、无需下载模型），保证镜像小、构建可复现；BGE 胖镜像作为「镜像大小对比」素材，不纳入 P0 闭环。

### 2.3 容器与端口映射

| 服务 | 容器名 | 宿主端口 → 容器端口 | 健康检查 | 依赖 |
|---|---|---|---|---|
| 前端 | `rag-frontend` | `8080:80` | `wget -qO- localhost/` | backend |
| 后端 | `rag-backend` | `8000:8000` | `GET /health` | mysql/minio/redis/retrieval |
| 检索 | `rag-retrieval` | `8100:8100` | `GET /health` | chroma |
| MySQL | `rag-mysql` | `3306:3306` | `mysqladmin ping` | — |
| Redis | `rag-redis` | `6379:6379` | `redis-cli ping` | — |
| MinIO | `rag-minio` | `9000:9000`、`9001:9001` | `mc ready local`（脚本轮询） | — |
| Chroma | `rag-chroma` | `8001:8000` | `GET /api/v1/heartbeat` | — |
| OpenLDAP | `rag-ldap` | `1389:389`（可选 `1636:636`） | `ldapsearch` 探测 | — |

端口冲突提醒：`8000` 与第二阶段本机 uvicorn 相同，**联调时先停掉本机 `python -m uvicorn`**；`3306/6379` 若与本机已装服务冲突，改宿主端口并在 `.env` 里同步（配置表必须写「可改」）。

### 2.4 数据卷与挂载

| 名称 | 类型 | 容器内路径 | 内容 | 删除容器后 | 备注 |
|---|---|---|---|---|---|
| `rag-mysql-data` | Volume | `/var/lib/mysql` | 全部业务表 | 保留 | 备份用 `mysqldump` |
| `rag-chroma-data` | Volume | `/chroma/chroma` | 向量集合 | 保留 | 备份用 tar |
| `rag-minio-data` | Volume | `/data` | 原文对象 + gap 报告 | 保留 | 备份用 `mc mirror` |
| `rag-redis-data` | Volume | `/data` | AOF（限流/重放标记） | 可重建 | 列为「可丢失」对比项 |
| `./data/uploads` | Bind | `/app/data/uploads` | 原文本地副本 | 保留（宿主） | 与 MinIO 做 Volume/Bind 对比 |
| `./knowledge_base` | Bind(ro) | `/kb` | 种子文档 | — | 只读，防止误写 |
| `./skills` | Bind(ro) | `/skills` | `SKILL.md` | — | 改文件即生效，体现「配置与代码分离」 |
| `./backup` | Bind | `/backup` | 备份产物 | 保留（宿主） | 备份/恢复脚本共用 |

结论性对比（写进报告）：**有状态数据用 Volume**（生命周期独立于容器、跨平台、可 `docker volume` 管理）；**需要人直接编辑/查看的内容用 Bind Mount**（技能文件、种子文档、备份产物、与宿主共享的 uploads）；临时目录（`/tmp`、解析中间文件）不挂卷，随容器销毁。

### 2.5 启动顺序（脚本固化，也是报告「启动方式」）

1. 检查 Docker 可用 → 2. `rag-mysql` → 等 `mysqladmin ping`（≤120s）→ 3. 执行 `init/01_schema.sql`、`02_seed.sql`（容器首次启动自动执行，脚本再幂等校验）→ 4. `rag-minio` → 等 9000 → 建 bucket `rag-uploads`、`rag-exports` → 5. `rag-redis`、`rag-chroma`、`rag-ldap` → 6. `rag-retrieval`（等 `/health`）→ 7. `rag-backend`（等 `/health`，此时 `/health` 各依赖应为 `ok`）→ 8. `rag-frontend` → 9. 打开 `http://localhost:8080`。

---

## 3. 关键设计决策（开工前拍板，不再讨论）

| 编号 | 决策 | 理由（写进报告的「为什么」） |
|---|---|---|
| **D-1** | **一个仓库、按服务分 Dockerfile**（`deploy/backend.Dockerfile`、`frontend.Dockerfile`、`retrieval.Dockerfile`），不用单文件多 target | 「不同功能分别打包」的直接体现；各镜像构建缓存互不污染；依赖集合不同（检索要 chromadb/解析器，后端不要），分文件能真实减小镜像 |
| **D-2** | 默认 bridge + 宿主端口 + `host.docker.internal`，**不使用 `--link`** | 满足「本阶段手动 `docker run`、不用自定义网络」；`--link` 已废弃且会误导后续 Compose 迁移 |
| **D-3** | **双后端**：`DB_BACKEND=sqlite|mysql`，MySQL 实现独立文件，不做自动方言翻译 | 保留 SQLite 让既有测试继续跑（红线 1）；手写 MySQL 实现比写 SQL 翻译器更可控、更快 |
| **D-4** | Chroma 改为 **Server 模式**（`chromadb/chroma:1.5.9`），客户端 `HttpClient`，`CHROMA_MODE=server|persistent` | 向量库是「有状态服务」，容器化后必须脱离本地目录；同时保留 persistent 模式给单测 |
| **D-5** | MinIO 作为**原文主存**，本地 `data/uploads` 降级为回退；下载/预览**走 backend 代理流**，不暴露 presigned URL | 容器内生成的 presigned URL 用 `host.docker.internal`，宿主机浏览器解析不了；代理流复用现有接口，零前端改动 |
| **D-6** | 认证放在 backend 容器内（`auth/`），**不单独做 auth 容器**；LDAP 才是独立身份提供方 | 「按功能域拆分」不是「按每个技术点拆容器」；auth 与 `/api/chat` 同生命周期、共享会话与 DB 连接，独立容器只会增加编排成本 |
| **D-7** | SKILL 以**文件**为唯一源（`skills/*/SKILL.md`，bind mount 只读），不进镜像 | 改技能不需要重建镜像，正好演示 Bind Mount 的价值；镜像保持「代码」、挂载提供「内容」 |
| **D-8** | 入口统一由 `deploy/run/start.ps1` 逐个 `docker run`，**每条命令可见可复制** | 教师要求本阶段手动编排；脚本只是「把命令记下来」，报告里仍按命令逐条说明，不引入 Compose |

---

## 4. 功能—人员责任矩阵

| 能力 | 主 R | 备 R | 说明 |
|---|---|---|---|
| 前端镜像与运行时配置 | 成员一 | 成员五 | nginx 模板 + `window.__APP_CONFIG__` |
| 登录/TOTP 页、角色显隐 | 成员一 | 成员二 | 依赖 `/api/auth/*` 契约（§7.3） |
| NPC 对话面板 | 成员一 | 成员四 | 依赖 `skill`/`npc` 事件（§7.5） |
| 后端镜像、非 root | 成员二 | 成员五 | 多阶段 + `appuser` |
| MySQL 表结构、迁移脚本 | 成员二 | 成员五 | 含 `users/auth_events` 建表 |
| MinIO 适配、bucket 初始化 | 成员二 | 成员三 | 入库读对象 |
| Redis 接入（限流/重放） | 成员五 | 成员二 | 容器与连接串归成员五，业务调用在成员二 |
| 健康自检 `/health` 分段 | 成员二 | 成员五 | 截图素材 |
| OpenLDAP 容器、LDIF 种子 | 成员五 | 成员二 | 3 用户 3 组，bind 校验在成员二 |
| LDAP 客户端与角色映射 | 成员二 | 成员五 | `memberOf` → admin/hr/employee |
| TOTP+JWT、认证路由与依赖 | 成员二 | 成员一 | `AUTH_MODE=off` 兜底 |
| 权限矩阵文档与 401/403 验收 | 成员五 | 成员二 | 文档 + 用例，前端文案配合成员一 |
| MCP 审计落卷与日志行 | 成员四 | 成员五 | 卷 `./data/audit` |
| SKILL 的 MCP 工具/资源 | 成员四 | 成员二 | `skill_list`/`skill_load` |
| 检索服务拆分与接口 | 成员三 | 成员二 | §7.7 |
| Chroma Server 迁移 | 成员三 | 成员五 | 卷 + 重建索引 |
| 入库链路迁到容器 | 成员三 | 成员二 | 解析器依赖 |
| 检索镜像与大小对比 | 成员三 | 成员五 | 含可选 BGE 变体 |
| SKILL 加载/匹配/注入 | 成员四 | 成员二 | `agent/skills.py` |
| NPC 人设、答疑、回写 | 成员四 | 成员一 | 依赖 `npc_interactions` |
| 缺口报告与转工单 | 成员四 | 成员二 | 复用 `ticket_service` |
| 架构图与三张配置表 | 成员五 | 全员 | 各人提交自己那部分行 |
| 启停/备份/E2E 脚本 | 成员五 | 成员二 | `deploy/run/*` |
| 持久化实验与截图归档 | 成员五 | 成员一 | 报告 §实验过程 |
| 报告与分工表定稿 | 成员五 | 全员 | 见 §9.3 |

**读法**：主 R 负责设计与合并，备 R 必须在主 R 缺席时能接管（要求：两人都要能跑通「build + run + 一次问答」）。

---

## 5. 五人任务书

> 约定：人日为「净工作人日」，不含会议与返工；每个交付物都要有可执行验证步骤；表内编号 `S<成员>-<序号>` 用于周会与报告中引用。

### 5.1 成员一 · 前端与体验（13 人日）

**定位**：把 Vue 应用变成「一个 40MB 的 nginx 镜像」，并承接实验四新增的两个交互面——登录/二次验证、NPC 对话。原成员三退出后，认证的**界面侧**整体归本成员，**服务端**由成员二实现（§5.2）。

| 编号 | 任务 | 交付物 | 人日 |
|---|---|---|---:|
| S1-01 | 前端镜像（多阶段）+ nginx 配置模板 + `.dockerignore` | `deploy/frontend.Dockerfile`、`frontend/nginx/default.conf.template`、`frontend/.dockerignore` | 2 |
| S1-02 | 运行时配置：`window.__APP_CONFIG__`（`API_BASE_URL`、`AUTH_MODE`、`NPC_ENABLED`）由 entrypoint `envsubst` 生成，`api/client.ts` 优先读它 | `frontend/docker/entrypoint.sh`、`api/client.ts` 改动 | 1 |
| S1-03 | 登录与两步验证：账号密码（LDAP）→ TOTP 六位码；`INVALID_CREDENTIALS`/`TOTP_REQUIRED`/`TOTP_INVALID`/`ACCOUNT_LOCKED` 四类错误分别提示；TOTP 绑定页（二维码 + 校验 + 恢复码） | `views/LoginView.vue`、`views/TotpEnrollView.vue`、`api/auth.ts` | 4 |
| S1-04 | 认证态与角色：token 存 `sessionStorage`，401 自动回登录、403 统一提示；顶栏用户名/角色徽标；employee 隐藏上传/删除/NPC 管理入口；`AUTH_MODE=off` 时隐藏登录入口 | `stores/auth.ts`、`router` 守卫、`components/AuthBadge.vue` | 2 |
| S1-05 | NPC 对话面板：NPC 下拉（`GET /api/npc/personas`）、消息显示 NPC 名与部门、回答卡片显示 SKILL 徽标与「已回写/已转工单」状态 | `components/NpcPanel.vue`、`components/SkillBadge.vue`、`views/ChatView.vue` 接入 | 4 |

**关键实现要求**

1. 镜像内**不得**包含 `node_modules`、`src`、`.env`；`.dockerignore` 必须列出 `node_modules`、`dist`、`*.log`、`.env*`。
2. nginx 只做两件事：静态文件 + `/api` 反代到 `http://host.docker.internal:8000`；开启 `proxy_buffering off` 以支持 SSE（否则打字机效果会整段出现，截图不好看）。
3. 非 root 运行二选一：用 `nginxinc/nginx-unprivileged`（容器内 8080）或保留 `nginx:alpine` 但去掉 `user` 指令并以 UID 1000 启动。**默认容器内 80 / 宿主 8080**（与 §2.3 一致）；若宿主 8080 被占用，仅改宿主侧为 `8081:80`，并在 `deploy/env/frontend.env.example` 里注明。
4. 所有新页面在没有后端时必须能显示「服务未就绪」而不是白屏（演示容错）。
5. NPC 相关 UI 默认隐藏，由 `/api/npc/personas` 是否可用决定，避免 `AUTH_MODE=off` 演示时崩。
6. 登录态只认后端返回的 `role`，前端不做权限推断（越权提示必须来自 403 响应，而不是本地隐藏按钮）。

**验收标准**

- [ ] `docker build -f deploy/frontend.Dockerfile -t rag-frontend:1.0 .` 成功，且 `docker images` 显示 < 60MB。
- [ ] `docker run -p 8080:80 rag-frontend:1.0` 后浏览器可打开，刷新任意子路由不 404（`try_files`）。
- [ ] 改 `-e API_BASE_URL=http://localhost:8000` 后无需重建镜像，前端请求地址随之变化（截图：`docker exec cat /usr/share/nginx/html/config.js`）。
- [ ] 登录页能分别显示「密码错」「TOTP 错」「账号锁定」三种错误；越权上传时提示 403 文案；`AUTH_MODE=off` 时直接进首页。
- [ ] 绑定页能出二维码并完成一次绑定→校验闭环（后端联调通过）。
- [ ] NPC 面板能显示 SKILL 徽标（后端未实现时用 mock 事件验证）。

**依赖与协作**：S1-03/S1-04 等成员二给 `/api/auth/*` 契约（§7.3，D+2 冻结）；S1-05 等成员四给事件字段（§7.5）；成员五提供 `start.ps1` 中的前端启动段。

---

### 5.2 成员二 · 平台与数据（18 人日）

**定位**：全组「地基」——后端进镜像、SQLite 换 MySQL、文件换 MinIO，**并接管原成员三的认证服务端**（LDAP/TOTP/JWT 与权限依赖）。他卡住则全组卡住，任务顺序按「先能跑、再好用」排。

| 编号 | 任务 | 交付物 | 人日 |
|---|---|---|---:|
| S2-01 | 后端镜像：多阶段 builder（编译 wheel）+ slim 运行层；`appuser` 非 root；`HEALTHCHECK`；`.dockerignore` | `deploy/backend.Dockerfile`、`backend/.dockerignore` | 2 |
| S2-02 | MySQL 接入：`init/01_schema.sql`（9 张旧表 + 4 张新表 `users/auth_events/skill_loads/npc_interactions`）、`init/02_seed.sql`（含 3 个 LDAP 用户种子）；`db_mysql.py` 与现有 `db.py` 同名函数；`DB_BACKEND` 切换；连接重试 | `deploy/mysql/init/*.sql`、`backend/app/db_mysql.py` | 4 |
| S2-03 | 迁移脚本：SQLite → MySQL，`--dry-run`/`--verify`，幂等 upsert，逐表计数对比输出 | `scripts/migrate_sqlite_to_mysql.py` | 2 |
| S2-04 | MinIO 对象存储：`object_store.py`（put/get/stat/delete/list），`STORAGE_BACKEND=local|s3`；bucket 自动创建；上传落 MinIO；下载仍走 backend 代理 | `backend/app/object_store.py`、`routers/documents.py` 改动 | 3 |
| S2-05 | 配置与健康：`/health` 输出 `db/storage/cache/retrieval/llm/auth` 分段状态与版本号；环境变量优先级（`os.environ` > `.env` > 默认）；启动自检日志；`AUTH_MODE!=off` 且 `JWT_SECRET` 为空时拒绝启动 | `backend/app/config.py`、`main.py`、`docs/配置说明-v3.md` | 1 |
| S2-06 | LDAP 客户端：服务账号连接、用户 bind 校验、按 `memberOf` 映射角色（`admins`→admin、`hr`→hr、`employees`→employee） | `auth/ldap_client.py`、`deploy/ldap/seed.ldif`（协作成员五） | 2 |
| S2-07 | TOTP + JWT：`pyotp` 生成/校验（`valid_window=1`）、secret 用 `Fernet` 加密落 MySQL、JWT HS256（`sub/role/exp/iat`，8h） | `auth/totp.py`、`auth/jwt.py` | 2 |
| S2-08 | 认证路由与依赖：`login`（LDAP 校验后返回 `totp_required`）、`totp/verify`、`totp/enroll`（otpauth URI + PNG）、`me`；`require_user`/`require_role`；`AUTH_MODE=off` 返回虚拟 admin | `auth/router.py`、`auth/deps.py`、`main.py` 挂载 | 2 |

**关键实现要求**

1. **方言差异要显式处理**：`AUTOINCREMENT`→`AUTO_INCREMENT`、`?`→`%s`、`strftime`→`DATE_FORMAT`、`INSERT OR REPLACE`→`ON DUPLICATE KEY UPDATE`、布尔用 `TINYINT(1)`、时间用 `DATETIME(6)` 且统一 UTC 存储（TOTP 依赖时间，时钟不一致会直接失败）。
2. 表字符集 `utf8mb4_0900_ai_ci`，引擎 InnoDB；`documents(kb_id, sha256)` 的部分唯一索引改写成**生成列 + 唯一索引**（`sha256_active` 生成列，`deleted_at IS NULL` 时等于 `sha256` 否则 NULL），保持「删除后可重传」语义。
3. 迁移脚本必须能「跑两遍不重复」；`--verify` 输出形如 `documents: sqlite=128 mysql=128 OK`。
4. 镜像内不得包含 `data/`、`tests/`、`frontend/`、`.env`；`docker run --env-file deploy/env/backend.env` 注入配置。
5. **不要把 `APP_DATA_DIR` 指到卷里**：容器内固定 `/app/data`，卷只挂 `uploads` 与 `audit` 两个子目录，避免整目录被空卷覆盖导致镜像内种子文件消失。
6. 密码永不落库、不落日志；LDAP bind 失败统一返回 `INVALID_CREDENTIALS`，不区分「用户不存在/密码错」。
7. 角色判定只信 LDAP 的 `memberOf`，`users.role` 只作缓存与审计；LDAP 不可用时 `AUTH_MODE=off` 可降级演示。
8. `AUTH_MODE=off` 时所有依赖返回一个虚拟 admin 用户，保证旧测试与 E2E 不被认证卡住（红线 3）。

**验收标准**

- [ ] `docker run` 后 `GET /health` 返回 `{"status":"ok","db":{"backend":"mysql","ok":true},...}`，且含 `auth` 分段。
- [ ] `docker exec rag-mysql mysql -e "SHOW TABLES"` 可见 13 张表；`SELECT COUNT(*) FROM documents` 与迁移前一致。
- [ ] 同一文件重复上传不产生重复行（幂等）；删除后重传成功。
- [ ] 停掉 MinIO 容器后上传报 `STORAGE_UNAVAILABLE`，聊天与检索仍可用（降级不崩）。
- [ ] `ldapsearch -H ldap://localhost:389 -D "cn=admin,dc=rag,dc=local" -w ... -b "dc=rag,dc=local"` 能看到 3 个用户与 3 个组（容器由成员五起）。
- [ ] 错误密码 → 401；密码对但 TOTP 错 → 401 `TOTP_INVALID`；正确 → 拿到 JWT，`/api/auth/me` 返回角色；employee 调 `POST /api/documents` → 403。
- [ ] `AUTH_MODE=off` 下旧测试 `pytest tests/v2 -q` 仍 59 passed；`DB_BACKEND=sqlite` 同样全绿。

**依赖与协作**：需成员三提供检索服务地址与 `/ingest` 契约；需成员五起 MySQL/MinIO/LDAP/Redis 容器与建卷、维护 `权限矩阵-v3.md`；前端契约由成员一按 §7.4/§7.10 消费。

---

### 5.3 成员三 · 检索服务（13 人日）

**定位**：把「检索」从后端进程里的一个模块，变成**独立镜像、独立端口、独立扩缩**的服务，并让向量库从本地目录搬到 Chroma Server。

| 编号 | 任务 | 交付物 | 人日 |
|---|---|---|---:|
| S3-01 | 检索服务骨架：`GET /health`、`POST /search`、`POST /ingest`（202 + job_id）、`GET /ingest/jobs/{id}`、`GET /stats` | `retrieval_service/app.py`、`retrieval_service/jobs.py` | 4 |
| S3-02 | Chroma Server 化：`vector_store.py` 增加 `HttpClient` 分支（`CHROMA_MODE=server|persistent`），collection 命名沿用 `collection_name(prefix, fingerprint)`；迁移用「重新入库」而非搬目录 | `retrieval/vector_store.py`、`scripts/repopulate_chroma.py` | 3 |
| S3-03 | 入库迁移：解析/分块/embedding 在检索服务内执行（复用 `ingestion/*`）；`/ingest` 接受 `object_key`（MinIO）或 `path`（bind 挂载），中间文件只落 `/tmp` 并清理 | `retrieval_service/ingest_runner.py` | 2 |
| S3-04 | 后端切换：`retrieval_client.py`（httpx，超时 10s、重试 2 次、失败回退本地）；`jobs.py` 提交远程任务并轮询进度回写 `ingest_jobs` | `backend/app/retrieval_client.py`、`jobs.py` | 2 |
| S3-05 | 检索镜像：slim + 精简依赖（chromadb client、pypdf、python-docx、bs4）；可选 BGE 变体作大小对照 | `deploy/retrieval.Dockerfile`、`requirements-retrieval.txt` | 1 |
| S3-06 | 指标复测：容器内重跑 `scripts/eval_retrieval.py`，对比 server 模式与本地模式的 Recall@5/MRR/p95，写差异说明 | `docs/检索评测-v3.md` | 1 |

**关键实现要求**

1. `/search` 返回结构与第二阶段 `retrieval.hybrid.search_v2` 的 hit 字段**逐字段兼容**（`doc_name/chunk_id/text/score/source/page`），前端与 Agent 零改动。
2. `/ingest` 必须幂等：同 `doc_id + version + sha256` 重复提交直接返回已有 job；失败可重试；进度分阶段（`parse→chunk→embed→upsert`）。
3. Chroma Server 与 client **大版本必须一致**（本地 1.5.9 ↔ 镜像 `chromadb/chroma:1.5.9`）；启动时 `/health` 打印 server 版本，版本不符直接报错。
4. 检索服务不写业务库：只依赖 Chroma + 只读对象（原文），所有文档元数据仍在 MySQL，由后端管。
5. `RETRIEVAL_BACKEND=local` 时后端仍走进程内检索，保证无检索容器也能演示（红线 3）。
6. 向量库迁移优先「从原文重建索引」，因为 hash embedding 确定性强、成本低；**不要**直接拷贝 `data/chroma`（路径、版本、段合并状态都可能不兼容）——这条要写进报告，是「迁移踩坑」的好素材。

**验收标准**

- [ ] `docker run -p 8100:8100 rag-retrieval:1.0` 后 `/health` 显示 `chroma=1.5.9, collections=1, embedding=hash-256`。
- [ ] 从 UI 上传一个 PDF，`ingest_jobs` 状态 `queued→running→succeeded`，`/stats` 的向量数增加。
- [ ] 提问命中该文档，引用卡片书名正确。
- [ ] 容器内复测：Recall@5 ≥ 0.95（不下降），p95 < 300ms，写入报告。
- [ ] 停掉 retrieval 容器后，后端 `/health` 标 `retrieval: degraded`，聊天返回明确错误而非 500。

**依赖与协作**：成员二提供 MinIO bucket 与 `object_key` 命名规则（`{doc_id}/{version}/{filename}`）；成员五提供 Chroma 容器与卷；成员四的 SKILL 检索增强（如需）通过 `/search` 的 `mode=hybrid` 参数扩展，不改接口。

---

### 5.4 成员四 · Agent 与 NPC（16 人日）

**定位**：实验四要求里最「Agent」的两块——**SKILL 被加载**（可观测）与 **NPC 答疑模拟**（有回写），两者都要在容器里留下证据；原成员三退出后，**工具层的 MCP 审计与 SKILL 暴露**也归本成员（与技能加载共用一套代码，拆给外人反而多一轮联调）。

| 编号 | 任务 | 交付物 | 人日 |
|---|---|---|---:|
| S4-01 | SKILL 加载器：扫描 `SKILLS_DIR`（`/skills`）、解析 YAML frontmatter、关键词+向量匹配打分、注入 system prompt（≤800 token，超限截断并记录）、`skill_loads` 落库 | `agent/skills.py`、`tests/v3/test_skills.py` | 3 |
| S4-02 | 三个 SKILL 样例：年假计算、报销预审、转人工话术（含输入/规则/输出格式/禁止事项） | `skills/annual-leave/SKILL.md`、`skills/expense-precheck/SKILL.md`、`skills/npc-handoff/SKILL.md` | 2 |
| S4-03 | SSE `skill` 事件 + 引用扩展：回答标注 `skill_used`，`CitationBookV2` 增加 `skill` 字段 | `agent/orchestrator_v2.py` 改动 | 1 |
| S4-04 | NPC 人设与路由：4 个 NPC（HR/IT/财务/行政），各带 `dept_scope`、`tone`、`allowed_tools`、`escalation_threshold`；`ChatRequest.npc_id`；persona 提示词拼装 | `npc/personas.yaml`、`npc/service.py`、`prompts_npc.py` | 2 |
| S4-05 | NPC 回写：`npc_interactions` 落库（问题/回答/引用/skill/resolved/satisfaction）；未解决→建工单 + 缺口 JSON 写 MinIO `rag-exports/npc-gaps/{date}/`；SSE `npc` 事件 | `npc/writeback.py` | 2 |
| S4-06 | 评测与回归：`test_npc.py`、`docs/Agent评测-v3.md`（skill 命中率、NPC 回写成功率、转工单率） | `tests/v3/`、`docs/Agent评测-v3.md` | 2 |
| S4-07 | MCP 审计容器化：审计 JSONL 落 `./data/audit/mcp.jsonl`（bind），补 `container`/`pid`/`trace_id` 字段；`docker logs` 打一行摘要（tool/ok/latency） | `tools/audit.py` 改动、`docs/MCP方案-v3.md` 补节 | 2 |
| S4-08 | SKILL 的 MCP 暴露：`skill_list`/`skill_load` 工具 + `skill://{name}` 资源；`tool_router` 增加 skill 意图（复用 S4-01 的加载器） | `mcp_server/tools.py`、`resources.py`、`agent/tool_router.py` | 2 |

**关键实现要求**

1. SKILL 匹配必须是**可解释**的：打分拆成 `keyword_hit`、`domain_hit`、`explicit_request`，日志打印「为什么选它」，截图才有信息量。
2. 注入预算硬限制：超过 800 token 截断并在 `skill_loads.truncated=1`；不允许把整个 SKILL.md 无脑塞进 prompt（成本与效果双输）。
3. NPC 的回答必须仍走「检索→引用→校验」主链路，NPC 只改**人设与话术**，不改事实来源——否则引用会失真，违背项目已有的「无答案不编」原则。
4. 回写失败不能影响回答：回写用「事务 + try/except + 日志」，失败只记 `writeback_error`，SSE 仍发 `done`。
5. 缺口报告字段：`npc_id/session_id/question/top_hits/citations/reason/created_at`，便于人工补知识；文件命名带时间戳，防覆盖。
6. 缺省 NPC = 「通用助手」，未指定 `npc_id` 时行为与第二阶段完全一致（红线 3）。
7. 审计文件按天轮转（`mcp-YYYYMMDD.jsonl`），保留 `trace_id` 与 `user_id`，参数只记 hash（沿用第二阶段约定），避免 bind 目录无限增长。

**验收标准**

- [ ] 问「年假怎么算」→ 日志出现 `skill=annual-leave score=...`，SSE 有 `skill` 事件，前端徽标显示「年假计算」。
- [ ] 问「报销需要哪些材料」选「财务 NPC」→ 回答带财务口吻，`npc_interactions` 新增一行，`resolved=1`。
- [ ] 问一个知识库没有的问题 → `resolved=0`，生成工单号，MinIO 出现 gap JSON（截图对象列表）。
- [ ] 停掉 MinIO 后回写失败，但回答仍完整返回（降级测试）。
- [ ] `docs/Agent评测-v3.md` 有数字：skill 命中率、NPC 回写成功率、平均延迟。
- [ ] `TOOL_BACKEND=mcp` 一次问答后，`data/audit/mcp.jsonl` 新增行，`docker logs rag-backend | grep tool_audit` 可见摘要；`skill_list` 工具能列出 3 个 SKILL。

**依赖与协作**：成员二提供 `npc_interactions/skill_loads` 表与 MinIO bucket；成员一按 §7.5 渲染事件；成员五把审计卷挂进容器并在 E2E 中断言审计行（§9.1 第 10 项）。

---

### 5.5 成员五 · 集成与交付（17 人日）

**定位**：把五个模块拼成一台「能重复启动的机器」，并把实验四要的十张截图、三张配置表、一份报告产出来。除本模块外，还接管原成员三留下的 **Redis/数据容器运维** 与 **权限矩阵、认证验收** 两项。

| 编号 | 任务 | 交付物 | 人日 |
|---|---|---|---:|
| S5-01 | 容器架构文档：架构图、镜像清单、端口表、卷表、环境变量表、启动顺序、网络临时方案说明 | `docs/容器架构-v3.md` | 2 |
| S5-02 | 编排脚本：`start.ps1`/`start.sh`（顺序启动 + 健康等待 + bucket/建库校验）、`stop.ps1`、`status.ps1`、`logs.ps1`；每条 `docker run` 显式可见 | `deploy/run/*`、`deploy/env/*.env.example` | 3 |
| S5-03 | 持久化与备份：`backup.ps1`（mysqldump + Chroma 卷 tar + `mc mirror` + uploads 打包）、`restore.ps1`、`verify-persistence.ps1`（删容器→重建→计数比对） | `deploy/run/backup.ps1` 等 | 3 |
| S5-04 | E2E：`scripts/e2e_container.py`（health→登录→上传→轮询→检索→问答 SSE→断言引用→查 MySQL 行→查 MinIO 对象→查 NPC 回写），输出 PASS/FAIL 表 | `scripts/e2e_container.py`、`docs/E2E报告-v3.md` | 3 |
| S5-05 | 截图与报告：10 张重点截图归档 + 说明、报告正文（本阶段）、小组分工表、下一阶段计划 | `docs/实验四-截图清单与说明.md`、报告 docx | 2 |
| S5-06 | Redis 与数据容器运维：起 Redis 容器并验证连接串；登录限流、TOTP 重放标记、会话黑名单三项配置在容器内可用；停 Redis 演练（后端 fail-open 且 `/health` 标 `degraded`）；五个数据容器的参数与卷逐一核对 | `deploy/run/start.ps1` 数据段、`docs/容器架构-v3.md` 数据层章节 | 2 |
| S5-07 | 权限矩阵与认证验收：写 `docs/权限矩阵-v3.md`（角色 × 操作表 + 401/403 语义）；补 `test_permissions.py` 用例与 `AUTH_MODE=off` 降级说明；归档截图 09（ldapsearch + 绑定页 + `/me` + 403） | `docs/权限矩阵-v3.md`、`tests/v3/test_permissions.py` | 2 |

**关键实现要求**

1. 脚本必须**幂等**：重复执行 `start.ps1` 不报「容器名已存在」（先 `docker rm -f` 或先 `docker ps -q -f name=` 判断）。
2. 健康等待用轮询 + 超时（默认 120s），超时打印「哪个容器没起来 + `docker logs --tail 50`」，不允许静默失败。
3. 备份产物带日期目录：`backup/2026-12-30/mysql.sql`、`chroma.tgz`、`minio-uploads/`、`uploads.tgz`；`restore.ps1` 必须能指定日期恢复。
4. E2E 用 `FORCE_MOCK=1` 跑一遍（无 API Key 也能验），再用真实 LLM 跑一遍（报告用真实截图）。
5. 截图规范：每张图必须包含「命令/URL + 结果」两半，文件名 `NN-主题.png`，与报告章节号对应；原始图存 `exp4/screenshots/`。
6. 报告写作对齐模板：实验目的与要求（可引用模板原文）、实验过程及内容（按 §9.3 映射）、实验结果展示（图 + 一句话说明）、实验结论（含未达标项，如第二阶段「混合检索相对提升 10% 未达标」的诚实表述）、小组分工与下一阶段计划。
7. 权限矩阵是**唯一口径**：前端隐藏按钮只是体验，判定以 401/403 为准；矩阵表要能直接对应到路由依赖代码行。

**验收标准**

- [ ] 空机器（仅装 Docker）上 `deploy/run/start.ps1` 一条命令起全栈，`http://localhost:8080` 可登录并问答。
- [ ] 删除全部容器（不删卷）后重跑 `start.ps1`，文档数/向量数/会话数不变。
- [ ] `backup.ps1` → 删卷 → `restore.ps1` → 计数一致（截图三张：备份前、清空后、恢复后）。
- [ ] `scripts/e2e_container.py` 全绿，输出表格贴进 `docs/E2E报告-v3.md`。
- [ ] 权限矩阵 12 条用例全部有对应 401/403 证据；`AUTH_MODE=off` 下 E2E 仍全绿。
- [ ] 10 张截图齐全且每张有说明；报告 docx 与模板章节一一对应。

**依赖与协作**：所有成员在 D+2 前提交自己那部分的「端口/卷/环境变量」行，成员五汇总；任何人的新变量不写进 `deploy/env/*.env.example` 视为未完成。S5-07 与成员二的口径必须一致（同一份矩阵，两边不各写一套）。

---

## 6. 排期与里程碑

### 6.1 工作量平衡

| 成员 | 净人日 | 峰值周 | 风险点 | 缓冲用法 |
|---|---:|---|---|---|
| 成员一 | 13 | W2（登录+角色 5 天） | 等 auth 契约冻结 | 先用 mock 事件做 NPC 面板 |
| 成员二 | 18 | W1–W2（认证 6 天 + 迁移 4 天） | **关键路径**：认证与数据层同人 | 缓冲优先给 S2-02、S2-06 |
| 成员三 | 13 | W2（服务拆分 6 天） | Chroma 版本不匹配 | 缓冲给 S3-02 |
| 成员四 | 16 | W2–W3（SKILL/NPC 8 天 + MCP 审计 2 天） | 依赖检索服务与后端事件 | 缓冲给 S4-05 |
| 成员五 | 17 | W1（环境）+ W3（E2E+截图 5 天） | 联调阻塞全组 | 全程做「清道夫」 |
| 合计 | 77 | — | — | 13 人日缓冲（约 15%） |

> 与成员三在组时的原口径相比：成员二的负担从 14 人日升到 18（多了认证服务端），成员五从 13 升到 17（多了 Redis 运维与权限验收）。**成员二的认证服务端（S2-06～S2-08）必须在 W1 内出第一版**，否则成员一的登录页、成员五的权限验收、E2E 的登录步骤全部串行阻塞。

### 6.2 三周排期

| 成员 | 第 1 周 12/15–12/19 | 第 2 周 12/22–12/26 | 第 3 周 12/29–01/02 |
|---|---|---|---|
| 一 | S1-01、S1-02 | S1-03、S1-04 | S1-05、联调修复 |
| 二 | S2-01、S2-02（表结构）、S2-06（LDAP） | S2-07、S2-08、S2-03、S2-04 | S2-05、镜像瘦身、认证回归 |
| 三 | S3-01（骨架）、S3-02（调研） | S3-02（完成）、S3-03、S3-04 | S3-05、S3-06 |
| 四 | S4-01、S4-02 | S4-03、S4-04 | S4-05、S4-06、MCP 审计（S4-07） |
| 五 | Docker 环境、五个数据容器、S5-01、S5-02、S5-06 | S5-03、S5-07、G2 联调 | S5-04、S5-05、报告 |

### 6.3 里程碑门禁

| 门禁 | 日期 | 通过条件（缺一不可） | 卡住时的降级 |
|---|---|---|---|
| **G0 环境** | 12/16 | Docker 可用；5 个数据容器全部 `Up`；8 个基础镜像可拉取 | 换国内镜像源；LDAP 换 `osixia/openldap` 备选 tag |
| **G1 单镜像** | 12/17 | backend 镜像内跑通 `/health` + 一次 mock 问答（SQLite 模式） | 先不接 MySQL |
| **G2 数据层** | 12/22 | 三容器闭环（上传→检索→回答）跑在容器里；MySQL/MinIO/Chroma 已接入 | MinIO 未就绪时用 bind 挂载兜底（`/ingest` 的 `path` 分支） |
| **G3 安全与技能** | 12/25 | LDAP+TOTP 登录成功（成员二+一）；SKILL 事件出现；MCP 审计落卷（成员四） | `AUTH_MODE=off` 演示 + 认证截图用单容器复现 |
| **G4 闭环与持久化** | 12/30 | NPC 回写 + 前端徽标；删容器重建数据在；备份恢复通过 | NPC 先只做 1 个人设 |
| **G5 交付** | 01/02 | E2E 全绿、10 张截图、报告初稿、分工表 | 截图用「分步手工命令」补拍 |

### 6.4 若截止提前到 12/26（两周压缩方案）

| 保留（不可砍） | 砍掉/降级 | 人日 |
|---|---|---|
| 3 镜像；MySQL+MinIO+Chroma 三容器；TOTP+LDAP（可只 1 个角色）；SKILL 1 个样例；NPC 1 个人设 + 回写；删容器验证；备份恢复（手打命令，不写脚本） | Redis 只起容器不做业务接入；BGE 胖镜像；NPC 多角色；MCP 审计的 `container/pid` 字段；E2E 脚本改为手工清单 | 约 55 |

---

## 7. 接口契约（v3.0 · 在 v2.0 之上只增不改）

> 基线是 `docs/接口规范-v2.md`（契约 `2.0`，第二阶段由成员二交付，**已实现且有回归测试**）。
> 本节只写**增量**：v2.0 已冻结的路径、字段、错误体一个字都不改，也不在本文重述一遍（重述就会漂移）。
> 三条铁律：新增字段一律可选且默认值等于旧行为；新增事件名旧前端可忽略；路径写进本节即冻结，改动只能升契约版本号。

### 7.1 版本、头与通用约定

| 项 | 约定 | 为什么这么定 |
|---|---|---|
| `contract_version` | `3.0`；出现在 `start` 事件与 `/health.contract_version` | 鉴权从“无”变“必须”，对旧客户端是行为级破坏，只能升主版本 |
| `min_client_version` | `2.1` | 前端至少要会调 `/api/auth/*` 与 401 跳转，低于它的客户端连不上线上 |
| 认证头 | `Authorization: Bearer <access_token>`，JWT/HS256，有效期 8h | 无状态、可跨容器共享，不引入 session 存储 |
| `X-User-Id` | **仅** `AUTH_MODE=off` 时生效，值视为 `demo-user` | v2.0 的 30+ 条用例、全部文档/会话接口都靠它，硬切会让回归全红 |
| 错误体 | 沿用 v2.0 §7 `{"error":{"code","message"}}`；新码追加进同一张表 | 前端已按这个结构写了拦截器，另开一套等于让成员一重写 |
| 时间 | 沿用 ISO8601 带时区；新增耗时字段统一 `*_ms` | 与 `latency_ms` 一致 |
| 未知字段 | 服务端 `extra="ignore"`；客户端忽略未知事件名 | 双向前向兼容，任一侧先上线不会互相卡住 |

**过渡期策略（必须写进 README 与启动日志）**

| 模式 | 行为 | 用途 |
|---|---|---|
| `AUTH_MODE=off` | 与 v2.0 完全一致，忽略 Bearer | 回归用例、本地调试；`pytest` 全绿必须在这个模式 |
| `AUTH_MODE=ldap` | 除 `/health`、`/api/auth/login`、`/api/auth/login/totp` 外全部要求 Bearer | 演示与验收；缺 token 一律 401 `AUTH_REQUIRED` |

### 7.2 环境变量总表（新增 14 项，其余沿用 `backend/.env.example`）

| 变量 | 示例 / 默认 | 必填 | 说明 |
|---|---|---|---|
| `AUTH_MODE` | `off` / `ldap` | 是 | `off` 时沿用 `X-User-Id`，`ldap` 时强制 Bearer |
| `JWT_SECRET` | 32 字节随机串 | 是 | 漏配直接启动失败，不允许用默认值兜底 |
| `ACCESS_TOKEN_TTL_MIN` | `480` | 否 | 8 小时；演示环境可调到 30 分钟 |
| `LDAP_URL` | `ldaps://ldap.example.com:636` | 是 | 生产必须 `ldaps`，明文 389 只在容器网络内允许 |
| `LDAP_BASE_DN` | `ou=people,dc=example,dc=com` | 是 | 用户搜索基点 |
| `LDAP_BIND_TEMPLATE` | `uid={username},{base_dn}` | 是 | 服务账号绑定时使用；`{username}` 必须做 `\` 转义 |
| `LDAP_TIMEOUT` | `3` | 否 | 秒；超时按“LDAP 不可用”处理，不阻塞登录流程 30 秒 |
| `LDAP_ADMIN_GROUP` | `cn=rag-admins,ou=groups,...` | 否 | 命中即 `role=admin` |
| `LDAP_ROLE_MAP` | `{"cn=rag-kb-admin,...":"kb_admin"}` | 否 | 其余角色映射；未命中回落 `employee` |
| `TOTP_ISSUER` | `RAG-Platform` | 否 | 认证器里显示的名称 |
| `TOTP_WINDOW` | `1` | 否 | 允许前后 1 个 30s 窗口 |
| `TOTP_MAX_FAILS` | `5` | 否 | 连续失败次数，超过锁 `TOTP_LOCK_MIN` |
| `TOTP_LOCK_MIN` | `15` | 否 | 锁定时长（分钟） |
| `RETRIEVAL_SERVICE_URL` | `http://host.docker.internal:8100` | 是（容器内） | 检索服务地址；本阶段走宿主端口（决策 D-2），下一阶段改 `http://retrieval:8000`；未配置时回落进程内检索 |
| `RETRIEVAL_SERVICE_TOKEN` | 32 字节随机串 | 是 | 服务间共享密钥，走 `X-Retrieval-Token` |
| `NPC_ENABLED` | `true` | 否 | 关掉后 `/api/chat` 不收 `npc_id`、不发 `npc` 事件 |

> 与现有 `.env.example` 的两处口径修正：`FORCE_MOCK` 只认 `true/false`（写 `1` 会被 pydantic 当成字符串真值，但启动日志会歧义）；`MCP_FALLBACK_LOCAL` 默认值由 `1` 改为显式 `0`，静默回退会让“MCP 失败”在验收时看不出来——本阶段要求失败必须可见（见 §7.6）。

### 7.3 C1 认证 API（`/api/auth/*`，新增）

**为什么两段式**：LDAP 校验密码与 TOTP 校验动态码是两次独立的外部调用，把密码和动态码塞进一个请求会带来三个问题——密码错和动态码错分不清、`{username, code}` 形态给用户名枚举留了口子、动态码在网络里多停留一次就多一次被重放的机会。所以拆成两步，中间用一次性 `password_token` 串起来。

```text
POST /api/auth/login        (username, password)
   ├─ LDAP 通过且已绑定 TOTP → 200 {next:"totp", password_token}
   ├─ LDAP 通过但未绑定     → 200 {next:"enroll", password_token, otpauth_url}
   └─ AUTH_MODE=off        → 200 {next:"done", access_token, user}
POST /api/auth/login/totp   (password_token, code)  → 200 {next:"done", access_token, user}
```

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| POST | `/api/auth/login` | 否 | 第一步；密码错误也返回 200 + `next:"denied"`，避免用状态码区分（见错误码表） |
| POST | `/api/auth/login/totp` | `password_token` | 第二步；`password_token` 一次性、5 分钟、绑定 ip+ua |
| POST | `/api/auth/totp/enroll` | Bearer | 未绑定用户取密钥（首次登录已下发，此接口用于换手机重绑） |
| POST | `/api/auth/totp/activate` | Bearer | 提交首个 6 位码完成绑定，返回 `recovery_codes`（10 个，一次性） |
| GET | `/api/auth/me` | Bearer | 返回 `user`（同下），前端刷新页面时用它恢复身份 |
| POST | `/api/auth/logout` | Bearer | 把 `jti` 写入黑名单（Redis，TTL=剩余有效期） |
| PATCH | `/api/auth/password` | Bearer | LDAP 改密，成功后强制重新登录（旧 token 全部失效） |

`user` 对象（各处返回同构）：

```json
{"user_id": "u_1024", "username": "zhangsan", "display_name": "张三",
 "role": "employee", "department": "hr", "groups": ["cn=rag-users,..."],
 "totp_enabled": true}
```

**两步登录示例**

```http
POST /api/auth/login
{"username": "zhangsan", "password": "********"}
```
```json
{"next": "totp", "password_token": "tkt_9f2c...", "expires_in": 300}
```

```http
POST /api/auth/login/totp
{"password_token": "tkt_9f2c...", "code": "123456"}
```
```json
{"next": "done", "access_token": "eyJhbGciOi...", "expires_in": 28800,
 "user": {"user_id": "u_1024", "username": "zhangsan", "role": "employee", "department": "hr"}}
```

**JWT claims**（固定这几个，前端不要自行解析）

```json
{"sub": "u_1024", "username": "zhangsan", "role": "employee", "dept": "hr",
 "jti": "9f2c...", "iat": 1790000000, "exp": 1790028800, "iss": "rag-platform", "ver": "3.0"}
```

**角色映射**（LDAP `memberOf` → 平台角色，自上而下首个命中生效）

| LDAP 组 | 平台角色 | 权限 |
|---|---|---|
| `LDAP_ADMIN_GROUP` | `admin` | 全部接口 + 用户与部门管理 |
| `cn=rag-kb-admin,...` | `kb_admin` | 文档增删改、全部门可见 |
| `cn=rag-editor,...` | `editor` | 上传/重索引本部门文档 |
| 其余已认证 | `employee` | 问答、读本部门与 `public` 文档 |
| `off` 模式 | `admin` | 演示用，页面不出现登录 |

**错误码（追加进 v2.0 §7 那张表，不另开一套）**

| HTTP | code | 触发 | 前端动作 |
|---:|---|---|---|
| 401 | `AUTH_REQUIRED` | 缺 Bearer | 清 token → 跳登录 |
| 401 | `AUTH_BAD_CREDENTIALS` | 用户名或密码错 | 停留在登录页，提示“用户名或密码错误” |
| 401 | `AUTH_TOTP_REQUIRED` | 第一步通过但未带动态码 | 切到动态码步骤 |
| 401 | `AUTH_TOTP_INVALID` | 动态码错 | 清空输入框，提示剩余尝试次数 |
| 401 | `AUTH_TOTP_REPLAY` | 同一动态码二次使用 | 提示“验证码已使用”，强制刷新二维码 |
| 401 | `AUTH_TOKEN_EXPIRED` | JWT 过期 | 静默刷新失败后跳登录 |
| 403 | `AUTH_FORBIDDEN` | 角色不够（如 employee 删文档） | toast 提示，不跳转 |
| 429 | `AUTH_LOCKED` | 连续失败超限 | 提示解锁时间，禁用提交按钮 |
| 503 | `AUTH_LDAP_UNAVAILABLE` | LDAP 连不上 | 提示“认证服务暂不可用，请联系管理员”，**不回退到本地账号** |

### 7.4 C2 文档与任务（增量：3 处，其余沿用 v2.0 §2/§3）

路径、成功码、去重语义、`/api/documents/{doc_id}/{content,file,reindex}`、`GET /api/jobs/{job_id}` 的状态机**全部沿用 v2.0**，本阶段只加三件事：

1. **鉴权**：全部文档/任务接口要求 Bearer（`AUTH_MODE=off` 时按 `X-User-Id`）。
2. **部门可见性**：上传时新增可选表单字段 `department`（默认取当前用户 `dept`）；非 `admin/kb_admin` 只能看到本部门与 `department="public"` 的文档。
3. **删除清向量**：`DELETE /api/documents/{doc_id}` 在软删元数据、删原文件后，额外调用检索服务的 `delete_by_doc`；失败时任务置 `failed`、`error.code="VECTOR_DELETE_FAILED"`，但元数据**保持已删**（用户视角文档已消失，后台可重试）。

| 变更点 | 契约 | 兼容性 |
|---|---|---|
| `department` 字段 | 出现在上传响应与列表项里，`string(≤32)`，缺省 `"public"` | 新增可选字段，旧前端忽略即可 |
| 列表过滤 | `GET /api/documents?kb_id=&status=&q=&department=&limit=&offset=`；`department` 不传按角色默认范围 | 旧请求不带该参数，行为等价于 v2.0 全量（`off` 模式）与“本部门+public”（`ldap` 模式） |
| 越权语义 | 跨部门读/删一律 `404 DOC_NOT_FOUND`，**不要**用 403 | 403 会泄露“这个 doc_id 存在”，是可枚举漏洞 |

### 7.5 C3 SSE 事件扩展（`/api/chat`，v3.0）

**帧格式不变**，只增 `skill`、`npc` 两个事件名，`done` 只加可选字段。事件顺序在 v2.0 的基础上插入两处：

```text
start
  → (memory)?            # v2.0 已有
  → (skill)?             # 新增：命中 SKILL 时，必须在第一个 tool_call 之前
  → (tool_call → tool_result)*
  → (citation)?
  → token*
  → (npc)?               # 新增：回写完成后、done 之前
  → (error, fatal=false)*
  → done
```

| # | 事件 | 次数 | 规则 |
|---:|---|---|---|
| 1 | `start` | 1 | 永远第一帧，`contract_version:"3.0"` |
| 2 | `memory` | 0–1 | 沿用 v2.0 |
| 3 | `skill` | 0–1 | **在第一个 `tool_call` 之前**：SKILL 决定的是“这轮要不要检索、注入哪些片段”，属于决策阶段，放在工具之后就没有意义了 |
| 4 | `tool_call` / `tool_result` | 0–n | 成对，`tool_call` 先 |
| 5 | `citation` | 0–1 | 沿用 v2.0：必须在第一个 `token` 之前 |
| 6 | `token` | 1–n | `{delta}` 增量文本 |
| 7 | `npc` | 0–1 | 回写落库成功后才发；失败不发事件、只记日志（不回滚回答） |
| 8 | `error` | 0–n | `fatal:true` 后不再有 `token`/`done` |
| 9 | `done` | 1 | 永远最后一帧 |

**新增事件载荷**

```json
event: skill
data: {"type":"skill","name":"annual-leave","title":"年假计算","score":0.82,
       "tokens":220,"truncated":false,"source":"skills/annual-leave/SKILL.md"}
```
```json
event: npc
data: {"type":"npc","npc_id":"finance","npc_name":"财务小助手","writeback_id":123,
       "resolved":true,"ticket_no":null,"latency_ms":0}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `skill.name` / `skill.title` | string | 目录名与 `SKILL.md` 里的 title |
| `skill.score` | 0–1 | 匹配分；`<0.35` 不发事件（低于阈值按“没命中”处理，避免噪声） |
| `skill.tokens` | int | 注入的 token 估算，用于前端展示“节省了多少” |
| `skill.truncated` | bool | 超预算被截断时为 `true`，前端加“内容已截断”角标 |
| `npc.writeback_id` | int | `npc_interactions.id`，失败为 `null` 且此时整条事件不发 |
| `npc.resolved` | bool | 是否已解决问题；`false` 才会产生缺口对象 |
| `npc.ticket_no` | string \| null | 自动开工单时带出，未开工单为 `null` |

**请求体新增字段**

```json
{"question": "那病假呢？", "session_id": "s_01J...", "top_k": 5,
 "npc_id": "finance", "skill_auto": true}
```

| 字段 | 默认 | 说明 |
|---|---|---|
| `npc_id` | 不传 | 传了才走 NPC 人设与回写；未知 `npc_id` 返回 400 `NPC_NOT_FOUND` |
| `skill_auto` | `true` | 置 `false` 可跳过 SKILL 匹配（对比实验与排障用） |

**`done` 新增可选字段**：`skill_used`（string \| null）、`npc_id`（string \| null）、`tokens_saved`（int，未命中为 0）。旧客户端忽略即可。

### 7.6 C4 SKILL 工具与 MCP 暴露（新增 2 个工具）

现有工具已注册四个：`kb_search`、`kb_get_document`（`namespace="kb"`）、`ticket_create`、`ticket_query`（`namespace="ticket"`），统一走 `tools/registry_v2.py`。本阶段只加两个，**不改任何已有工具签名**：

| 工具 | namespace | 入参 | 返回 `data` |
|---|---|---|---|
| `skill_list` | `skill` | `{"query": "年假", "top_k": 3}` | `{"skills":[{"name","title","score","tags"}]}` |
| `skill_load` | `skill` | `{"name": "annual-leave", "max_tokens": 4000}` | `{"name","title","content","tokens","truncated"}` |

**统一信封**（`execute_tool_v2` 已实现，照抄以免实现时翻代码）：

```json
{"ok": true, "tool": "skill_load", "data": {...}, "latency_ms": 12, "trace_id": "9f2c1a3b4c5d"}
{"ok": false, "tool": "skill_load", "error": {"code": "SKILL_NOT_FOUND", "message": "..."},
 "latency_ms": 3, "trace_id": "9f2c1a3b4c5d"}
```

- **永不抛异常**，参数校验失败返回 `TOOL_ARG_INVALID`，未知工具 `UNKNOWN_TOOL`；
- 文件名不合法（`../`、绝对路径、非 `SKILL.md`）一律 `SKILL_NOT_FOUND`，不做路径归一化尝试；
- 单文件超 `max_tokens` 时按段落截断并置 `truncated:true`，不报错。

**MCP 暴露**：`get_mcp_tools_v2()` 会自动把新工具带出去，`mcp_server` 不用改；`skill_load` 同时注册为 MCP 资源 `skill://{name}`，返回 `SKILL.md` 原文。审计沿用 `tools/audit.py` 的 9 个字段（`ts/trace_id/user_id/session_id/tool/args_hash/ok/latency_ms/error_code`）写入 `data/audit/mcp.jsonl`，本阶段只要求**落卷**；按天轮转列为可选增强（改 `TOOL_AUDIT_PATH` 为目录即可，字段不变）。

### 7.7 C5 检索服务 HTTP（`rag-retrieval`，仅容器网络）

| 项 | 约定 |
|---|---|
| 监听 | 容器内 `0.0.0.0:8100`，宿主发布 `8100:8100`（与 §2.3 端口表一致，`docker port` 可查、截图友好）；服务间走宿主端口，下一阶段收回到 `rag-net` |
| 鉴权 | `X-Retrieval-Token: <RETRIEVAL_SERVICE_TOKEN>`，缺失/不符 401 |
| 超时 | 后端调它 10s 超时、重试 2 次；仍失败回退进程内检索，`/health.retrieval="degraded"` |

`POST /search`

```json
{"query": "年假几天", "top_k": 5, "mode": "hybrid", "kb_id": "default",
 "filters": {"department": ["hr", "public"], "doc_ids": null}}
```
```json
{"hits": [{"chunk_id": "doc_01J::v1::c0003", "doc_id": "doc_01J", "doc_name": "员工手册.md",
           "chunk_index": 3, "score": 0.83, "source_path": "data/uploads/doc_01J/original.md",
           "start_line": 42, "end_line": 48, "page_no": null,
           "locator": {"type": "line", "start_line": 42, "end_line": 48}, "text": "..."}],
 "total": 5, "mode": "hybrid", "took_ms": 87}
```

`hits` 元素与 v2.0 §4 的 `CitationRef` 同构（多一个 `chunk_index` 之外的字段都不加），后端拿到即可直接放进 `citation` 事件，不做二次映射。`mode ∈ hybrid|vector|keyword`。

`POST /ingest`（供后端入库链路调用）

```json
{"doc_id": "doc_01J", "kb_id": "default", "department": "hr",
 "source_path": "data/uploads/doc_01J/original.md", "mime": "text/markdown"}
→ 202 {"job_id": "job_01J", "stage": "queued"}
```

`stage ∈ queued|parsing|chunking|embedding|indexing|ready|failed`，与 v2.0 §3 状态机逐字一致。`POST /delete_by_doc` 幂等，文档不存在也返回 200。

`GET /health`（供 `start.ps1` 等待）：`{"status":"ok","contract_version":"3.0","chroma":"1.5.9","collections":1,"embedding":"hash-256"}`；Chroma 连不上时 `status:"degraded"`、`chroma:"unavailable"`，进程仍返回 200。

### 7.8 C6 NPC 回写与缺口（新增）

`personas.yaml`（成员四维护，挂载进后端容器只读）：

```yaml
- id: finance
  name: 财务小助手
  department: finance
  greeting: "你好，我是财务小助手，报销/发票/预算问题都可以问我。"
  system_prompt: "你只回答财务相关问题……"
  skill_tags: [reimburse, invoice, budget]
  fallback: "这个问题我拿不准，帮你转人工好吗？"
```

| 表 | 关键字段 |
|---|---|
| `npc_interactions` | `id, npc_id, session_id, user_id, question, answer, refs_json, resolved(bool), skill_used, ticket_no, created_at` |
| `npc_gaps` | `id, npc_id, question, reason(no_hit|low_score|no_skill|explicit_feedback), hit_count, created_at` |

回写时机：`done` 之前同步写一行 `npc_interactions`；`resolved=false` 时同事务再写一行 `npc_gaps`。写失败只记日志，不影响回答（`npc` 事件因此不发）。

### 7.9 C7 数据迁移（SQLite → MySQL）

现有 `data/app.db` 已有 9 张表（`schema_meta/documents/document_versions/ingest_jobs/sessions/messages/preferences/session_memories/memory_settings`，`schema_version=5`），迁移时**表名与字段名不改**，只换引擎与类型：

| SQLite | MySQL | 备注 |
|---|---|---|
| `TEXT` 主键（`doc_01J...`） | `VARCHAR(64)` | 统一字符集 `utf8mb4_0900_ai_ci` |
| 时间字符串 | `DATETIME(3)`，写入用 UTC | 展示层再转 `+08:00` |
| `deleted_at` 软删 | 保留 `DATETIME(3) NULL` | 部分唯一索引改 `UNIQUE(kb_id, sha256, deleted_at)`？**不行**——MySQL 唯一索引里 NULL 可重复，改为 `(kb_id, sha256, alive TINYINT)` 生成列 |
| JSON 文本列 | `JSON` 类型 | `refs_json`、`groups` 等 |

新增 5 张：`users`、`auth_events`、`skill_loads`、`npc_interactions`、`npc_gaps`。`schema_meta.schema_version` → `6`，启动时按版本迁移，**缺表拒绝启动**（不要自动建表掩盖问题）。

### 7.10 C8 前端接入要点（成员一，增量）

| 项 | 约定 |
|---|---|
| token 存储 | `sessionStorage["rag.token"]`（关标签页即失效，演示够用；不要用 localStorage 长期驻留） |
| 统一入口 | `src/api/http.js` 包装 `fetch`：自动加 `Authorization`，401 清 token 跳 `/login`，403 只 toast |
| 身份恢复 | 刷新页面先 `GET /api/auth/me`，失败再跳登录（不要直接信本地 token 的 exp） |
| SSE | 必须用 `fetch` + `ReadableStream`，**不能用 `EventSource`**（v2.0 §7.1 已说明，带不上 header） |
| 新事件 | `skill` 渲染成徽标（命中技能名 + 节省 token），`npc` 渲染成右侧气泡 + “已记录”角标 |
| 角色显隐 | `admin`：用户与部门管理；`kb_admin`：文档全量；`editor`：上传/重索引；`employee`：只读 |
| PDF 预览 | 沿用 `GET /api/documents/{doc_id}/file`，`inline` 打开，失败回退正文抽屉 |

### 7.11 `GET /health` v3.0（增量）

字段只增不改：v2.0 的 `status/contract_version/min_client_version/kb_loaded/llm_reachable/mode/database/vector_store/mcp/documents` 全部保留，追加 `auth` 与 `retrieval`。

```json
{"status": "degraded", "contract_version": "3.0", "min_client_version": "2.1",
 "kb_loaded": true, "llm_reachable": true, "mode": "real",
 "database": "ok", "vector_store": "chroma", "mcp": "stdio",
 "documents": {"total": 12, "ready": 10, "processing": 1, "failed": 1},
 "auth": {"mode": "ldap", "ldap": "ok", "locked_users": 0},
 "retrieval": "ok"}
```

`status` 规则：`database != ok` → `down`；`auth.ldap=down` 或 `retrieval=degraded` → `degraded`；其余 `ok`。**进程活着就返回 200**，由 `status` 表达健康度——否则 `deploy/run/start.ps1` 的等待循环会把“LDAP 暂时连不上”误判成“服务没起来”，直接放弃启动。

### 7.12 冻结与联调顺序

| 时间 | 动作 | 参与 |
|---|---|---|
| D+1 | 本契约过一遍，成员一/二/三/四签“字段够用” | 全员 |
| D+2 | 冻结 C1（认证）、C4（SKILL 工具）、C5（检索服务）：接口先跑空壳 | 二、三、四 |
| D+3 | 冻结 C3（SSE 扩展）：`skill`/`npc` 事件模拟推送，前端接上 | 一、四、五 |
| D+4 | 冻结 C2（文档增量）与 C6（NPC 回写）：只准改实现不准改字段 | 二、四 |
| D+5 | 全员按 §9.2 十张截图跑一遍，契约不符当场记缺陷 | 五 |

> 冻结后任何字段变更必须走“契约版本号 +1”，并在变更记录里写明影响面；口头约定不算数。

## 8. 数据迁移与持久化验证

### 8.1 SQLite → MySQL（成员二主责）

```bash
# 1) 备份
powershell -File deploy/run/backup.ps1 -Only sqlite
# 2) 建库建表（容器首次启动自动执行，也可手动）
docker exec -i rag-mysql mysql -urag -p"$MYSQL_PASSWORD" rag < deploy/mysql/init/01_schema.sql
# 3) 干跑 + 正式迁移 + 校验
python scripts/migrate_sqlite_to_mysql.py --dry-run
python scripts/migrate_sqlite_to_mysql.py --commit
python scripts/migrate_sqlite_to_mysql.py --verify   # 逐表计数对比
```

校验口径：`documents/document_versions/ingest_jobs/sessions/messages/preferences/session_memories/memory_settings` 行数完全一致；随机抽 3 条 `messages` 比对 `content` 与 `created_at`（UTC 一致）；`documents.sha256` 抽样一致。

### 8.2 uploads → MinIO（成员二）

- 迁移：遍历 `data/uploads/{doc_id}/original.*`，`put_object("rag-uploads", f"{doc_id}/{version}/{filename}")`，把 `documents.storage_key` 写回。
- 校验：`mc ls -r local/rag-uploads | wc -l` 与 `SELECT COUNT(*) FROM document_versions` 一致；随机下载 2 个文件比对 sha256。
- 降级：`STORAGE_BACKEND=local` 时仍读 `data/uploads`（容器内为 bind 挂载），保证演示可回退。

### 8.3 Chroma 目录 → Server（成员三）

- 方式：**重新入库**（`POST /reindex` 或 `scripts/repopulate_chroma.py`），不搬目录；理由见 S4「关键实现要求 6」。
- 校验：`/stats` 的 `vectors` 与迁移前 `data/chroma` 的 collection count 一致（第二阶段记录为 287）；30 题评测 Recall@5 不下降。

### 8.4 删除容器重建验证（成员五，报告核心截图）

```powershell
# 记录基线
docker exec rag-mysql mysql -N -e "SELECT COUNT(*) FROM documents" -urag -p... rag      # 例：128
docker exec rag-mysql mysql -N -e "SELECT COUNT(*) FROM messages"  -urag -p... rag      # 例：2044
curl -s localhost:8100/stats                                                            # 例：{"vectors":287}

# 删除全部应用容器与数据容器（保留卷）
docker rm -f rag-frontend rag-backend rag-retrieval rag-mysql rag-redis rag-minio rag-chroma rag-ldap

# 按卷重建
powershell -File deploy/run/start.ps1

# 复核
# 期望：128 / 2044 / 287 完全一致；会话历史与引用仍可打开
```

对照实验（写进报告）：额外起一个**不挂卷**的 MySQL 容器写入一行，`docker rm -f` 后重建，数据消失——用来证明「持久化取决于卷，不取决于容器」。

### 8.5 备份与恢复（成员五）

```powershell
# 备份
docker exec rag-mysql sh -c 'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --routines --triggers rag' > backup/2026-12-30/mysql.sql
docker run --rm -v rag-chroma-data:/src:ro -v ${PWD}/backup/2026-12-30:/out alpine tar -czf /out/chroma.tgz -C /src .
docker run --rm --network host -v ${PWD}/backup/2026-12-30:/out --entrypoint sh minio/mc -c "mc alias set l http://localhost:9000 $MINIO_AK $MINIO_SK && mc mirror --overwrite l/rag-uploads /out/minio-uploads"
Compress-Archive -Path data/uploads -DestinationPath backup/2026-12-30/uploads.zip

# 恢复（先停应用容器，避免半写）
docker rm -f rag-backend rag-retrieval
docker exec -i rag-mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" rag' < backup/2026-12-30/mysql.sql
docker run --rm -v rag-chroma-data:/dst -v ${PWD}/backup/2026-12-30:/in alpine sh -c "rm -rf /dst/* && tar -xzf /in/chroma.tgz -C /dst"
```

恢复后必须重跑 §8.4 的三项计数，并打开一条历史会话确认引用可点。

### 8.6 回滚

`DB_BACKEND=sqlite` + `STORAGE_BACKEND=local` + `RETRIEVAL_BACKEND=local` + `AUTH_MODE=off` 起一个「旧模式」后端容器，数据指向 bind 挂载的 `data/`，用于对比演示与紧急降级。迁移期间**不删除** `data/app.db`，直到 G5 验收通过。

---

## 9. 验收、截图与报告映射

### 9.1 端到端验收 12 项（`scripts/e2e_container.py` 覆盖）

| # | 验收项 | 判据 |
|---:|---|---|
| 1 | 镜像可构建 | 3 个 `docker build` 成功，无 root 用户 |
| 2 | 镜像大小 | 前端 <60MB、后端 <500MB、检索 <600MB（实测回填） |
| 3 | 容器健康 | `docker ps` 8 个 `healthy` |
| 4 | 数据层可查 | `SHOW TABLES` 13 张；MinIO 列出 bucket；`/stats` 有向量 |
| 5 | 登录 | LDAP 用户 + TOTP 通过，`/api/auth/me` 返回角色 |
| 6 | 越权 | employee 上传 → 403；未登录聊天 → 401 |
| 7 | 上传入库 | 状态 `queued→succeeded`，向量数 +N |
| 8 | 检索回答 | 命中上传文档，引用 `doc_name/page` 正确 |
| 9 | SKILL | SSE `skill` 事件 + `skill_loads` 行 |
| 10 | MCP | `data/audit/mcp.jsonl` 新行 + `docker logs` 摘要行 |
| 11 | NPC | `npc_interactions` 行；未解决时工单 + gap JSON |
| 12 | 持久化/备份 | 删容器重建计数一致；备份→清空→恢复计数一致 |

### 9.2 重点截图清单（10 张，按报告顺序）

| 编号 | 截图内容 | 关键命令/URL | 负责人 | 计划日 |
|---|---|---|---|---|
| 01 | 镜像构建与分层 | `docker build ...` 输出 + `docker history --no-trunc rag-backend:1.0 \| head -20` | 二 | 12/17 |
| 02 | 镜像大小对比 | `docker images` + 三镜像 size 表 | 五 | 12/18 |
| 03 | 容器运行与隔离 | `docker ps` 全表 + `docker exec rag-backend id`（非 root）+ `docker inspect` 挂载 | 五 | 12/19 |
| 04 | 卷与持久化对比 | 删容器前后 `COUNT(*)` 两张图 + 无卷容器丢数据对照 | 五 | 12/30 |
| 05 | 容器内表结构与读写 | `docker exec rag-mysql mysql -e "SHOW TABLES; SELECT ..."` | 二 | 12/22 |
| 06 | MCP 调用日志 | `docker logs rag-backend \| grep tool` + `tail data/audit/mcp.jsonl` | 四 | 12/25 |
| 07 | SKILL 加载 | SSE 原始 `event: skill` + 日志 `skill=annual-leave score=` | 四 | 12/26 |
| 08 | NPC 回写 | `SELECT * FROM npc_interactions` + MinIO gap JSON + SSE `event: npc` | 四 | 12/30 |
| 09 | TOTP/LDAP | `ldapsearch` 结果 + 二维码页 + `/api/auth/me` + 403 页 | 二/五 | 12/25 |
| 10 | 完整闭环 + 架构表 | 浏览器「上传→进度→提问→引用」全屏 + 端口/卷映射表 | 一/五 | 01/02 |

补充截图（报告可选）：`docker logs` 里的启动自检、`/health` 分段状态、备份恢复三连图、`docker volume ls`。

### 9.3 报告章节映射（对应模板表格）

| 模板位置 | 内容来源 | 负责人 |
|---|---|---|
| 实验目的与要求 | 模板原文 + 本项目对应点（3 条） | 五 |
| 实验过程及内容 · 一、小组分工 | §0.3 + §0.4（本周任务卡） | 五 |
| 实验过程及内容 · 二、容器基础与镜像构建 | §2.2、§2.3、截图 01–03 | 二/五 |
| 实验过程及内容 · 三、数据持久化与数据层容器化 | §2.4、§8.1–8.5、截图 04–05 | 二/五 |
| 实验过程及内容 · 四、TOTP+LDAP 权限控制 | §5.2、§7.3、截图 09 | 二/一 |
| 实验过程及内容 · 五、SKILL 加载与 MCP 工具 | §5.4、§7.6、截图 06–07 | 四 |
| 实验过程及内容 · 六、NPC 答疑模拟与回写 | §5.4、§7.8、截图 08 | 四/一 |
| 实验过程及内容 · 七、检索服务拆分与分别打包 | §5.3、§7.7 | 三 |
| 实验结果展示 | 10 张截图 + 每张一句说明 + `/health` 与 E2E 表 | 五 |
| 实验结论 | 达标项 / 未达标项（诚实写）/ 踩坑与改进 | 五 |
| 下一阶段计划 | §11 | 五 |

---

## 10. 风险与应对

| # | 风险 | 概率 | 影响 | 应对 | 兜底 |
|---:|---|---|---|---|---|
| 1 | Docker 未安装 / WSL2 不可用 / 镜像拉取失败 | 中 | 全组阻塞 | D0 装好并拉通 5 个基础镜像；配置国内镜像加速 | 用「已有镜像 + 单容器」完成最小演示，其余用命令截图 |
| 2 | MySQL 方言迁移踩坑（生成列/唯一索引/时间） | 高 | 2 天 | 先迁移 3 张核心表跑通，再迁记忆表；`--verify` 逐表 | 保留 SQLite 模式演示，MySQL 侧只演示建表与读写 |
| 3 | Chroma server 与 client 版本不匹配 | 中 | 1 天 | 镜像 tag 与 `pip show chromadb` 一致；`/health` 版本校验 | 退回 persistent 模式 + 卷挂载 `data/chroma` |
| 4 | LDAP 镜像配置复杂（osixia 初始化慢、TLS 告警） | 中 | 1 天 | 用明文 389 + 固定 baseDN；LDIF 预置 | `AUTH_MODE=totp` 单因子演示，报告注明 LDAP 已联调 |
| 5 | TOTP 与容器时钟偏差 | 低 | 0.5 天 | 统一 UTC、`valid_window=1`、启动打印时间 | 演示前手动校准 |
| 6 | 检索服务拆分引入回归（引用丢失/分页错） | 中 | 2 天 | 先双跑（local/http 各跑 30 题对比）再切换 | `RETRIEVAL_BACKEND=local` 一键回退 |
| 7 | 前端镜像内 nginx 反代到 `host.docker.internal` 在 Linux 失效 | 低 | 0.5 天 | 启动脚本加 `--add-host=host.docker.internal:host-gateway` | 改用宿主 IP 环境变量 |
| 8 | 时间不足（三周压到两周） | 中 | 全组 | 按 §6.4 砍范围，保 3 镜像 + 3 数据容器 + 认证 + 1 SKILL + 1 NPC | 报告如实写「部分能力延后到阶段四」 |
| 9 | 密钥误入镜像/仓库 | 低 | 严重 | `.dockerignore` 排除 `.env*`；`docker history` 检查；提交前 grep | 轮换密钥并重建镜像 |
| 10 | 截图返工（缺命令或结果） | 中 | 1 天 | 按 §9.2 表格逐张拍，拍完立即写说明 | 手工补拍分步命令 |

---

## 11. 下一阶段（实验五）计划要点

1. **编排升级**：`docker-compose.yml` + 自定义 `rag-net`，服务名直连（`mysql:3306`），去掉 `host.docker.internal` 与宿主端口暴露。
2. **可观测**：cAdvisor + Prometheus + Grafana（容器 CPU/内存/重启次数），backend 暴露 `/metrics`；日志集中（Loki 或 `docker logs --since` 聚合报告）。
3. **镜像与安全**：镜像瘦身到 distroless/非 root 双保险、镜像签名与 SBOM、密钥改 Docker secret / 外部注入；HTTPS 终止。
4. **数据层加固**：MySQL 主从或定期逻辑备份 + 恢复演练脚本化；Chroma 快照；MinIO 版本化与生命周期策略。
5. **Agent 扩展**：NPC 多角色 + 满意度评分回灌 SKILL、SKILL 版本管理与灰度、MCP 远程化（HTTP transport）与工具权限白名单。
6. **工程化**：GitHub Actions 构建三镜像并推送、E2E 进 CI、报告数据自动生成（评测脚本 ↔ 文档）。

---

## 附录 A 目录与命名约定（本阶段新增）

```
deploy/
  backend.Dockerfile  frontend.Dockerfile  retrieval.Dockerfile
  backend.dockerignore  frontend.dockerignore  retrieval.dockerignore
  env/backend.env.example  env/retrieval.env.example  env/frontend.env.example
  mysql/init/01_schema.sql  02_seed.sql
  ldap/seed.ldif
  nginx/default.conf.template
  run/start.ps1  start.sh  stop.ps1  status.ps1  logs.ps1  backup.ps1  restore.ps1  verify-persistence.ps1
auth/            __init__.py  ldap_client.py  totp.py  jwt.py  deps.py  router.py
retrieval_service/  __init__.py  app.py  jobs.py  ingest_runner.py  client.py
skills/          annual-leave/SKILL.md  expense-precheck/SKILL.md  npc-handoff/SKILL.md
npc/             personas.yaml  service.py  writeback.py  prompts_npc.py
backend/app/     object_store.py  db_mysql.py  cache.py  retrieval_client.py
scripts/         migrate_sqlite_to_mysql.py  repopulate_chroma.py  e2e_container.py
docs/            容器架构-v3.md  配置说明-v3.md  权限矩阵-v3.md  检索评测-v3.md  Agent评测-v3.md  E2E报告-v3.md
```

命名：镜像 `rag-<service>:<版本>`；容器 `rag-<service>`；卷 `rag-<service>-data`；环境变量全大写下划线；任务编号 `S<成员>-<序号>`。

## 附录 B D+0 启动检查清单（成员五逐项打勾）

- [ ] `docker version` 正常（Client + Server）；`docker info` 的 `OSType=linux`。
- [ ] `docker run --rm hello-world` 通过。
- [ ] 拉取：`mysql:8.0`、`redis:7-alpine`、`minio/minio`、`chromadb/chroma:1.5.9`、`osixia/openldap:1.5.0`、`python:3.12-slim`、`node:20-alpine`、`nginx:1.27-alpine`。
- [ ] 建卷：`docker volume create rag-mysql-data`（其余同）。
- [ ] 起 MySQL：`docker run -d --name rag-mysql -p 3306:3306 -e MYSQL_ROOT_PASSWORD=... -e MYSQL_DATABASE=rag -v rag-mysql-data:/var/lib/mysql -v ${PWD}/deploy/mysql/init:/docker-entrypoint-initdb.d:ro mysql:8.0`。
- [ ] `docker exec rag-mysql mysql -uroot -p... -e "SHOW DATABASES"` 可见 `rag`。
- [ ] 起 MinIO/Redis/Chroma/LDAP，`docker ps` 全部 Up；`/health` 各端口可访问。
- [ ] 把上述命令原样写入 `deploy/run/start.ps1`（禁止只存在于终端历史里）。

## 附录 C 报告用「小组分工」表（可直接粘贴）

| 成员 | 角色 | 本阶段主要工作 | 交付物 |
|---|---|---|---|
| 成员一 | 前端与体验 | 前端多阶段镜像与 nginx 运行时配置；登录与 TOTP 两步验证页面；按角色显隐；NPC 对话面板与 SKILL 徽标 | `deploy/frontend.Dockerfile`、`LoginView.vue`、`TotpEnrollView.vue`、`NpcPanel.vue` |
| 成员二 | 平台与数据 | 后端镜像与非 root 运行；SQLite→MySQL 表结构与迁移；MinIO 对象存储；LDAP+TOTP+JWT 认证服务端与权限依赖 | `deploy/backend.Dockerfile`、`db_mysql.py`、`object_store.py`、`auth/` |
| 成员三 | 检索服务 | 检索服务拆分为独立镜像与 HTTP 接口；Chroma Server 化与索引重建；入库链路迁移；指标复测 | `retrieval_service/`、`deploy/retrieval.Dockerfile`、`docs/检索评测-v3.md` |
| 成员四 | Agent 与 NPC | SKILL 加载与注入；NPC 人设、答疑、回写、缺口报告；MCP 审计落卷与 SKILL 的 MCP 暴露 | `agent/skills.py`、`skills/*/SKILL.md`、`npc/service.py`、`tools/audit.py` |
| 成员五 | 集成与交付 | 容器架构与端口/卷/环境变量表；`docker run` 启停与备份恢复脚本；Redis 与数据容器运维；权限矩阵与认证验收；E2E 与截图；报告统稿 | `docs/容器架构-v3.md`、`deploy/run/*`、`scripts/e2e_container.py`、`docs/权限矩阵-v3.md` |

## 附录 D 一句话主责（周会自我介绍用）

- 成员一：**「前端变成一个 45MB 的镜像，登录和 NPC 两个新界面归我。」**
- 成员二：**「后端进容器、数据进 MySQL/MinIO，再加上账号、TOTP、LDAP 的整套后端，归我。」**
- 成员三：**「检索从进程里拆出来变成独立服务，向量库搬进 Chroma 容器，归我。」**
- 成员四：**「技能怎么被加载、NPC 怎么答怎么回写，MCP 的审计怎么留痕，归我。」**
- 成员五：**「容器怎么起、数据怎么不丢、权限谁说了算、十张截图和报告长什么样，归我。」**

---

### 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v3.0-plan | 2026-12-14 | 首版：基于第二阶段合并版基线，按实验四要求拆出 F1–F6 与 6 份任务书 |
| **v3.1-plan** | 2026-12-14 | **成员三退出**：安全与工具 13 人日拆给成员二（认证服务端 6）、成员一（登录页增量 1）、成员四（MCP 审计 2 + SKILL 暴露 2）、成员五（权限矩阵与验收 2）；重排为 5 份任务书（13/18/13/16/17） |
| **v3.2-contract** | 2026-12-14 | **重写 §7**：基线改为真实项目 `docs/接口规范-v2.md`（契约 2.0），删掉此前基于旧快照写错的“上传 CRUD/任务轮询为新增”整段；§7 重排为 C1–C8 增量（认证、文档与任务三处增量、SSE 扩展、SKILL 工具与 MCP、检索服务、NPC 回写、SQLite→MySQL 迁移、前端要点）+ health 与冻结表；`contract_version` 由 2.0 升 3.0（鉴权变必选属行为级破坏），`min_client_version` 2.1 |
