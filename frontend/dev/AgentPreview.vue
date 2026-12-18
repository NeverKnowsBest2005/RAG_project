
<script setup lang="ts">
import {
  ref,
  computed,
  watch,
  onBeforeUnmount
} from 'vue'

onBeforeUnmount(() => {
  executionVersion++
})

import NpcSelector from '../src/components/NpcSelector.vue'

import { previewNpcs } from './agent-fixtures'

import SkillBadge from '../src/components/SkillBadge.vue'

import AgentExecution from '../src/components/AgentExecution.vue'

import type {
  SkillStatus,
  SkillExecutionRecord,
  AgentToolRecord
} from '../src/agent/types'

import NpcWriteback from '../src/components/NpcWriteback.vue'

import type {
  NpcWritebackResult
} from '../src/agent/types'

import {
  normalizeToolCall,
  normalizeToolResult,
  upsertToolRecord,
  finalizeToolRecords,
  normalizeTicketResult
} from '../src/agent/eventAdapter'

type TicketScenario =
  | 'create'
  | 'query'
  | 'empty'
  | 'failed'
  | 'missing'
  | 'cancelled'

const ticketTools = ref<AgentToolRecord[]>([])

const writebackResult =
  ref<NpcWritebackResult | null>(null)

function previewTicket(scenario: TicketScenario) {
  if (executing.value) return

  ticketTools.value = []
  writebackResult.value = null

  const tool =
    scenario === 'query' || scenario === 'empty'
      ? 'ticket_query'
      : 'ticket_create'

  const call = {
    tool,
    call_id: 'preview-ticket-call',
    args: {}
  }

  const normalizedCall = normalizeToolCall(call)

  if (normalizedCall) {
    ticketTools.value = upsertToolRecord(
      ticketTools.value,
      normalizedCall
    )
  }

  writebackResult.value = {
    status: 'pending'
  }

  if (scenario === 'cancelled') {
    ticketTools.value = finalizeToolRecords(
      ticketTools.value,
      true
    )

    writebackResult.value = {
      status: 'cancelled',
      message: '模拟客户端停止等待'
    }

    return
  }

  const ticket = {
    ticket_id: 'DEMO-TICKET-001',
    status: '待处理',
    next_step: '请记录工单号，等待运维人员处理。'
  }

  const result: Record<string, unknown> = {
    tool,
    call_id: 'preview-ticket-call',
    ok: true,
    latency_ms: 218
  }

  if (scenario === 'create') {
    result.data = { ticket }
  }

  if (scenario === 'query') {
    result.data = {
      tickets: [
        ticket,
        {
          ticket_id: 'DEMO-TICKET-002',
          status: '已完成',
          next_step: '请确认处理结果。'
        }
      ]
    }
  }

  if (scenario === 'empty') {
    result.data = { tickets: [] }
  }

  if (scenario === 'failed') {
    result.ok = false

    result.error = {
      code: 'MCP_UNAVAILABLE',
      message: '模拟异常：MCP 服务不可用'
    }
  }

  // missing 场景故意不提供 data 字段

  const normalizedResult =
    normalizeToolResult(result)

  if (normalizedResult) {
    ticketTools.value = upsertToolRecord(
      ticketTools.value,
      normalizedResult
    )
  }

  writebackResult.value =
    normalizeTicketResult(result)

  logs.value.unshift(
    `模拟工单事件：${scenario}`
  )
}

const selectedNpcId = ref('general')

const enableNpc = ref(true)
const enableSkill = ref(true)

const locked = ref(false)
const disableTicketNpc = ref(false)
const emptyCatalog = ref(false)

const logs = ref<string[]>([])

const skillStatuses: SkillStatus[] = [
  'idle',
  'loading',
  'ready',
  'running',
  'success',
  'failed',
  'cancelled'
]

const skillRecords = ref<SkillExecutionRecord[]>([])

const toolRecords = ref<AgentToolRecord[]>([])

const showTools = ref(true)

const executing = ref(false)

let executionVersion = 0

function delay(ms: number) {
  return new Promise<void>(
    resolve => window.setTimeout(resolve, ms)
  )
}

