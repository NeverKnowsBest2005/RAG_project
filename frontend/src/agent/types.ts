
// Agent 前端内部数据模型
// 不直接等同于后端 API 契约

export type NpcIcon =
  | 'bot'
  | 'headset'
  | 'book'
  | 'ticket'

export type SkillStatus =
  | 'idle'
  | 'loading'
  | 'ready'
  | 'running'
  | 'success'
  | 'failed'
  | 'cancelled'

export interface SkillDefinition {
  id: string
  name: string
  description: string
}

export interface NpcDefinition {
  id: string
  name: string
  title: string
  description: string
  icon: NpcIcon
  skills: SkillDefinition[]
  enabled: boolean
}

export interface SkillExecutionRecord {
  executionId: string
  skillId: string
  skillName: string
  status: SkillStatus
  message?: string
  latencyMs?: number
}

export interface AgentToolRecord {
  callId: string
  tool: string
  status:
    | 'running'
    | 'success'
    | 'failed'
    | 'cancelled'
    | 'unknown'

  args?: Record<string, unknown>
  hitCount?: number
  latencyMs?: number
  message?: string
  cached?: boolean
  traceId?: string
}

export interface TicketRecord {
  ticketId: string
  status: string
  nextStep?: string
}

export interface NpcWritebackResult {
  status:
    | 'pending'
    | 'success'
    | 'failed'
    | 'cancelled'
    | 'unconfirmed'

  message?: string
  tickets?: TicketRecord[]
}