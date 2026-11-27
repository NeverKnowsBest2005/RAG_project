# 知识库 / 工单 MCP 方案（成员三）

> 适用版本：第二阶段契约 v2.0  
> 代码：`tools/registry_v2.py`、`tools/kb_tool.py`、`tools/ticket_tools.py`、`services/ticket_service.py`、`mcp_server/`、`tools/mcp_client.py`、`tools/audit.py`

## 1. 目标与边界

本方案让 Agent 通过**同一套工具契约**访问知识库和工单，并同时提供两种后端：

- `local`：进程内直接调用 Python 工具，默认模式，保证旧测试和离线演示稳定；
- `mcp`：通过 stdio 启动独立的 MCP Server，用 JSON-RPC 做工具发现和调用。

P0 范围：

| 能力 | 实现 |
| --- | --- |
| 4 个 MCP 工具 | `kb_search`、`kb_get_document`、`ticket_create`、`ticket_query` |
| 1 个 MCP 资源 | `kb://documents/{doc_id}` |
| 传输 | stdio（一行一个 JSON-RPC 消息） |
| 工单存储 | SQLite mock，独立 `tickets.db` |
| 客户端能力 | 工具发现缓存、超时、一次重试、熔断、降级、审计 |
| 错误契约 | 统一信封，工具层永不抛未捕获异常 |

不在 P0 内：真实工单系统、OAuth、HTTP 公网传输、MCP 官方 SDK、向量检索。

## 2. 架构

```text
Agent v2 / ToolRouter
        │  schemas() / execute(name, args, context)
        ▼
tools.function_calling
  get_tools_schema_v2() / execute_tool_v2()
        │
        ├── TOOL_BACKEND=local ──► tools.registry_v2 ──► kb_tool / ticket_tools
        │                                                   │
        │                                                   ├─ retrieval.searcher.search
        │                                                   ├─ backend.app.db（文档元数据）
        │                                                   └─ services.ticket_service（SQLite）
        │
        └── TOOL_BACKEND=mcp ───► tools.mcp_client.MCPToolClient
                                      │ stdio JSON-RPC
                                      ▼
                                 mcp_server.server
                                   ├── tools/list → mcp_server.tools
                                   ├── tools/call → execute_tool_v2(local)
                                   └── resources/read → kb://documents/{doc_id}
```

设计要点：

1. MCP Server **不回调 HTTP 后端**，直接调用共享服务层，避免“自己调自己”。
2. 本地与 MCP 返回同一个 `ok/tool/data|error/latency_ms` 信封；Agent 不需要区分后端。
3. MCP 不可用时，`MCP_FALLBACK_LOCAL=1` 自动回退本地工具；业务错误（如 `TICKET_NOT_FOUND`）不降级，原样返回。

## 3. 工具契约

### 3.1 `kb_search`

输入：

```json
{
  "query": "年假有几天",
  "top_k": 5,
  "kb_id": "default",
  "filters": {"doc_name": "员工手册", "min_score": 0.1},
  "mode": "hybrid"
}
```

输出 `data`：

```json
{
  "query": "年假有几天",
  "top_k": 5,
  "kb_id": "default",
  "mode": "keyword:fallback",
  "hits": [
    {
      "chunk_id": "01-员工手册-2024版.md::c0003",
      "doc_id": "doc-...",
      "doc_name": "01-员工手册-2024版.md",
      "chunk_index": 3,
      "score": 0.91,
      "text": "员工累计工作满 1 年不满 10 年的……",
      "source_path": "knowledge_base/sample/01-员工手册-2024版.md",
      "start_line": 44,
      "end_line": 46,
      "page_no": null,
      "locator": {"type": "line", "start_line": 44, "end_line": 46},
      "kb_id": "default"
    }
  ],
  "hit_count": 1,
  "elapsed_ms": 7
}
```

说明：

- 成员四提供 `retrieval.searcher.search_v2` 时优先调用；当前没有该函数，自动回退 v1 `search`，`mode` 会标记为 `keyword:fallback`。
- `filters` 支持 `doc_name`、`mime`、`source_path`、`min_score`；`filters` 是对象，不允许未知字段。
- `mode` 允许 `hybrid / keyword / vector`；`vector` 在未接入向量库时同样回退。

