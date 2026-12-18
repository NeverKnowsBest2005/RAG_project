# MCP 方案（成员四增量）

> 对应计划：S4-07 MCP 审计落卷、S4-08 SKILL 的 MCP 暴露  
> 相关文件：`tools/skill_tools.py`、`mcp_server/resources.py`、`tools/audit.py`

## 1. 暴露的工具

| 工具 | 参数 | 返回 |
| --- | --- | --- |
| `skill_list` | `query: str`, `top_k: int = 3` | `skill_list(query)` 的匹配结果或全部技能摘要 |
| `skill_load` | `name: str`, `max_tokens: int = 4000` | `name`、`title`、`content`、`tokens`、`truncated` |

统一返回 JSON：

```json
{
  "ok": true,
  "tool": "skill_load",
  "data": {
    "name": "annual-leave",
    "title": "年假计算",
    "content": "...",
    "tokens": 222,
    "truncated": false
  },
  "latency_ms": 1,
  "trace_id": "9f2c..."
}
```

失败不抛异常，统一使用：

```json
{
  "ok": false,
  "tool": "skill_load",
  "error": {"code": "SKILL_NOT_FOUND", "message": "技能不存在：missing"},
  "latency_ms": 0,
  "trace_id": "..."
}
```

错误码：`UNKNOWN_TOOL`、`TOOL_ARG_INVALID`、`SKILL_NOT_FOUND`、`SKILL_LOAD_ERROR`。

## 2. 暴露的资源

```text
skill://annual-leave
skill://expense-precheck
skill://npc-handoff
```

`list_resources()` 返回 `uri/name/description/mimeType`；  
`read_resource(uri, context)` 返回 `{"contents": [{"uri", "mimeType": "text/markdown", "text": "..."}]}`。

`skills.py` 的 `load_skill_resource(uri, loader)` 是资源读取的实际实现，工具和资源共用同一个 `SkillLoader`，避免两处规则不一致。

## 3. 与 Agent 注入的关系

两条路径同时存在：

1. **自动注入**：`run_qa_v2` 先用关键词/标签匹配，命中后把 SKILL 正文拼进 system prompt，上限 800 token，并发 `skill` 事件。
2. **显式加载**：模型也可以调用 `skill_list` / `skill_load` 工具，按需拿更长内容（上限 4000 token）。

自动注入解决“用户不知道有技能”的情况；显式加载解决“模型想确认技能规则”的情况。`skill_used` 和 `tokens_saved` 写在 `done` 里，方便前端和评测统计。

## 4. 审计

`tools/audit.py` 的 `audit_tool_call` 为每次工具调用写一行 JSONL：

```json
{"ts":"2026-12-17T02:00:00+0800","trace_id":"...","user_id":"u1","session_id":"s1",
 "tool":"kb_search","args_hash":"sha256...","ok":true,
 "latency_ms":12,"error_code":"","container":"rag-backend","pid":1234}
```

要求：

- 工具参数只落哈希，不落原文；
- 默认文件 `data/audit/mcp.jsonl`，可用 `TOOL_AUDIT_PATH` 覆盖；
- `TOOL_AUDIT_DIR` 存在时写 `mcp-YYYYMMDD.jsonl`；`TOOL_AUDIT_ROTATE=1` 时默认目录也按天轮转；
- 同时 `logger.info("tool_audit ...")`，`docker logs` 里能看到；
- `container` 取 `CONTAINER_NAME` / hostname，`pid` 取 `os.getpid()`；
- 文件写失败只记日志，不影响工具结果。

审计不需要 Agent 手动挂载，`tools/registry_v2.py` 在执行工具时统一调用。

## 5. 接入现有 MCP Server

仓库已有 `mcp_server/server.py`，它通过 `tools.function_calling` 读取 v2 注册表。  
`tools/skill_tools.py` 在模块加载时把 `skill_list` / `skill_load` 注册进去，`get_mcp_tools_v2()` 会自动带出，因此：

- `tools/list` 不需要改；
- `tools/call` 不需要改；
- `resources/list` 会额外返回 `skill://...`；
- `resources/read` 读取 `skill://...` 时返回 SKILL 正文。

`mcp_server/resources.py` 只增加了 skill 资源的解析和读取，原有 `kb://documents/{doc_id}` 保持不变。

这样本地 Agent、MCP Server、测试共用同一份技能逻辑，不需要复制代码。

## 6. 失败与降级

- SKILL 文件解析失败：`SkillLoader.reload()` 跳过该技能并记 warning，不影响其他技能。
- 技能不存在：`skill_load` 返回 `SKILL_NOT_FOUND`。
- 注入超过上限：按段落截断并标记 `truncated=true`。
- 审计写入失败：只记日志，工具结果仍返回。
- MCP 传输层不可用：由上层返回 `MCP_UNAVAILABLE`，Agent 继续使用本地工具结果。
