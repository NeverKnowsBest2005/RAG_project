
import type {
  AgentToolRecord,
  TicketRecord,
  NpcWritebackResult
} from './types'

type JsonObject = Record<string, unknown>

function asObject(value: unknown): JsonObject | null {
  if (
    typeof value !== 'object' ||
    value === null ||
    Array.isArray(value)
  ) {
    return null
  }

  return value as JsonObject
}

function readText(value: unknown): string {
  return typeof value === 'string'
    ? value.trim()
    : ''
}

function readMetric(value: unknown): number | undefined {
  return (
    typeof value === 'number' &&
    Number.isFinite(value) &&
    value >= 0
  )
    ? value
    : undefined
}

function readError(value: unknown): string {
  const error = asObject(value)

  return (
    readText(error?.message) ||
    readText(error?.code) ||
    readText(value) ||
    '工具执行失败'
  )
}

// 解析 tool_call 事件
export function normalizeToolCall(
  payload: unknown
): AgentToolRecord | null {
  const data = asObject(payload)

  if (!data) return null

  const callId = readText(data.call_id)
  const tool = readText(data.tool)

  if (!callId || !tool) return null

  return {
    callId,
    tool,
    status: 'running'
  }
}

// 解析 tool_result 事件
export function normalizeToolResult(
  payload: unknown
): AgentToolRecord | null {
  const data = asObject(payload)

  if (!data) return null

  const callId = readText(data.call_id)
  const tool = readText(data.tool)

  if (!callId || !tool) return null

  const status =
    data.ok === true
      ? 'success'
      : data.ok === false
        ? 'failed'
        : 'unknown'

  return {
    callId,
    tool,
    status,

    hitCount: readMetric(data.hit_count),

    latencyMs: readMetric(data.latency_ms),

    cached:
      typeof data.cached === 'boolean'
        ? data.cached
        : undefined,

    traceId:
      readText(data.trace_id) || undefined,

    message:
      status === 'failed'
        ? readError(data.error)
        : status === 'unknown'
          ? '未收到明确的工具执行结果'
          : undefined
  }
}

// 按 call_id 合并调用与结果
export function upsertToolRecord(
  records: AgentToolRecord[],
  incoming: AgentToolRecord
): AgentToolRecord[] {
  const existing = records.find(
    item => item.callId === incoming.callId
  )

  if (!existing) {
    return [...records, incoming]
  }

  // 同一调用编号不应对应不同工具
  if (existing.tool !== incoming.tool) {
    return records
  }

  // 防止重复或迟到的调用事件覆盖终态
  if (existing.status !== 'running') {
    return records
  }

  return records.map(item =>
    item.callId === incoming.callId
      ? { ...item, ...incoming }
      : item
  )
}

// 流结束后，未收到结果的工具不能保持执行中
export function finalizeToolRecords(
  records: AgentToolRecord[],
  cancelled = false
): AgentToolRecord[] {
  return records.map(item =>
    item.status === 'running'
      ? {
          ...item,
          status: cancelled
            ? 'cancelled'
            : 'unknown',

          message: cancelled
            ? '客户端已停止等待，服务端结果未确认'
            : '事件流已结束，未收到工具执行结果'
        }
      : item
  )
}

function normalizeTicket(
  value: unknown
): TicketRecord | null {
  const data = asObject(value)

  if (!data) return null

  const ticketId = readText(data.ticket_id)
  const status = readText(data.status)

  if (!ticketId || !status) return null

  return {
    ticketId,
    status,
    nextStep:
      readText(data.next_step) || undefined
  }
}

// 仅处理明确的工单工具结果
export function normalizeTicketResult(
  payload: unknown
): NpcWritebackResult | null {
  const event = asObject(payload)

  if (!event) return null

  const tool = readText(event.tool)

  if (
    tool !== 'ticket_create' &&
    tool !== 'ticket_query'
  ) {
    return null
  }

  if (event.ok === false) {
    return {
      status: 'failed',
      message: readError(event.error)
    }
  }

  if (event.ok !== true) {
    return {
      status: 'unconfirmed',
      message: '工单工具执行结果尚未确认'
    }
  }

  const data = asObject(event.data)

  if (!data) {
    return {
      status: 'unconfirmed',
      message:
        '工具已返回成功，但事件未提供结构化工单数据'
    }
  }

  const candidates =
    tool === 'ticket_query' &&
    Array.isArray(data.tickets)
      ? data.tickets
      : [asObject(data.ticket) || data]

  const tickets = candidates
    .map(normalizeTicket)
    .filter(
      (item): item is TicketRecord =>
        item !== null
    )

  if (
    tool === 'ticket_query' &&
    Array.isArray(data.tickets) &&
    data.tickets.length === 0
  ) {
    return {
      status: 'success',
      message: '工单查询完成，暂无匹配记录',
      tickets: []
    }
  }

  if (
    !tickets.length ||
    tickets.length !== candidates.length
  ) {
    return {
      status: 'unconfirmed',
      message: '返回的工单数据不完整',
      tickets
    }
  }

  return {
    status: 'success',

    message:
      tool === 'ticket_create'
        ? '工单创建工具返回成功'
        : '工单查询完成',

    tickets
  }
}