### 3.2 `kb_get_document`

输入：

```json
{"doc_id": "doc-...", "start_line": 1, "end_line": 40, "max_chars": 12000}
```

也支持引用定位别名：

```json
{"doc_id": "doc-...", "around_line": 45, "page": 1}
```

输出：文档元数据 + 选中 chunks + `chunk_count/total_chunks/truncated`。  
错误：文档不存在 `DOC_NOT_FOUND`；未 ready `DOC_NOT_READY`；chunk 文件缺失时返回空 chunks，不伪造正文。

### 3.3 `ticket_create`

输入：

```json
{
  "title": "打印机卡纸",
  "description": "三楼东侧打印机持续卡纸",
  "category": "it",
  "priority": "high",
  "request_id": "sess-1-turn-3-ticket_create",
  "requester_id": "u_demo"
}
```

输出：`ticket` + `deduped`。  
`request_id` 幂等窗口 10 分钟；同一 user 的同一 `request_id` 重复调用返回同一张工单。  
`requester_id` 只是 MCP 兼容字段，**必须与 context.user_id 一致**，否则 `TOOL_ARG_INVALID`；真正的归属以服务端身份为准。

### 3.4 `ticket_query`

输入：`ticket_id?`、`status?`、`limit?`、`requester_id?`。  
输出：`tickets[]`、`total`；单张查询时额外返回 `ticket`。  
工单只能被创建者查询；跨用户返回 `TICKET_NOT_FOUND`，不泄露是否存在。

## 4. MCP 资源

`kb://documents/{doc_id}` 返回：

```json
{
  "contents": [
    {
      "uri": "kb://documents/doc-...",
      "mimeType": "application/json",
      "text": "{\"document\": {...}, \"chunks\": [...]}"
    }
  ]
}
```

`resources/list` 只列出 ready 文档；`resources/templates/list` 返回 URI 模板。

## 5. 启动与切换

### 5.1 本地模式（默认）

```bash
# 仓库根目录
export TOOL_BACKEND=local        # PowerShell: $env:TOOL_BACKEND="local"
python -m pytest tests/v2 -q
```

### 5.2 MCP 模式

```bash
export TOOL_BACKEND=mcp
export MCP_FALLBACK_LOCAL=1
export MCP_TIMEOUT=8
python -m mcp_server.server      # 手工调试入口；正常由 client 自动拉起
```

客户端默认命令：

```text
python -m mcp_server.server
```

可用 `MCP_SERVER_COMMAND` 覆盖，例如：

```bash
export MCP_SERVER_COMMAND="C:\path\to\python.exe -m mcp_server.server"
```

### 5.3 配置项

| 环境变量 | 默认 | 说明 |
| --- | --- | --- |
| `TOOL_BACKEND` | `local` | `local` / `mcp` |
| `MCP_FALLBACK_LOCAL` | `1` | MCP 不可用时回退本地；`0` 则返回 `MCP_UNAVAILABLE` |
| `MCP_TIMEOUT` | `8` | 单次 JSON-RPC 超时秒数 |
| `MCP_SERVER_COMMAND` | `python -m mcp_server.server` | 自定义 server 命令 |
| `TICKET_DB_PATH` | `data/tickets.db` | 工单 SQLite 路径 |
| `TOOL_AUDIT_PATH` | `data/audit/mcp.jsonl` | 审计 JSONL 路径 |

## 6. 错误与降级

错误信封：

```json
{
  "ok": false,
  "tool": "ticket_query",
  "error": {"code": "TICKET_NOT_FOUND", "message": "工单不存在：TKT-..."},
  "latency_ms": 3,
  "trace_id": "..."
}
```

