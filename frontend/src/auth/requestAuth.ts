
import { runtimeConfig } from '../config/runtime'

import {
  authSessionStore
} from './session'

import type {
  SessionStore
} from './session'

// 保留原有演示用户配置
export const DEMO_USER_ID =
  import.meta.env.VITE_USER_ID || 'u_demo'

// 认证请求异常
export class RequestAuthError extends Error {
  readonly code = 'AUTH_REQUIRED'
  readonly status = 401

  constructor(message: string) {
    super(message)
    this.name = 'RequestAuthError'
  }
}

// 创建认证请求辅助实例
export function createRequestAuth(
  store: SessionStore,
  authRequired: boolean,
  demoUserId = DEMO_USER_ID
) {
  // 获取当前请求使用的身份
  function getIdentity() {
    // 演示模式
    if (!authRequired) {
      return {
        userId: demoUserId,
        accessToken: null
      }
    }

    // 认证模式
    const userId = store.getUserId()
    const accessToken = store.getAccessToken()

    if (!userId || !accessToken) {
      throw new RequestAuthError(
        '登录会话不存在或已过期，请重新登录'
      )
    }

    return {
      userId,
      accessToken
    }
  }

  // 获取当前有效用户 ID
  function getCurrentUserId(): string {
    return getIdentity().userId
  }

  // 统一生成认证请求头
  function buildAuthHeaders(
    initialHeaders?: HeadersInit
  ): Headers {
    const headers = new Headers(initialHeaders)

    const identity = getIdentity()

    // 不允许调用方覆盖当前认证身份
    headers.set(
      'X-User-Id',
      identity.userId
    )

    // 清除调用方传入的旧认证头
    headers.delete('Authorization')

    if (identity.accessToken) {
      headers.set(
        'Authorization',
        `Bearer ${identity.accessToken}`
      )
    }

    return headers
  }

  return {
    getIdentity,
    getCurrentUserId,
    buildAuthHeaders
  }
}

// 正式应用的统一认证请求实例
export const requestAuth = createRequestAuth(
  authSessionStore,

  runtimeConfig.ENABLE_LDAP ||
  runtimeConfig.ENABLE_TOTP
)

export const getCurrentUserId =
  requestAuth.getCurrentUserId

export const buildAuthHeaders =
  requestAuth.buildAuthHeaders