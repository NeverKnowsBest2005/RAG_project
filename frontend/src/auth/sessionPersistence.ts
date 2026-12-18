
import { authEndpoints } from '../api/auth'
import type { AuthSession } from './types'

const STORAGE_KEY = 'rag.token'
const EXPIRY_KEY = 'rag.token.expiresAt'

interface StoredSession {
  accessToken: string
  expiresAt: number
}

export function saveStoredSession(
  session: AuthSession
) {
  try {
    sessionStorage.setItem(STORAGE_KEY, session.accessToken)
    sessionStorage.setItem(EXPIRY_KEY, String(session.expiresAt))
  } catch {
    // 浏览器禁止存储时仍允许内存会话
  }
}

export function clearStoredSession() {
  try {
    sessionStorage.removeItem(STORAGE_KEY)
    sessionStorage.removeItem(EXPIRY_KEY)
    sessionStorage.removeItem("rag-auth-session-v3")
  } catch {
    // 忽略浏览器存储限制
  }
}

export async function restoreStoredSession():
  Promise<AuthSession | null> {

  try {
    const raw = sessionStorage.getItem(STORAGE_KEY)

    if (!raw) return null

    const saved: StoredSession = { accessToken: raw, expiresAt: Number(sessionStorage.getItem(EXPIRY_KEY)) }

    if (
      typeof saved.accessToken !== 'string' ||
      !saved.accessToken ||
      !Number.isFinite(saved.expiresAt) ||
      saved.expiresAt <= Date.now()
    ) {
      clearStoredSession()
      return null
    }

    // 必须由后端重新确认身份及角色
    const user = await authEndpoints.me(
      saved.accessToken
    )

    return {
      user,
      accessToken: saved.accessToken,
      expiresAt: saved.expiresAt
    }

  } catch {
    clearStoredSession()
    return null
  }
}