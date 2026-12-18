# Agent / NPC 模块评测（成员四）

> 阶段：实验四（容器化与 Agent 扩展）  
> 范围：S4-01 ~ S4-08  
> 测试目录：`tests/v3/`

## 1. 本次交付

| 任务 | 实现 |
| --- | --- |
| SKILL 加载器 | `agent/skills.py` |
| 3 个 SKILL | `skills/annual-leave`、`skills/expense-precheck`、`skills/npc-handoff` |
| Agent 注入 | `agent/orchestrator_v2.py` 新增 `skill` 事件、`done.skill_used`、`done.tokens_saved` |
| NPC 人设 | `npc/personas.yaml`（4 个） |
| NPC 回写 | `npc/service.py`、`npc/store.py`、`npc/agent.py` |
| MCP 审计 | `tools/audit.py` 增加 `container`/`pid`/日志摘要，保持原有 `args_hash` 规则 |
| MCP 暴露 | `tools/skill_tools.py` 注册工具，`mcp_server/resources.py` 增加 `skill://` 资源 |

## 2. SKILL 匹配

匹配分三项，均可解释：

```text
keyword_hit = 命中的 keywords 比例
domain_hit  = domain 或 tag 是否命中
explicit    = 是否直接提到技能名、标题或“使用技能”
score = 0.55*keyword_hit + 0.25*domain_hit + 0.20*explicit
```

阈值 0.35。示例：

| 问题 | 选中 | 原因 |
| --- | --- | --- |
| 年假怎么算？ | annual-leave | 命中“年假”关键词与 hr 标签 |
| 报销需要哪些材料？ | expense-precheck | 命中“报销”“材料” |
| 培训报名 | 不选中 | 三项都未达到阈值 |

注入内容有 800 token 上限；超长会按段落截断，并在 `skill` 事件中标记 `truncated=true`。

## 3. NPC 流程

```text
run_npc_qa()
  → run_qa_v2(system_prompt_suffix=NPC 人设)
  → 正常 FAQ / 工具调用
  → done 前执行回写
       ├─ 写入 npc_interactions
       ├─ 未解决：写 npc_gaps + 导出 JSON + 可选创建工单
       └─ 发 npc 事件
  → done
```

4 个 NPC：HR、IT、财务、行政。人设只影响语气和回答顺序，不改变知识库事实。

NPC 还会做两件边界控制：

- 部门关键词越界时，在系统提示词里追加“先说明自己负责的范围，再建议转对应 NPC/人工”的提示；
- 把该 NPC 的 `allowed_tools` 作为 `run_qa_v2(tool_allowlist=...)` 传入，模型本轮只能看到允许的工具。

未解决时的缺口 JSON 默认写到：

```text
data/exports/npc-gaps/YYYYMMDD/gap_xxx.json
```

默认本地导出；设置 `STORAGE_BACKEND=s3`（或 `GAP_STORE_BACKEND=s3`）时改用 `npc/gap_store_s3.py`，复用平台的 boto3/MinIO 客户端。`NpcService` 的 `ticket_creator` 由成员二/三注入真实工单服务。

## 4. MCP 审计

`tools/audit.py` 的 `audit_tool_call` 在原有字段上补充：

```text
ts / trace_id / user_id / session_id / tool / args_hash
ok / latency_ms / error_code / container / pid
```

- 工具参数仍然只落 SHA256，不落原文；
- 默认写入 `data/audit/mcp.jsonl`，沿用原约定；
- 设置 `TOOL_AUDIT_DIR` 后按天写 `mcp-YYYYMMDD.jsonl`；
- 设置 `TOOL_AUDIT_ROTATE=1` 时，默认目录也按天轮转；
- 同时通过标准日志输出一行 `tool_audit ...`，可在 `docker logs` 里看到；
- `container` 取 `CONTAINER_NAME` 或 hostname，`pid` 为当前进程。

审计由 `tools/registry_v2.py` 在每次工具调用时自动触发，不需要 Agent 额外挂载。

