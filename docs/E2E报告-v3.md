# E2E 容器验收报告（v3）

- 执行时间：2026-12-23 14:21:05
- 后端：http://127.0.0.1:8002，前端：http://127.0.0.1:8080，检索：http://127.0.0.1:8100
- AUTH_MODE：ldap，LLM：FORCE_MOCK（演示栈）
- 结论：全部通过

| # | 验收项 | 结果 | 证据/说明 |
|---|---|---|---|
| 1 | 01 服务健康（backend/retrieval/frontend） | PASS | backend=ok cache={'backend': 'redis', 'status': 'ok', 'detail': 'redis://host.docker.internal:6379/0'} retrieval=ok frontend=200 |
| 2 | 02 MySQL 持久化表与种子数据 | PASS | 14 张表，users=3，documents=2 |
| 3 | 03 Redis 可用且 backend health 报告 redis | PASS | redis PING=PONG，health.cache={'backend': 'redis', 'status': 'ok', 'detail': 'redis://host.docker.internal:6379/0'} |
| 4 | 04 MinIO bucket 与对象存储可用 | PASS | buckets=2，rag-uploads 对象数=2 |
| 5 | 05 检索服务 /stats 可访问 | PASS | 入库前 vectors=10 |
| 6 | 06 LDAP 密码 + TOTP 登录与 /api/auth/me | PASS | zhangsan LDAP+TOTP 登录成功，role=employee，/me 正常 |
| 7 | 07 未认证请求被拒绝（401） | PASS | 未带 Bearer 访问 /api/documents -> 401 |
| 8 | 08 角色权限：employee 上传 403 | PASS | employee 上传 -> 403 AUTH_FORBIDDEN |
| 9 | 09 文档上传（editor） | PASS | editor(lisi) 上传 e2e-年假-259c7612.md -> 202, doc_id=doc_944DAD7F84 |
| 10 | 10 异步入库轮询至 ready | PASS | status=ready，chunk_count=5 |
| 11 | 11 检索服务命中上传文档（hits 字段） | PASS | top_k=5，命中 e2e-年假-259c7612.md，score=0.507117，模式=hybrid |
| 12 | 12 Chroma 向量数增加 | PASS | vectors=15（入库前 10），chroma=1.5.9 |
| 13 | 13 MinIO 已保存上传对象 | PASS | rag-uploads 对象数=3，命中对象=doc_944DAD7F84/original.md |
| 14 | 14 QA SSE：skill / citation / npc 事件与 done | PASS | 事件=start,memory,skill,tool_call,tool_result,citation,token,npc,done；skill=年假计算；npc=HR 小助手 writeback_id=3；refs=5 |
| 15 | 15 MySQL：skill_loads 与 npc_interactions 回写 | PASS | skill_loads=1 条，npc_interactions id=3 resolved=1 ticket_no=None |
| 16 | 16 审计日志 mcp.jsonl 新增记录 | PASS | mcp.jsonl 新增 1 行，最后一条 tool=kb_search container=rag-backend，docker logs 含 tool_audit |
| 17 | 17 MySQL：认证/消息留痕 | PASS | auth_events=16，messages=6 |
| 18 | 18 全部 8 个容器 docker ps 为 healthy | PASS | 8/8 容器 healthy（含健康检查） |
| 19 | 19 镜像大小达标（前端<60/后端<500/检索<600MB） | PASS | rag-frontend:3.0=29.9MB(<60)；rag-backend:3.0=419.4MB(<500)；rag-retrieval:1.0=469.9MB(<600) |

## 补充说明（2026-12-23 成员五收尾）

- 本表是 14:21 首次 LDAP 模式 E2E 运行的原始结果（当时 documents=2、vectors=10、auth_events=16）；原始输出保存在 `docs/验收证据-v3/e2e-ldap-19of19.txt`。
- 之后成员五补齐了浏览器上传→问答→引用闭环（新增 `upload-demo.md`、9 个向量），当前库为 documents=6、sessions=13、skill_loads=12、npc_interactions=7、npc_gaps=1、messages=28、auth_events=44、vectors=34。该新增不影响 19/19 的当时结论；持久化/备份实验的基准为 documents=5、vectors=25，详见 `容器架构-v3.md` §9 与 `实验四-截图清单与说明.md`。
- LLM 为 `FORCE_MOCK=true`（演示栈无真实 API Key），本报告证明接口、SSE 协议、权限、落库、审计、容器与持久化闭环，不代表真实模型问答质量。
- 同一脚本的 `AUTH_MODE=off` 降级模式运行见 `E2E报告-auth-off-v3.md`（19/19，其中 LDAP/TOTP、401、员工 403 三项按 off 语义跳过）。
- 收尾时权限专项测试 14/14 PASS、Redis fail-open 5/5 PASS、全量 pytest 335 passed / 3 skipped，证据见 `docs/验收证据-v3/`。
