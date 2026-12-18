// src/api/protocol.ts
// RAG streaming protocol v2 (compatible with existing v1 handlers).
import { API_BASE } from './client'
import { requestAuth } from '../auth/requestAuth'
import { authGuard } from '../auth/authGuard'
import { authSessionStore } from '../auth/session'
import {
  PERMISSIONS,
  requirePermission
} from '../auth/permissions'

export interface Citation {
  ref_id: number
  chunk_id: string
  doc_name: string
  chunk_index: number
  score: number
  source_path?: string
  start_line?: number | null
  end_line?: number | null
  text?: string
  doc_id?: string
  page_no?: number | null
  locator?: { type: 'page'; page_no: number } | {
    type: 'line'; start_line: number; end_line?: number
  }
}

export interface MemoryEvent {
  compressed: boolean
  summary_tokens?: number
  kept_turns?: number
  applied_preferences?: string[]
}

export interface SkillEvent {
  type: 'skill'
  name: string
  title: string
  score: number
  tokens: number
  truncated: boolean
  source: string
}

export interface NpcEvent {
  type: 'npc'
  npc_id: string
  npc_name: string
  writeback_id: number | null
  resolved: boolean
  ticket_no: string | null
  latency_ms: number
}

export type StreamEvent =
  | SkillEvent
  | NpcEvent
  | { type: 'start'; message_id: string; session_id: string; contract_version?: string }
  | { type: 'memory' } & MemoryEvent
  | { type: 'token'; delta: string }
  | { type: 'tool_call'; tool: string; args: Record<string, unknown>; call_id: string }
  | {
      type: 'tool_result'
      tool?: string
      call_id?: string
      ok: boolean
      hit_count?: number
      latency_ms?: number
      cached?: boolean
      trace_id?: string
      error?: {
        code?: string
        message?: string
      }
      data?: unknown
    }
  | { type: 'citation'; refs: Citation[] }
  | { type: 'error'; code: string; message: string; fatal: boolean }
  | {
      type: 'done'
      finish_reason: string
      session_id?: string
      message_id?: string
      usage?: {
        prompt_tokens?: number
        completion_tokens?: number
      }
      skill_used?: string | null
      npc_id?: string | null
      tokens_saved?: number
    }

export interface StreamHandlers {
  onStart?: (e: Extract<StreamEvent, { type: 'start' }>) => void
  onMemory?: (e: MemoryEvent) => void
  onDelta?: (delta: string) => void
  onToolCall?: (e: Extract<StreamEvent, { type: 'tool_call' }>) => void
  onToolResult?: (e: Extract<StreamEvent, { type: 'tool_result' }>) => void
  onCitation?: (refs: Citation[]) => void
  // The third argument is optional for backward compatibility.
  onError?: (code: string, message: string, fatal?: boolean) => void
  onDone?: (finishReason: string, event?: Extract<StreamEvent, { type: 'done' }>) => void
  onSkill?: (event: SkillEvent) => void
  onNpc?: (event: NpcEvent) => void
}

export interface ChatOptions {
  sessionId?: string
  userId?: string
  signal?: AbortSignal
  topK?: number
  npcId?: string
  skillAuto?: boolean
}

// Supports CRLF and multi-line SSE data; unknown events are ignored.
function parseFrame(frame: string): StreamEvent | null {
  let name = ''
  const dataLines: string[] = []
  for (const line of frame.split('\n')) {
    if (!line || line.startsWith(':')) continue
    if (line.startsWith('event:')) name = line.slice(6).trim()
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).replace(/^ /, ''))
  }
  if (!name || !dataLines.length) return null

  let data: unknown
  try {
    data = JSON.parse(dataLines.join('\n'))
  } catch {
    return null
  }
  if (!data || typeof data !== 'object' || Array.isArray(data)) return null

  switch (name) {
    case 'skill':
    case 'npc':
    case 'start':
    case 'memory':
    case 'token':
    case 'tool_call':
    case 'tool_result':
    case 'citation':
    case 'error':
    case 'done':
      return { ...data, type: name } as StreamEvent
    default:
      return null
  }
}

