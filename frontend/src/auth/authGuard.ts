
import { ref, readonly } from 'vue'

import { runtimeConfig } from '../config/runtime'

import { authSessionStore } from './session'

import type { SessionStore } from './session'
import type { AuthSession } from './types'

export type AuthFailureReason =
  | 'expired'
  | 'unauthorized'
  | 'invalid_session'

const FAILURE_MESSAGES:
  Record<AuthFailureReason, string> = {
    expired: '登录会话已过期，请重新登录',

    unauthorized:
      '登录凭证已失效，请重新登录',

    invalid_session:
      '认证会话无效，请重新登录'
  }

export function createAuthGuard(
  store: SessionStore,
  authRequired: boolean
) {
  const failureMessage = ref('')
  const forbiddenMessage = ref('')
  let forbiddenTimer: ReturnType<typeof setTimeout> | undefined

  // 统一处理认证失效
  function invalidateSession(
    reason: AuthFailureReason,
    expectedSession?: AuthSession | null
  ): boolean {
    // 演示模式不触发自动退出
    if (!authRequired) return false

    const current = store.session.value

    // 防止旧请求使新会话失效
    if (
      expectedSession !== undefined &&
      current !== expectedSession
    ) {
      return false
    }

    // 避免重复处理失效事件
    if (!current) return false

    failureMessage.value =
      FAILURE_MESSAGES[reason]

    store.clearSession()

    return true
  }

  // 主动检查会话
  function checkSession(): boolean {
    if (!authRequired) return true

    const current = store.session.value

    if (!current) return false

    if (store.isExpired()) {
      invalidateSession('expired', current)
      return false
    }

    if (!store.hasValidSession()) {
      invalidateSession(
        'invalid_session',
        current
      )

      return false
    }

    return true
  }

  // 处理业务接口 HTTP 状态码
  function handleHttpStatus(
    status: number,
    requestSession: AuthSession | null
  ): boolean {
    if (!authRequired) return false

    if (status === 403 && store.session.value === requestSession) {
      forbiddenMessage.value = '权限不足：当前账号没有执行此操作的权限'
      if (forbiddenTimer !== undefined) clearTimeout(forbiddenTimer)
      forbiddenTimer = setTimeout(() => { forbiddenMessage.value = '' }, 5000)
      return false
    }
    if (status !== 401) return false

    return invalidateSession(
      'unauthorized',
      requestSession
    )
  }

  function clearFailure() {
    failureMessage.value = ''
  }

  return {
    failureMessage: readonly(failureMessage),
    forbiddenMessage: readonly(forbiddenMessage),

    invalidateSession,
    checkSession,
    handleHttpStatus,
    clearFailure
  }
}

// 正式应用的全局访问守卫
export const authGuard = createAuthGuard(
  authSessionStore,

  runtimeConfig.ENABLE_LDAP ||
  runtimeConfig.ENABLE_TOTP
)

export type AuthGuard =
  ReturnType<typeof createAuthGuard>