## 5. MCP 工具与资源

`tools/skill_tools.py` 把两个工具注册进 v2 工具表：

```text
skill_list(query, top_k=3)       namespace=skill
skill_load(name, max_tokens=4000) namespace=skill
```

`get_tools_schema_v2()` / `get_mcp_tools_v2()` 会自动带出，因此现有 MCP Server 的 `tools/list` 和 `tools/call` 不需要改传输层。

`mcp_server/resources.py` 增加：

```text
skill://annual-leave
skill://expense-precheck
skill://npc-handoff
```

工具执行统一返回 `ok / tool / data or error / latency_ms / trace_id`，不抛异常。

## 6. 测试

```powershell
python -m unittest discover -s tests\v3 -t . -q
```

结果：

```text
Ran 19 tests
OK
```

覆盖：

- 3 个技能可加载，年假/报销能被匹配，无关问题不误匹配；
- 技能注入截断；
- `skill_list` / `skill_load` 工具与错误信封；
- `skill` 事件、`done.skill_used`、`done.tokens_saved`、`citation.skill`；
- 4 个 NPC 人设与部门越界判断；
- 已解决回答写回、未解决写缺口并建工单；
- SQLite NPC 存储；
- 审计 JSONL 字段、参数哈希、无原文泄漏、容器/pid；
- MCP 工具与资源读取。

回归：

```text
tests/v2             59 passed
backend/tests        99 passed, 40 skipped
```

## 7. 量化指标

评测脚本：[`scripts/eval_member4.py`](../scripts/eval_member4.py)  
原始输出：[`docs/agent-v3-eval-output.json`](agent-v3-eval-output.json)

运行：

```powershell
python scripts\eval_member4.py
```

本次结果：

| 指标 | 结果 |
|---|---:|
| SKILL 命中率（10 条样例） | 10 / 10 = 100% |
| NPC 回写成功率（10 条样例） | 10 / 10 = 100% |
| 转工单率（10 条中 3 条未解决） | 3 / 10 = 30% |
| NPC 回写平均延迟 | 0.255 ms |
| NPC 回写最大延迟 | 1.129 ms |

说明：

- SKILL 样例覆盖年假、报销、转人工和两个无关问题；无关问题没有误命中。
- NPC 样例是 7 条已解决 + 3 条未解决，未解决时调用工单创建接口。
- 延迟是 `NpcService.record` 的本地写入延迟，不包含真实模型推理和网络耗时。
- 原始输出里保留了逐条 `question / expected / actual / score / ok`。

## 8. 已知边界

- 技能匹配使用关键词/领域/显式请求规则，并叠加字符 n-gram 向量相似度分量（不依赖外部 embedding 模型）；接入真实模型后可替换为语义向量召回。
- `npc` 存储默认跟随平台 `DB_BACKEND`：`mysql` 用 MySQL，否则 SQLite；也可用 `NPC_STORE_BACKEND` 显式切换。合并后的根项目使用 schema v8，`deploy/mysql/init/01_schema.sql` 与 `scripts/migrate_sqlite_to_mysql.py` 已包含 NPC 表。本机没有 MySQL 实例，MySQL 适配未做真实联调。
- 缺口导出默认本地 JSON；设置 `STORAGE_BACKEND=s3` 或 `GAP_STORE_BACKEND=s3` 可切 S3/MinIO，复用平台 boto3 客户端和 bucket（默认 `rag-exports`）。本机没有 MinIO 实例，S3 适配未做真实联调。
- 工单默认调用 `services.ticket_service.create_ticket`；测试中会使用替身，避免污染测试数据。
- 审计已补 `container`/`pid` 和日志摘要；没有 Docker 环境，未提交容器内 `docker logs` 截图。
- 审计 `data/audit/mcp.jsonl` 的字段和日志行有单测与本地运行输出，容器卷挂载需要成员五联调。
- 前端已补 `skill`、`npc` 事件解析、NPC 选项和技能/NPC 徽标，但前端 E2E 仍需成员一在浏览器里确认。


