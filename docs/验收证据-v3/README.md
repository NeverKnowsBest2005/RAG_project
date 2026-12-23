# 验收证据 v3 说明（成员五 / 实验四）

本目录是实验四（阶段三容器化）成员五验收的原始证据归档，所有文本均来自 2026-12-23 在演示栈上的真实命令/接口输出；截图成图见 `../exp4/screenshots/`。

## 1. 文件索引

| 文件 | 对应验收项 | 生成方式 |
|---|---|---|
| `snap_01_build.txt`、`snap_01_history.txt` | 三镜像构建成功 + 后端多阶段/非 root | `docker build` / `docker history` |
| `snap_02_images.txt` | 镜像体积 | `docker images` |
| `snap_03_ps.txt`、`snap_03_runtime.txt`、`snap_03_volumes.txt` | 8 容器 healthy、运行用户、卷/挂载 | `docker ps`、`docker exec id`、`docker inspect`、`docker volume ls` |
| `before_counts.txt`、`empty_counts.txt`、`restored_counts.txt`、`novol.txt`、`persistence.log`、`restore.log`、`backup.log`、`fresh_start.log` | 持久化 / 无卷对照 / 备份→清库→恢复 | `verify-persistence.ps1`、`backup.ps1`、`restore.ps1`、mysql 对照 |
| `snap_05_data.txt` | 14 张表、当前业务计数、Chroma `/stats` | mysql CLI + retrieval `/stats` |
| `snap_06_audit.txt`、`docker_tool_logs.txt` | MCP 审计文件与容器日志 | `tail data/audit/mcp.jsonl`、`docker logs rag-backend` |
| `skill_sse.txt`、`npc_ok_sse.txt`、`npc_gap_sse.txt`、`qa_db.json`、`snap_07_skill.txt`、`snap_08_npc.txt` | SKILL/NPC SSE 与 MySQL 回写 | `/api/chat` SSE + mysql 查询 |
| `snap_09_auth.txt`、`browser_enroll.png` | LDAP、`/me`、员工 403、TOTP 绑定页 | ldapsearch/HTTP + Edge CDP |
| `browser_upload_progress.png`、`browser_upload_done.png`、`browser_upload_chat_answer_clean.png`、`browser_upload_chat_drawer.png` | 浏览器上传→处理→提问→引用 | Edge CDP（1440 视口） |
| `e2e-ldap-19of19.txt` | 容器 E2E（LDAP 模式） | `scripts/e2e_container.py` |
| `e2e-auth-off-19of19.txt` | 容器 E2E（AUTH_MODE=off） | 同脚本独立模式 |
| `permissions-14passed.txt` | 权限矩阵 14 条测试 | `pytest tests/v3/test_permissions.py -q` |
| `redis-failopen-5of5.txt` | Redis 离线降级/恢复 | `scripts/verify_redis_failopen.py` |
| `full-pytest-335passed-3skipped.txt` | 全量测试 | `pytest -q` |

## 2. 关键数值速查

- 持久化实验基准：documents=5、sessions=5、users=3、messages=10、auth_events=16、skill_loads=5、npc_interactions=5、npc_gaps=0，vectors=25。
- 恢复后：与基准逐项一致；MinIO 对象数=5，Chroma 向量=25。
- 截图 05 最终业务状态：documents=6、sessions=13、users=3、messages=28、auth_events=44、skill_loads=12、npc_interactions=7、npc_gaps=1，vectors=34（浏览器上传 `upload-demo.md` 后）。
- 安全提示：`browser_enroll.png` 中的 TOTP 二维码在截图完成后已通过轮换 lisi 密钥失效，不能用于登录；所有演示密码见 `deploy/ldap/seed.ldif`，仅限验收环境。

## 3. 复现

```powershell
$env:PYTHONUTF8='1'
powershell -File deploy/run/start.ps1 -SkipBuild -RefreshEnv
python scripts/e2e_container.py --report docs/E2E报告-v3.md
python -m pytest tests/v3/test_permissions.py -q
python scripts/verify_redis_failopen.py
powershell -File deploy/run/verify-persistence.ps1
powershell -File deploy/run/backup.ps1
# 注意：以下 restore 流程会删除容器与四个数据卷，属破坏性验收；先确认备份存在
powershell -File deploy/run/restore.ps1 -Date 2026-12-23
```

截图原始输出由成员五一次性脚本（`_tmp_make_snapshots.py`、`_tmp_render_shots.py`、`_tmp_compose_shot10.py`）生成，临时脚本不进入产品运行时，提交前清理；具体命令与 URL 见 `docs/实验四-截图清单与说明.md`。
