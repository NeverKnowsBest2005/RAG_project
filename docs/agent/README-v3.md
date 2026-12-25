# Agent v3 接口增量（成员四）

> 基于 Agent v2，只增加 SKILL、NPC 和审计，不改变原有 `run_qa_v2` 调用方式。

## 新增入口

```python
from agent.orchestrator_v2 import run_qa_v2
from npc.agent import run_npc_qa
```

普通问答继续用：

```python
run_qa_v2(
    question,
    memory_context=memory_context,
    llm=llm,
    tool_provider=tool_provider,
)
```

NPC 问答用：

```python
run_npc_qa(
    question,
    memory_context=memory_context,
    npc_id="hr",          # hr / it / finance / admin
    npc_service=service,  # 可省略
    llm=llm,
    tool_provider=tool_provider,
)
```

## 新增事件

### `skill`

在 `memory` 之后、`tool_call` 之前：

```json
{
  "type": "skill",
  "name": "annual-leave",
  "title": "年假计算",
  "score": 0.3875,
  "tokens": 222,
  "truncated": false,
  "source": "docs/skills/annual-leave/SKILL.md"
}
```

### `npc`

只在 `run_npc_qa` 中出现，位置在 `done` 之前：

```json
{
  "type": "npc",
  "npc_id": "hr",
  "npc_name": "HR 小助手",
  "writeback_id": 1,
  "resolved": true,
  "ticket_no": null,
  "latency_ms": 3
}
```

### `done` 增量

```json
{
  "skill_used": "annual-leave",
  "tokens_saved": 578,
  "npc_id": "hr"
}
```

`npc_id` 只在 NPC 问答中返回；`skill_used` 可为 `null`。

## 参数

`run_qa_v2` 新增可选参数：

- `skill_auto=True`：是否自动匹配并注入 SKILL；
- `skill_loader`：自定义 `SkillLoader`；
- `system_prompt_suffix`：附加系统提示词，NPC 人设用它；
- `tool_allowlist`：本轮允许的工具名，NPC 用它做越权限制。

审计由 `tools/registry_v2.py` 在工具调用时自动写，不需要通过 `run_qa_v2` 传参数。

## 文件

- `agent/skills.py`：SKILL 加载/匹配/注入；
- `docs/skills/*/SKILL.md`：技能正文；
- `npc/agent.py`：NPC 事件包装；
- `npc/service.py`：人设、回写、缺口；
- `tools/audit.py`：工具审计（补容器/进程字段）；
- `tools/skill_tools.py`：skill_list / skill_load 注册；
- `mcp_server/resources.py`：skill:// 资源。

## 兼容性

- 不传新参数时，行为与 v2 一致；
- 只有命中 SKILL 才多一个 `skill` 事件；
- `citation` 在命中技能时多一个可选 `skill` 字段；
- `done` 只多字段，不删旧字段；
- 旧 v2 测试 59 条保持通过（1 条因缺少可选依赖跳过）。