const npcs = computed(() => {
  if (emptyCatalog.value) return []

  return previewNpcs.map(npc => ({
    ...npc,
    enabled:
      npc.id === 'ticket_assistant'
        ? !disableTicketNpc.value
        : npc.enabled
  }))
})

const selectedNpc = computed(() =>
  npcs.value.find(
    npc => npc.id === selectedNpcId.value && npc.enabled
  ) || null
)

watch(
  npcs,
  list => {
    const current = list.find(
      npc => npc.id === selectedNpcId.value && npc.enabled
    )

    if (!current) {
      selectedNpcId.value =
        list.find(npc => npc.enabled)?.id || ''
    }
  },
  { immediate: true }
)

watch(selectedNpcId, (current, previous) => {
  logs.value.unshift(
    `角色切换：${previous || '无'} → ${current || '无'}`
  )
})

function resetPreview() {
  executionVersion++

  executing.value = false

  skillRecords.value = []
  toolRecords.value = []

  showTools.value = true

  locked.value = false
  enableNpc.value = true
  enableSkill.value = true

  disableTicketNpc.value = false
  emptyCatalog.value = false

  selectedNpcId.value = 'general'

  logs.value = []

  ticketTools.value = []
  writebackResult.value = null
}

function updateSkill(
  executionId: string,
  patch: Partial<SkillExecutionRecord>
) {
  skillRecords.value = skillRecords.value.map(
    item =>
      item.executionId === executionId
        ? { ...item, ...patch }
        : item
  )
}

function updateTool(
  callId: string,
  patch: Partial<AgentToolRecord>
) {
  toolRecords.value = toolRecords.value.map(
    item =>
      item.callId === callId
        ? { ...item, ...patch }
        : item
  )
}

async function runExecution(
  shouldFail = false
) {
  if (executing.value) return

  const version = ++executionVersion

  const isCurrent = () =>
    version === executionVersion

  executing.value = true

  skillRecords.value = [
    {
      executionId: 'preview-skill-1',
      skillId: 'kb_search',
      skillName: '知识检索',
      status: 'loading',
      message: '正在模拟加载技能'
    },
    {
      executionId: 'preview-skill-2',
      skillId: 'ticket_query',
      skillName: '工单查询',
      status: 'idle'
    }
  ]

  toolRecords.value = []

  logs.value.unshift('开始模拟 Agent 执行')

  try {
    await delay(700)
    if (!isCurrent()) return

    updateSkill('preview-skill-1', {
      status: 'ready',
      message: '模拟技能加载完成'
    })

    await delay(500)
    if (!isCurrent()) return

    updateSkill('preview-skill-1', {
      status: 'running',
      message: '正在模拟检索知识库'
    })

    toolRecords.value.push({
      callId: 'preview-tool-1',
      tool: 'kb_search',
      status: 'running'
    })

    await delay(1000)
    if (!isCurrent()) return

    updateTool('preview-tool-1', {
      status: 'success',
      hitCount: 3,
      latencyMs: 126
    })

    updateSkill('preview-skill-1', {
      status: 'success',
      message: '模拟知识检索完成',
      latencyMs: 126
    })

    updateSkill('preview-skill-2', {
      status: 'loading',
      message: '正在模拟加载工单查询技能'
    })

    await delay(700)
    if (!isCurrent()) return

    updateSkill('preview-skill-2', {
      status: 'ready',
      message: '模拟技能加载完成'
    })

    await delay(500)
    if (!isCurrent()) return

    updateSkill('preview-skill-2', {
      status: 'running',
      message: '正在模拟查询工单'
    })

    toolRecords.value.push({
      callId: 'preview-tool-2',
      tool: 'ticket_query',
      status: 'running'
    })

    await delay(1200)
    if (!isCurrent()) return

    if (shouldFail) {
      updateTool('preview-tool-2', {
        status: 'failed',
        message: '模拟异常：MCP 服务暂不可用',
        latencyMs: 218
      })

      updateSkill('preview-skill-2', {
        status: 'failed',
        message: '模拟工单查询失败'
      })

      logs.value.unshift('模拟执行结束：存在失败项')
    } else {
      updateTool('preview-tool-2', {
        status: 'success',
        latencyMs: 218
      })

      updateSkill('preview-skill-2', {
        status: 'success',
        message: '模拟工单查询完成',
        latencyMs: 218
      })

      logs.value.unshift('模拟执行结束：全部成功')
    }
  } finally {
    if (isCurrent()) {
      executing.value = false
    }
  }
}