| 错误码 | 场景 | 是否回退本地 |
| --- | --- | --- |
| `TOOL_ARG_INVALID` | 参数缺失/类型错误/未知字段 | 否 |
| `UNKNOWN_TOOL` | 未注册工具 | 否 |
| `TICKET_NOT_FOUND` | 工单不存在或不属于当前用户 | 否 |
| `DOC_NOT_FOUND` / `DOC_NOT_READY` | 文档不存在/未完成入库 | 否 |
| `KB_UNAVAILABLE` / `TICKET_UNAVAILABLE` | 本地服务异常 | 否 |
| `TOOL_TIMEOUT` | 本地 handler 超时 | 否 |
| `MCP_TIMEOUT` | MCP 响应超时 | 是（默认） |
| `MCP_UNAVAILABLE` | server 未启动/进程退出/连接断开 | 是（默认） |
| `MCP_TOOL_ERROR` | MCP 返回无法解析的工具错误 | 是（默认） |

**重要**：MCP 返回的业务错误（例如 `TICKET_NOT_FOUND`）不会被当作“MCP 不可用”而回退本地，避免掩盖真实错误。

## 7. 审计与隐私

每次 `execute_tool_v2` 调用写一行 JSONL：

```json
{
  "ts": "2026-11-27T21:00:00+0800",
  "trace_id": "8f3c...",
  "user_id": "u_demo",
  "session_id": "sess-1",
  "tool": "ticket_create",
  "args_hash": "…32 位 sha256…",
  "ok": true,
  "latency_ms": 12,
  "error_code": null
}
```

- 只记录参数哈希，不写 `query`、工单标题/描述等正文；
- 默认路径 `data/audit/mcp.jsonl`，可用 `TOOL_AUDIT_PATH` 覆盖；
- `trace_id` 同时进入工具信封，便于从 Agent 日志反查；
- 审计写入失败只记日志，不影响工具结果。

## 8. 测试

```bash
# 工具 + MCP（52 条，包含 Agent provider 集成）
python -m pytest tests/v2 -q

# 只跑成员三
python -m pytest tests/v2/test_tools.py tests/v2/test_mcp.py -q

# 不依赖 pytest 的零插件路径
python -m unittest tests.v2.test_tools tests.v2.test_mcp -q
```

覆盖：

- schema/命名空间/未知字段/缺参/越界；
- handler 异常与超时信封；
- 审计不含正文；
- `kb_search` v2 字段、`kb_get_document` ready/未 ready/不存在；
- 工单幂等、跨用户隔离、非法优先级；
- MCP stdio `initialize/tools/list/tools/call/resources/read`；
- MCP 不可用回退本地；MCP 业务错误不回退；
- `DefaultToolProvider` 直接消费 v2 注册表。

## 9. 已知限制与后续

1. **检索质量受 embedding 限制**：`kb_search` 已接成员四 `search_v2`/Chroma，默认 `hash-256` 向量；真正语义检索需切换 BGE/OpenAI provider。
2. **工单是 SQLite mock**：没有审批流、通知、附件；真实系统对接需要新的 `TicketBackend`。
3. **stdio 无鉴权**：进程边界即信任边界；HTTP 传输（P1）必须加 Bearer Token，token 只从环境变量读取。
4. **MCP 协议手写**：只实现 2024-11-05 的核心方法，未做完整规范一致性认证；接第三方 client 前需做兼容性测试。
5. **工具发现缓存 60 秒**：server 工具变更后需重启或 `list_tools(force=True)`。
6. **单进程熔断**：熔断状态在客户端进程内，多进程部署各自独立。

## 10. 故障排查

| 现象 | 检查 |
| --- | --- |
| `MCP_UNAVAILABLE` | `python -m mcp_server.server` 能否启动；`MCP_SERVER_COMMAND` 路径；stderr |
| `MCP_TIMEOUT` | 调大 `MCP_TIMEOUT`；检查 server 是否卡在工具执行 |
| `TOOL_ARG_INVALID` | 看 `error.message` 的字段名；确认没有多传未知字段 |
| `DOC_NOT_READY` | 等成员二入库任务 ready；查 `/api/jobs/{job_id}` |
| 工单重复 | 确认两次调用传了同一个 `request_id`，且在同一 user 下 |
| 审计为空 | `TOOL_AUDIT_PATH` 是否可写；工具是否真的执行到 registry |
