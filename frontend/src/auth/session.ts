
import {
  shallowRef,
  computed
} from 'vue'

import type {
  AuthSession
} from './types'

// 创建独立的认证会话存储
export function createSessionStore() {
  const session =
    shallowRef<AuthSession | null>(null)

  // 当前用户
  const currentUser = computed(() =>
    session.value?.user ?? null
  )

  // 当前用户角色
  const roles = computed(() =>
    session.value?.user.roles ?? []
  )

  // 会话是否过期
  function isExpired(): boolean {
    const current = session.value

    if (!current) return true

    return Date.now() >= current.expiresAt
  }

  // 获取有效的访问令牌
  function getAccessToken(): string | null {
    if (isExpired()) return null

    return session.value?.accessToken || null
  }

  // 获取有效的用户 ID
  function getUserId(): string | null {
    if (isExpired()) return null

    return session.value?.user.id || null
  }

  // 检查是否存在有效会话
  function hasValidSession(): boolean {
    return Boolean(
      getAccessToken() && getUserId()
    )
  }

  // 设置认证会话
  function setSession(value: AuthSession) {
    if (
      !value.accessToken ||
      !value.user.id ||
      !Number.isFinite(value.expiresAt) ||
      value.expiresAt <= Date.now()
    ) {
      throw new Error(
        '认证会话无效或已过期'
      )
    }

    session.value = value
  }

  // 清除认证会话
  function clearSession() {
    session.value = null
  }

  // 判断是否拥有指定角色
  function hasRole(role: string): boolean {
    if (!hasValidSession()) return false

    return roles.value.includes(role)
  }

  // 判断是否拥有任意一个指定角色
  function hasAnyRole(
    requiredRoles: string[]
  ): boolean {
    if (!hasValidSession()) return false

    return requiredRoles.some(role =>
      roles.value.includes(role)
    )
  }

  return {
    session: computed(() => session.value),
    currentUser,
    roles,

    isExpired,
    getAccessToken,
    getUserId,
    hasValidSession,
    setSession,
    clearSession,
    hasRole,
    hasAnyRole
  }
}

// 正式应用使用的全局会话实例
export const authSessionStore =
  createSessionStore()

// 会话存储类型
export type SessionStore =
  ReturnType<typeof createSessionStore>