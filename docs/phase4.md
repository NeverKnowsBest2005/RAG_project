# 第四阶段运行与验收

## 模型选择

默认由问答和工单服务只读挂载 `backend/.env`。首次部署请从 `backend/.env.example` 复制，设置 `LLM_PROVIDER=deepseek`、`DEEPSEEK_API_KEY` 和 `FORCE_MOCK=false`。使用供应商密钥时留空 `LLM_API_KEY`，它有更高优先级。留空 `LLM_BASE_URL` 和 `LLM_MODEL` 时默认使用 DeepSeek 官方接口和 `deepseek-flash`。修改后运行 `docker compose --env-file .env.phase4 restart backend issues`。

云端模式会将问题、相关上下文和检索片段发送给供应商，并可能产生费用。只使用获准外发的资料。日常问候直接回答，企业问题由模型调用检索工具。下方实测数据属于原本地模式。

需要本地推理时运行 `powershell -File deploy/phase4/start.ps1 -LocalModel`。该选项加载 `compose.local.yaml`，切换到 Qwen 并开启优先检索。再次运行不带此参数的启动脚本即可恢复云端模式。模型切换为手动操作，云端模式下本地模型容器仍可待命。

在仓库根目录使用 PowerShell 和 Docker Desktop 的 Linux 容器。项目名为 rag4，使用单独的命名卷。当前机器已有三个应用镜像，实际部署复用了它们，并以只读挂载加载更新的代码和文档。

```powershell
# 当前机器重启或恢复
powershell -File deploy/phase4/start.ps1
# 新环境首次构建并导入公开样例
powershell -File deploy/phase4/start.ps1 -Build -Seed
# 验收会新增演示会话、工单，并覆盖结果 JSON，宿主机需安装 httpx
python deploy/phase4/verify.py
docker compose --env-file .env.phase4 ps
docker compose --env-file .env.phase4 logs --tail 30 backend retrieval issues
docker compose --env-file .env.phase4 stop
```

首次启动会生成 .env.phase4 和 .env.portainer，请将它们与数据卷一起妥善保存。模型初始化从 Ollama 模型仓库获取约 398 MB 的 Qwen2.5 0.5B GGUF，校验 SHA-256 后写入 models 卷。推理由 llama.cpp 在本机 CPU 上执行。不要对已有业务库随意使用 -Seed，它会写入 default 库。

## 访问与隔离

- [问答](http://127.0.0.1:8080/) 通过 Nginx 转发至 FastAPI。web 网络包含前端、后端、Issue 网关。services 内部网络连接后端、Issue 网关、检索与模型。
- data 为内部网络，仅后端、检索、MySQL、MinIO、ChromaDB 加入。数据库、对象存储、向量库和模型均无宿主机发布端口。MySQL 保存业务数据，MinIO 保存上传对象。MCP 工单沿用项目 SQLite，位于 state 卷。
- [Portainer](https://127.0.0.1:9443/) 使用单独的 management 网络和自签名证书。账号 admin，初始密码在根目录 .env.portainer。实测 primary 环境在线，能列出全部 9 个服务容器。Docker socket 赋予它宿主机容器管理权限，切勿对外开放。
- 本配置仅用于本机公开测试数据，AUTH_MODE=off，使用统一演示身份。外部 GitHub 监听器独立运行，见下节。

## GitHub Issues

Windows 宿主机上的监听器每 60 秒查询一次 [RAG_project 的公开 Issues](https://github.com/NeverKnowsBest2005/RAG_project/issues)，无需开放入站端口。仅处理 NeverKnowsBest2005 在打开的 Issue 标题、正文或评论中写入的 `@机器人`。示例为 `@机器人 年假申请须提前几个工作日？`。跳过 PR、其他用户和机器人自己的回复。每条 Issue 正文或评论最多触发一次，追问请新增评论。

监听器使用本机 Git Credential Manager 已登录的仓库所有者身份，或进程环境变量 RAG_GITHUB_TOKEN。凭据不传入容器。GitHub 评论显示为所有者发布。问题会进入本机工单系统，模型可能产生费用。公开回复只摘录与 main 分支公开样例文件及行号核对一致的内容，不直接发布模型自由生成的文本。未命中则提示补充信息。

在项目根目录执行。启动命令会开启公开回写，仅限已获授权的账号使用。

```powershell
# 只读检查
python deploy/phase4/github_bridge.py
# 启动后台监听，机器重启或重新登录后需再次执行
powershell -NoProfile -ExecutionPolicy Bypass -File deploy/phase4/github.ps1
# 查看轮询记录
Get-Content data/github-bridge/bridge.log -Tail 10
# 停止监听
powershell -NoProfile -ExecutionPolicy Bypass -File deploy/phase4/github.ps1 -Stop
```

首次扫描最近一天有更新的开放 Issue，后续从上次成功时间往前两分钟扫描。请保留 data/github-bridge 下的去重记录。停止 Compose 前应同时停止监听器。

## Issue 与 MCP

打开 [Issue 接口](http://127.0.0.1:8200/docs) 的 POST /issues，在请求体中填写下例。也可以直接在 PowerShell 中执行。

```powershell
$body = @{body = '@机器人 年假申请须提前几个工作日'} | ConvertTo-Json
$r = Invoke-RestMethod http://127.0.0.1:8200/issues -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body))
$r.reply
Invoke-RestMethod "http://127.0.0.1:8200/issues/$($r.ticket.ticket_id)"
```

网关通过 stdio 启动仓库的 MCP Server，完成初始化并调用 ticket_create、kb_search 和 ticket_query。只有该入口收到包含 @机器人 的新 Issue 才会触发回答。回复写入 resolution，状态留在 in_progress 供人工复核。低于 0.35 的结果不作为回答依据。模型不可用时返回标明来源的摘录。询问“知识库接入规范”时直接返回[规范正文](skills/kb-onboarding/SKILL.md)，避免模型改写流程。

## 实测记录

更新后，`-Seed` 通过文档上传接口导入有效样例，按文件内容去重。原文存入 MinIO，MySQL 记录文档和任务，检索服务建立索引。旧引用通过样例文件的 SHA-256 匹配公开文档，仅用于读取。以下为迁移前的历史测试数据。

[逐题结果](phase4-results.json) 记录了答案、引用行号、分块、分数、排名和耗时。7 份有效样例生成 287 个向量，跳过 1 份废止手册。使用 hash-256 和混合检索。样例通过检索服务直接入库，未经过前端上传。查看远程索引请以检索服务 /stats 为准，后端 /health 的 vector_store 描述本地备用实现。

| 测试问题 | 首条命中文档 | 回答 | HTTP 总耗时 |
| --- | --- | --- | ---: |
| 年假申请须提前几个工作日 | HR-001 | 5 个工作日 | 734 ms |
| 财务审核通过后几个工作日内到账 | FIN-003 | 5 个工作日内 | 542 ms |
| 每日四个节点共计打卡几次 | HR-002 | 4 次 | 304 ms |

三次非流式请求均从 8080 入口发送，Top-1 为 3/3，平均 527 ms。另测 SSE，依次收到 tool_call、tool_result、citation、token、done。Issue 年假问题检索耗时 147 ms，总耗时 561 ms，回读工单与回复一致。无关的火星问题转人工，普通工单未触发回复。以上为本机单轮功能检查，不能代表并发性能或整体准确率。

小模型可能跳过工具选择。Compose 设置 RAG_RETRIEVE_FIRST=1，让允许使用 kb_search 的知识问答先执行检索，再以前三个分块生成简答。该模式缩短了生成上下文，复杂多轮问题建议核对引用。