function cancelExecution() {
  if (!executing.value) return

  executionVersion++

  skillRecords.value = skillRecords.value.map(
    item => {
      if (
        item.status === 'idle' ||
        item.status === 'loading' ||
        item.status === 'ready' ||
        item.status === 'running'
      ) {
        return {
          ...item,
          status: 'cancelled',
          message: '模拟执行已取消'
        }
      }

      return item
    }
  )

  toolRecords.value = toolRecords.value.map(
    item =>
      item.status === 'running'
        ? {
            ...item,
            status: 'cancelled',
            message: '模拟工具等待已取消'
          }
        : item
  )

  executing.value = false

  logs.value.unshift('已取消模拟 Agent 执行')
}

function runAdapterTests() {
  let passed = 0

  function check(name: string, condition: boolean) {
    if (!condition) {
      throw new Error(`测试失败：${name}`)
    }

    passed++
  }

  try {
    const call = {
      call_id: 'c1',
      tool: 'ticket_create'
    }

    const result = {
      ...call,
      ok: true,
      latency_ms: 0
    }

    const running = normalizeToolCall(call)!
    const success = normalizeToolResult(result)!

    check('空事件拒绝',
      normalizeToolCall(null) === null)

    check('非法数组拒绝',
      normalizeToolResult([]) === null)

    check('缺少调用编号',
      normalizeToolCall({ tool: 'kb_search' }) === null)

    check('正常调用',
      running.status === 'running')

    check('正常成功结果',
      success.status === 'success')

    check('零耗时保留',
      success.latencyMs === 0)

    check('负数耗时过滤',
      normalizeToolResult({
        ...result,
        latency_ms: -1
      })?.latencyMs === undefined)

    check('非法成功字段',
      normalizeToolResult({
        ...result,
        ok: 'true'
      })?.status === 'unknown')

    check('失败结果',
      normalizeToolResult({
        ...result,
        ok: false
      })?.status === 'failed')

    const merged = upsertToolRecord(
      [running],
      success
    )

    check('相同调用合并',
      merged.length === 1)

    check('状态更新',
      merged[0].status === 'success')

    check('迟到调用不覆盖结果',
      upsertToolRecord(
        merged,
        running
      )[0].status === 'success')

    check('不同工具编号冲突保护',
      upsertToolRecord(
        [running],
        { ...success, tool: 'kb_search' }
      )[0].status === 'running')

    check('结果先到仍可记录',
      upsertToolRecord([], success).length === 1)

    check('流结束未确认',
      finalizeToolRecords(
        [running]
      )[0].status === 'unknown')

    check('客户端取消',
      finalizeToolRecords(
        [running],
        true
      )[0].status === 'cancelled')

    check('已完成结果不受取消影响',
      finalizeToolRecords(
        merged,
        true
      )[0].status === 'success')

    check('非工单工具忽略',
      normalizeTicketResult({
        tool: 'kb_search',
        ok: true
      }) === null)

    check('缺失工单数据',
      normalizeTicketResult(result)
        ?.status === 'unconfirmed')

    check('工单失败',
      normalizeTicketResult({
        ...result,
        ok: false
      })?.status === 'failed')

    check('工单创建成功',
      normalizeTicketResult({
        ...result,
        data: {
          ticket: {
            ticket_id: 'T-001',
            status: 'pending'
          }
        }
      })?.tickets?.[0]?.ticketId === 'T-001')

    check('工单字段不完整',
      normalizeTicketResult({
        ...result,
        data: {
          ticket_id: 'T-001'
        }
      })?.status === 'unconfirmed')

    check('工单查询为空',
      normalizeTicketResult({
        ...result,
        tool: 'ticket_query',
        data: { tickets: [] }
      })?.status === 'success')

    check('非法工单成功字段',
      normalizeTicketResult({
        ...result,
        ok: 'true'
      })?.status === 'unconfirmed')

    logs.value.unshift(
      `事件适配器测试：${passed}/24 全部通过`
    )
  } catch (error) {
    logs.value.unshift(
      `事件适配器测试失败：${String(error)}`
    )
  }
}
</script>

