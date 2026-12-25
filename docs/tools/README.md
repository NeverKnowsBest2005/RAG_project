"""Function Calling 工具模块。

给大模型定义"可以调什么工具、参数长什么样"，并负责把模型的调用请求
解析、校验、分发到具体的执行实现。

---

## 1. 对外接口

```python
from tools.function_calling import TOOLS_SCHEMA, execute_tool

# 传给模型
llm.chat(messages, tools=TOOLS_SCHEMA, tool_choice="auto")

# 模型要求调用时执行
result = execute_tool("kb_search", {"query": "年假", "top_k": 5})
```

### 成功返回

```json
{
    "ok": true,
    "tool": "kb_search",
    "data": {
        "hits": [
            {
                "chunk_id": "01-员工手册-2024版.md::c0003",
                "doc_name": "01-员工手册-2024版.md",
                "chunk_index": 3,
                "score": 0.9564,
                "text": "员工累计工作满 1 年不满 10 年的，享有带薪年假 5 个工作日；……",
                "source_path": "docs/knowledge_base/sample/01-员工手册-2024版.md",
                "start_line": 44
            }
        ],
        "hit_count": 1
    },
    "latency_ms": 7
}
```

### 失败返回

```json
{
    "ok": false,
    "tool": "kb_search",
    "error": {"code": "TOOL_ARG_INVALID", "message": "缺少必填参数 query 或 query 为空"},
    "latency_ms": 0
}
```

允许的错误码只有三个：

| code | 场景 |
|---|---|
| `UNKNOWN_TOOL` | `name` 不在注册表里 |
| `TOOL_ARG_INVALID` | `args` 不是对象 / `query` 非法 / `top_k` 越界 |
| `RETRIEVAL_ERROR` | handler 抛异常、或返回了非 dict |

---

## 2. 参数校验顺序

按 `docs/接口规范.md` §10.3，测试逐条断言：

| 步骤 | 检查 | 不通过时 |
|---|---|---|
| 1 | 工具是否已注册 | `UNKNOWN_TOOL` |
| 2 | `args` 是 dict | `TOOL_ARG_INVALID` |
| 3 | `query` 是非空字符串 | `TOOL_ARG_INVALID` |
| 4 | `query` 超过 100 字符 | **截断，不报错** |
| 5 | `top_k` 缺省 | **用默认 5，不报错** |
| 6 | `top_k` 是 1~20 的 int（bool 不算） | `TOOL_ARG_INVALID` |
| 7 | 出现未知参数 | **忽略，不报错** |

第 4/5/7 条是"宽松"，第 1/2/3/6 条是"严格"。这个区分是故意的：
模型偶尔会多传字段或把 query 写得很长，为此让整次问答失败没有意义。

---

## 3. 三条硬性约定

### 3.1 `execute_tool` 永不抛异常

Agent 在问答循环里调它。抛一个未捕获异常会让整条 SSE 流断掉，
前端表现为永久转圈 —— "常见异常给出合理提示"这条验收标准会直接挂掉。

### 3.2 `hits` 原样透传

检索模块返回的 7 个字段一个不少、不改名、不裁剪。
`source_path` / `start_line` 是"引用可追溯"能被自动验证的前提；
`ref_id` 由 Agent 的 `_CitationBook` 统一编号，**这里不许自己加**，
否则会和 Agent 的编号打架。

### 3.3 低分结果不过滤

要不要拒答由 Agent 用 `RETRIEVAL_MIN_SCORE` 判断。工具层只负责如实返回，
避免"工具层一个阈值、Agent 一个阈值"两处打架（历史上就踩过）。

---

## 4. 怎么加第二个工具

```python
from tools.registry import register_tool

def _get_employee_info(args):
    return {"name": args["employee_id"], "department": "研发部"}

register_tool(
    "get_employee_info",
    description="按工号查询员工基本信息",
    parameters={
        "properties": {"employee_id": {"type": "string", "description": "6 位工号"}},
        "required": ["employee_id"],
    },
    handler=_get_employee_info,
)
```

再调一次 `get_tools_schema()` 就包含新工具了。
`execute_tool` 的分发和异常兜底逻辑**一行都不用改**。

> 注意：`TOOLS_SCHEMA` 是模块导入时算好的常量。动态注册新工具后
> 需要重新调用 `get_tools_schema()` 拿更新后的列表。

---

## 5. 自测

工具层的单测在 `tests/test_05_tools.py`：

```bash
cd RAG_project
python -m unittest tests.test_05_tools -v
```

覆盖：Schema 结构、正常检索、五个错误分支、"永不抛异常"、字段透传不变形。

---

## 6. v2 工具层（成员三）

第二阶段在 v1 之上新增了不破坏旧接口的 v2 注册表和 MCP 后端：

```python
from tools.function_calling import get_tools_schema_v2, execute_tool_v2

schemas = get_tools_schema_v2()          # 4 个 P0 工具
result = execute_tool_v2("kb_search", {"query": "年假"})
```

- 工具：`kb_search`、`kb_get_document`、`ticket_create`、`ticket_query`
- 后端：`TOOL_BACKEND=local`（默认）或 `mcp`
- 信封：`ok / tool / data|error / latency_ms / trace_id`
- 入口：`tools/registry_v2.py`、`tools/kb_tool.py`、`tools/ticket_tools.py`
- MCP：`mcp_server/`、`tools/mcp_client.py`
- 审计：`tools/audit.py`，默认 `data/audit/mcp.jsonl`
- 详细设计、错误码、降级和测试：[docs/MCP方案.md](../docs/MCP方案.md)

v1 的 `TOOLS_SCHEMA` / `execute_tool` 保持不变，旧 Agent 和旧测试继续使用。
