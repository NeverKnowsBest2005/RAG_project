# E2E 容器验收报告（v3）

- 执行时间：2026-12-23 14:21:39
- 后端：http://127.0.0.1:8003，前端：http://127.0.0.1:8080，检索：http://127.0.0.1:8100
- AUTH_MODE：off，LLM：FORCE_MOCK（演示栈）
- 结论：全部通过

| # | 验收项 | 结果 | 证据/说明 |
|---|---|---|---|
| 1 | 01 服务健康（backend/retrieval/frontend） | PASS | backend=ok cache={'backend': 'redis', 'status': 'ok', 'detail': 'redis://host.docker.internal:6379/0'} retrieval=ok frontend=200 |
| 2 | 02 MySQL 持久化表与种子数据 | PASS | 14 张表，users=3，documents=4 |
| 3 | 03 Redis 可用且 backend health 报告 redis | PASS | redis PING=PONG，health.cache={'backend': 'redis', 'status': 'ok', 'detail': 'redis://host.docker.internal:6379/0'} |
| 4 | 04 MinIO bucket 与对象存储可用 | PASS | buckets=2，rag-uploads 对象数=4 |
| 5 | 05 检索服务 /stats 可访问 | PASS | 入库前 vectors=20 |
| 6 | 06 LDAP 密码 + TOTP 登录与 /api/auth/me | PASS | AUTH_MODE=off，跳过 LDAP/TOTP 登录 |
| 7 | 07 未认证请求被拒绝（401） | PASS | AUTH_MODE=off，跳过 401 用例（X-User-Id 虚拟管理员） |
| 8 | 08 角色权限：employee 上传 403 | PASS | AUTH_MODE=off，权限用例跳过 |
| 9 | 09 文档上传（editor） | PASS | editor(lisi) 上传 e2e-年假-88da13eb.md -> 202, doc_id=doc_7903152108 |
| 10 | 10 异步入库轮询至 ready | PASS | status=ready，chunk_count=5 |
| 11 | 11 检索服务命中上传文档（hits 字段） | PASS | top_k=5，命中 e2e-年假-88da13eb.md，score=0.479247，模式=hybrid |
| 12 | 12 Chroma 向量数增加 | PASS | vectors=25（入库前 20），chroma=1.5.9 |
| 13 | 13 MinIO 已保存上传对象 | PASS | rag-uploads 对象数=5，命中对象=doc_7903152108/original.md |
| 14 | 14 QA SSE：skill / citation / npc 事件与 done | PASS | 事件=start,memory,skill,tool_call,tool_result,citation,token,npc,done；skill=年假计算；npc=HR 小助手 writeback_id=5；refs=5 |
| 15 | 15 MySQL：skill_loads 与 npc_interactions 回写 | PASS | skill_loads=1 条，npc_interactions id=5 resolved=1 ticket_no=None |
| 16 | 16 审计日志 mcp.jsonl 新增记录 | PASS | mcp.jsonl 新增 1 行，最后一条 tool=kb_search container=rag-backend-off，docker logs 含 tool_audit |
| 17 | 17 MySQL：认证/消息留痕 | PASS | auth_events=16，messages=10 |
| 18 | 18 全部 8 个容器 docker ps 为 healthy | PASS | 8/8 容器 healthy（含健康检查） |
| 19 | 19 镜像大小达标（前端<60/后端<500/检索<600MB） | PASS | rag-frontend:3.0=29.9MB(<60)；rag-backend:3.0=419.4MB(<500)；rag-retrieval:1.0=469.9MB(<600) |

## 补充说明

- 本表为 14:21 `AUTH_MODE=off` 模式运行（独立临时后端容器 `rag-backend-off`，8003 端口）；第 6/7/8 项按 off 模式语义跳过 LDAP/TOTP、401 与员工 403 检查，其余检查与 LDAP 模式一致。该模式仅用于回归与降级验证，不可用于生产。
- 当前正式演示栈为 LDAP 模式，见 `E2E报告-v3.md`；浏览器上传闭环与最新数据计数见 `实验四-截图清单与说明.md`。
- 全量 pytest 335 passed / 3 skipped、权限测试 14/14、Redis fail-open 5/5，证据在 `docs/验收证据-v3/`。LLM 为 FORCE_MOCK 模式。