<template>
  <main class="preview-page">
    <header class="page-header">
      <div>
        <span class="dev-label">DEV ONLY</span>
        <h1>Agent 综合交互预览</h1>
        <p>实验四 · S1-05 · NPC 与 SKILL</p>
      </div>

      <button
        class="reset-button"
        @click="resetPreview"
      >
        重置预览
      </button>
    </header>

    <div class="notice">
      当前页面使用开发样例数据，不连接真实 Agent API，
      不执行实际工单操作。
    </div>

    <section class="controls">
      <h3>测试控制台</h3>

      <div class="control-grid">
        <label>
          <input
            v-model="enableNpc"
            type="checkbox"
          />
          ENABLE_NPC
        </label>

        <label>
          <input
            v-model="enableSkill"
            type="checkbox"
          />
          ENABLE_SKILL
        </label>

        <label>
          <input
            v-model="locked"
            type="checkbox"
          />
          模拟对话执行中
        </label>

        <label>
          <input
            v-model="disableTicketNpc"
            type="checkbox"
          />
          禁用工单助手
        </label>

        <label>
          <input
            v-model="emptyCatalog"
            type="checkbox"
          />
          模拟空角色列表
        </label>
      </div>
    </section>

    <NpcSelector
      v-if="enableNpc"
      v-model="selectedNpcId"
      :npcs="npcs"
      :disabled="locked || executing"
      :show-skills="enableSkill"
    />

    <section v-else class="plain-chat">
      <h3>普通知识库问答</h3>
      <p>NPC 功能已关闭</p>
    </section>

<section
  v-if="enableSkill"
  class="skill-test-panel"
>
  <h3>SKILL 技能状态样例</h3>

  <div class="badge-gallery">
    <SkillBadge
      v-for="status in skillStatuses"
      :key="status"
      name="测试技能"
      :status="status"
    />
  </div>
</section>

<section class="skill-test-panel">
  <h3>Agent 执行模拟测试</h3>

  <p>
    以下操作仅用于测试技能和工具状态，
    不访问真实后端，不创建或查询实际工单。
  </p>

  <div class="execution-controls">
    <button
      class="test-button primary"
      :disabled="executing"
      @click="runExecution(false)"
    >
      模拟成功流程
    </button>

    <button
      class="test-button failure"
      :disabled="executing"
      @click="runExecution(true)"
    >
      模拟失败流程
    </button>

    <button
      class="test-button"
      :disabled="!executing"
      @click="cancelExecution"
    >
      取消执行
    </button>

    <label class="tool-toggle">
      <input
        v-model="showTools"
        type="checkbox"
      />
      展示工具记录
    </label>
  </div>

  <AgentExecution
    :skills="skillRecords"
    :tools="toolRecords"
    :show-skills="enableSkill"
    :show-tools="showTools"
  />

  <p
    v-if="!skillRecords.length && !toolRecords.length"
    class="execution-placeholder"
  >
    点击上方按钮开始模拟执行。
  </p>
</section>

<section class="skill-test-panel">
  <h3>工单事件与 NPC 回写测试</h3>

  <p>
    使用模拟 SSE 事件验证数据适配器，
    不执行真实工单操作。
  </p>

  <div class="execution-controls">
    <button
      class="test-button primary"
      :disabled="executing"
      @click="previewTicket('create')"
    >
      模拟创建成功
    </button>

    <button
      class="test-button"
      :disabled="executing"
      @click="previewTicket('query')"
    >
      模拟查询多个工单
    </button>

    <button
      class="test-button"
      :disabled="executing"
      @click="previewTicket('empty')"
    >
      模拟空查询
    </button>

    <button
      class="test-button failure"
      :disabled="executing"
      @click="previewTicket('failed')"
    >
      模拟工具失败
    </button>

    <button
      class="test-button"
      :disabled="executing"
      @click="previewTicket('missing')"
    >
      模拟缺失工单数据
    </button>

    <button
      class="test-button"
      :disabled="executing"
      @click="previewTicket('cancelled')"
    >
      模拟停止等待
    </button>

    <button
      class="test-button"
      @click="runAdapterTests"
    >
      运行适配器测试
    </button>
  </div>

  <AgentExecution
    :tools="ticketTools"
    :show-skills="false"
    :show-tools="showTools"
  />

  <NpcWriteback
    v-if="enableNpc && writebackResult"
    :result="writebackResult"
  />

  <p
    v-if="!enableNpc && writebackResult"
  >
    NPC 回写展示已关闭。
  </p>
