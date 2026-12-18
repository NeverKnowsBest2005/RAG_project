// src/api/client.ts
// 所有 REST API 共用的基础配置；页面组件不直接写后端地址。

import { runtimeConfig } from '../config/runtime'
import { buildAuthHeaders } from '../auth/requestAuth'
import { authGuard } from '../auth/authGuard'
import { authSessionStore } from '../auth/session'

// 开发环境直连后端，生产环境使用同源代理
const DEFAULT_API_BASE = import.meta.env.DEV
  ? 'http://127.0.0.1:8000'
  : window.location.origin

// 统一处理绝对地址与相对地址
function resolveApiBase(value: string): string {
  return new URL(value, window.location.origin)
    .href
    .replace(/\/+$/, '')
}

// 普通业务接口地址
export const API_BASE = resolveApiBase(
  runtimeConfig.API_BASE ||
  import.meta.env.VITE_API_BASE ||
  DEFAULT_API_BASE
)

// 知识库接口地址
export const KB_API_BASE = resolveApiBase(
  runtimeConfig.KB_API_BASE ||
  import.meta.env.VITE_KB_API_BASE ||
  DEFAULT_API_BASE
)

export { DEMO_USER_ID } from '../auth/requestAuth'

export interface ApiErrorBody {
  error?: { code?: string; message?: string } | string
  code?: string
  message?: string
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public retryAfter = 0,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

export function apiUrl(
  path: string,
  params?: Record<string, string | number | boolean | undefined | null>,
): string {
  const isKnowledgeApi =
    path.startsWith('/api/documents') ||
    path.startsWith('/api/jobs')
  const base = isKnowledgeApi ? KB_API_BASE : API_BASE
  const url = new URL(
    `${base}${path.startsWith('/') ? path : '/' + path}`
  )
  for (const [key, value] of Object.entries(params || {})) {
    if (value !== undefined && value !== null && value !== '') {
      url.searchParams.set(key, String(value))
    }
  }
  return url.toString()
}

export async function apiRequest<T = unknown>(
  path: string,
  options: RequestInit = {},
  params?: Record<string, string | number | boolean | undefined | null>,
): Promise<T> {
  authGuard.checkSession()
  const requestSession =
    authSessionStore.session.value
  const headers = buildAuthHeaders(options.headers)
  // FormData 必须由浏览器自动设置 multipart/form-data boundary
  if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json; charset=utf-8')
  }

  let response: Response
  try {
    const requestUrl = apiUrl(path, params)
    response = await fetch(requestUrl, { ...options, headers })
  } catch (cause) {
    console.error('API 请求失败：', cause)
    if ((cause as Error)?.name === 'AbortError') throw cause
    throw new ApiError(0, 'NETWORK_ERROR', '无法连接后端，请检查地址、服务和跨域设置')
  }

  authGuard.handleHttpStatus(
    response.status,
    requestSession
  )

  if (!response.ok) {
    const raw: ApiErrorBody = await response.json().catch(() => ({}))
    const nested = typeof raw.error === 'object' && raw.error ? raw.error : undefined
    throw new ApiError(
      response.status,
      nested?.code || raw.code || `HTTP_${response.status}`,
      nested?.message || raw.message || (typeof raw.error === 'string' ? raw.error : '') || `请求失败（${response.status}）`,
    )
  }

  if (response.status === 204) return undefined as T
  const body = await response.text()
  return (body ? JSON.parse(body) : undefined) as T
}

export function jsonBody(data: unknown): string {
  return JSON.stringify(data)
}
