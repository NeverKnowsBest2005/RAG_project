
import type {
  SkillEvent,
  NpcEvent
} from '../api/protocol'

import type {
  SkillExecutionRecord
} from './types'

export function normalizeSkillEvent(
  event: SkillEvent
): SkillExecutionRecord | null {
  if (
    !event ||
    typeof event.name !== 'string' ||
    !event.name.trim() ||
    typeof event.title !== 'string' ||
    !event.title.trim()
  ) return null

  const details = ['技能已匹配并加载']

  if (
    Number.isFinite(event.score) &&
    event.score >= 0 &&
    event.score <= 1
  ) {
    details.push(
      `匹配度 ${(event.score * 100).toFixed(1)}%`
    )
  }

  if (
    Number.isInteger(event.tokens) &&
    event.tokens >= 0
  ) {
    details.push(`注入 ${event.tokens} tokens`)
  }

  if (event.truncated === true) {
    details.push('内容已截断')
  }

  return {
    executionId: `skill-${event.name}`,
    skillId: event.name,
    skillName: event.title,

    // 已加载，不等同于业务执行成功
    status: 'ready',

    message: details.join(' · ')
  }
}

export function normalizeNpcEvent(
  event: NpcEvent
) {
  if (
    !event ||
    typeof event.npc_id !== 'string' ||
    !event.npc_id.trim() ||
    typeof event.npc_name !== 'string' ||
    !event.npc_name.trim() ||
    typeof event.resolved !== 'boolean'
  ) return null

  const confirmed =
    Number.isInteger(event.writeback_id) &&
    Number(event.writeback_id) > 0

  return {
    npcId: event.npc_id,
    npcName: event.npc_name,

    writebackId:
      confirmed ? event.writeback_id : null,

    writebackConfirmed: confirmed,

    resolved: event.resolved,

    ticketNo:
      typeof event.ticket_no === 'string' &&
      event.ticket_no.trim()
        ? event.ticket_no
        : null,

    latencyMs:
      Number.isFinite(event.latency_ms) &&
      event.latency_ms >= 0
        ? event.latency_ms
        : null
  }
}