</section>

    <section class="state-panel">
      <h3>当前 Agent 状态</h3>

      <div class="state-grid">
        <div>
          <span>当前角色</span>
          <strong>
            {{
              enableNpc
                ? selectedNpc?.name || '未选择'
                : '普通问答模式'
            }}
          </strong>
        </div>

        <div>
          <span>NPC ID</span>
          <strong>
            {{ enableNpc ? selectedNpcId || '-' : '-' }}
          </strong>
        </div>

        <div>
          <span>技能展示</span>
          <strong>
            {{ enableSkill ? '已开启' : '已关闭' }}
          </strong>
        </div>

        <div>
          <span>角色选择</span>
          <strong>
            {{ locked || executing ? '已锁定' : '可切换' }}
          </strong>
        </div>
      </div>
    </section>

    <section class="log-panel">
      <h3>交互日志</h3>

      <p v-if="!logs.length">
        等待角色切换……
      </p>

      <div
        v-for="(log, index) in logs"
        :key="index"
      >
        {{ log }}
      </div>
    </section>
  </main>
</template>

<style scoped>
.preview-page {
  max-width: 1100px;
  margin: 0 auto;
  padding: 32px;
  font-family: system-ui, sans-serif;
  color: #1e293b;
}

.page-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.dev-label {
  color: #2563eb;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 2px;
}

h1 {
  margin: 8px 0;
  font-size: 28px;
}

h3 {
  margin: 0 0 14px;
  font-size: 15px;
}

p {
  color: #64748b;
  font-size: 13px;
}

.reset-button {
  padding: 10px 16px;
  border: 1px solid #cbd5e1;
  background: white;
  border-radius: 8px;
  color: #334155;
  cursor: pointer;
}

.notice {
  margin: 20px 0;
  padding: 14px;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  border-radius: 10px;
  color: #1e40af;
  font-size: 13px;
  line-height: 1.7;
}

.controls,
.state-panel,
.plain-chat {
  margin: 20px 0;
  padding: 20px;
  background: white;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
}

.control-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 18px;
}

.control-grid label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  cursor: pointer;
}

input {
  accent-color: #2563eb;
}

.state-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 16px;
}

.state-grid span {
  display: block;
  margin-bottom: 8px;
  font-size: 12px;
  color: #64748b;
}

.state-grid strong {
  font-size: 15px;
  overflow-wrap: anywhere;
}

.log-panel {
  padding: 20px;
  background: #0f172a;
  color: #86efac;
  border-radius: 12px;
  font-family: monospace;
  font-size: 13px;
  line-height: 1.9;
}

.log-panel h3 {
  color: #e2e8f0;
}

.log-panel p {
  color: #94a3b8;
}

@media (max-width: 700px) {
  .preview-page {
    padding: 16px;
  }

  .state-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}


.skill-test-panel {
  margin: 20px 0;
  padding: 20px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
}

.badge-gallery {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.execution-controls {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin: 16px 0;
}

.test-button {
  padding: 9px 14px;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  background: #ffffff;
  color: #334155;
  font-size: 13px;
  cursor: pointer;
}

.test-button.primary {
  background: #2563eb;
  border-color: #2563eb;
  color: #ffffff;
}

.test-button.failure {
  background: #fef2f2;
  border-color: #fecaca;
  color: #b91c1c;
}

.test-button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.tool-toggle {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: #64748b;
}

.execution-placeholder {
  padding: 20px;
  border: 1px dashed #cbd5e1;
  border-radius: 8px;
  text-align: center;
  color: #94a3b8;
}
</style>