export function streamChat(
  question: string,
  handlers: StreamHandlers,
  opts: ChatOptions = {},
): () => void {
  requirePermission(PERMISSIONS.CHAT_USE)
  const controller = new AbortController()
  const relayAbort = () => controller.abort()
  if (opts.signal?.aborted) controller.abort()
  else opts.signal?.addEventListener('abort', relayAbort, { once: true })

  void (async () => {
    let sawDone = false
    let sawFatal = false
    try {
      authGuard.checkSession()
      const requestSession =
        authSessionStore.session.value
      const identity = requestAuth.getIdentity()
      const headers = new Headers({
        'Content-Type': 'application/json',
        'Accept': 'text/event-stream',
        'X-User-Id': identity.userId
      })
      if (identity.accessToken) {
        headers.set(
          'Authorization',
          `Bearer ${identity.accessToken}`
        )
      }
      const response = await fetch(`${API_BASE}/api/chat`, {
        method: 'POST',
        headers,
        body: JSON.stringify({
          question,
          user_id: identity.userId,
          ...(opts.sessionId ? { session_id: opts.sessionId } : {}),
          ...(opts.topK !== undefined ? { top_k: opts.topK } : {}),
          ...(opts.npcId
            ? { npc_id: opts.npcId }
            : {}),
          ...(opts.skillAuto !== undefined
            ? { skill_auto: opts.skillAuto }
            : {}),
          stream: true,
        }),
        signal: controller.signal,
      })

      authGuard.handleHttpStatus(
        response.status,
        requestSession
      )

      if (!response.ok) {
        const body = await response.json().catch(() => ({}))
        handlers.onError?.(
          body?.error?.code ?? body?.code ?? `HTTP_${response.status}`,
          body?.error?.message ?? body?.message ?? '请求失败',
          true,
        )
        return
      }
      if (!response.body) {
        handlers.onError?.('NO_BODY', '服务未返回流式响应', true)
        return
      }

      const reader = response.body.getReader()
      const decoder = new TextDecoder('utf-8')
      let buffer = ''
      let stopped = false

      const dispatch = (raw: string) => {
        const event = parseFrame(raw)
        if (!event || stopped) return
        switch (event.type) {
          case 'start': handlers.onStart?.(event); break
          case 'memory': handlers.onMemory?.(event); break
          case 'token': handlers.onDelta?.(event.delta); break
          case 'tool_call': handlers.onToolCall?.(event); break
          case 'tool_result': handlers.onToolResult?.(event); break
          case 'citation': handlers.onCitation?.(event.refs); break
          case 'error':
            handlers.onError?.(event.code, event.message, !!event.fatal)
            if (event.fatal) {
              sawFatal = true
              stopped = true
              void reader.cancel().catch(() => {})
            }
            break
          case 'done':
            sawDone = true
            stopped = true
            handlers.onDone?.(event.finish_reason, event)
            break
case 'skill':
  handlers.onSkill?.(event)
  break

case 'npc':
  handlers.onNpc?.(event)
  break            
        }
      }

      while (!stopped) {
        const { done, value } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        buffer = buffer.replace(/\r\n/g, '\n')
        let sep = buffer.indexOf('\n\n')
        while (sep >= 0 && !stopped) {
          dispatch(buffer.slice(0, sep))
          buffer = buffer.slice(sep + 2)
          sep = buffer.indexOf('\n\n')
        }
      }

      if (!stopped) {
        buffer += decoder.decode()
        if (buffer.trim()) dispatch(buffer)
      }
      if (!sawDone && !sawFatal && !controller.signal.aborted) {
        handlers.onError?.('STREAM_INCOMPLETE', '回答中断，请重试', true)
      }
    } catch (error: unknown) {
      if (controller.signal.aborted || (error as Error)?.name === 'AbortError') return
      handlers.onError?.(
        'NETWORK_ERROR',
        (error as Error)?.message || '网络异常',
        true,
      )
    } finally {
      opts.signal?.removeEventListener('abort', relayAbort)
    }
  })()

  return () => controller.abort()
}
