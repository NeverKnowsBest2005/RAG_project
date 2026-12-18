
// v3.0 认证接口适配层

import { apiUrl, ApiError } from './client'

import type {
  AuthAdapter,
  AuthUser,
  AuthSession,
  LoginCredentials,
  LoginResult,
} from '../auth/types'

// 后端用户对象
export interface AuthUserResponse {
  user_id: string
  username: string
  display_name?: string
  role: string
  department?: string
  groups?: string[]
  totp_enabled?: boolean
}

// 后端登录响应
interface LoginResponse {
  next: 'totp' | 'enroll' | 'done' | 'denied'
  password_token?: string
  access_token?: string
  expires_in?: number
  otpauth_url?: string
  user?: AuthUserResponse
  recovery_codes?: string[]

  code?: string
  message?: string
  error?: {
    code?: string
    message?: string
  } | string
}

export interface TotpEnrollResponse {
  otpauth_url: string
  qr_png?: string
}

export interface TotpActivateResponse {
  recovery_codes: string[]
}

// 认证错误提示
const ERROR_MESSAGES: Record<string, string> = {
  AUTH_REQUIRED: '请重新登录',
  AUTH_BAD_CREDENTIALS: '用户名或密码错误',
  INVALID_CREDENTIALS: '用户名或密码错误',

  AUTH_TOTP_REQUIRED: '请输入动态验证码',
  TOTP_REQUIRED: '请输入动态验证码',

  AUTH_TOTP_INVALID: '动态验证码错误，请重试',
  TOTP_INVALID: '动态验证码错误，请重试',

  AUTH_TOTP_REPLAY: '验证码已使用，请等待新的验证码',
  AUTH_TOKEN_EXPIRED: '登录会话已过期，请重新登录',

  AUTH_FORBIDDEN: '当前账号没有执行此操作的权限',

  AUTH_LOCKED: '账号已锁定，请稍后重试',
  ACCOUNT_LOCKED: '账号已锁定，请稍后重试',

  AUTH_LDAP_UNAVAILABLE:
    '认证服务暂不可用，请联系管理员',
}

// 认证请求不能依赖已有登录会话
async function authRequest<T>(
  path: string,
  method: string,
  body?: unknown,
  accessToken?: string,
): Promise<T> {
  const headers = new Headers({
    Accept: 'application/json',
  })

  if (body !== undefined) {
    headers.set(
      'Content-Type',
      'application/json; charset=utf-8'
    )
  }

  if (accessToken) {
    headers.set(
      'Authorization',
      `Bearer ${accessToken}`
    )
  }

  let response: Response

  try {
    response = await fetch(apiUrl(path), {
      method,
      headers,
      cache: 'no-store',
      body: body === undefined
        ? undefined
        : JSON.stringify(body),
    })
  } catch {
    throw new ApiError(
      0,
      'NETWORK_ERROR',
      '无法连接认证服务，请检查后端服务'
    )
  }

  const text = await response.text()

  let data: any = {}

  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      throw new ApiError(
        response.status,
        'INVALID_AUTH_RESPONSE',
        '认证服务返回了无法识别的响应'
      )
    }
  }

  if (!response.ok || data?.next === 'denied') {
    const nested =
      typeof data?.error === 'object'
        ? data.error
        : undefined

    const code =
      nested?.code ||
      data?.code ||
      (
        data?.next === 'denied'
          ? 'AUTH_BAD_CREDENTIALS'
          : `HTTP_${response.status}`
      )

    const message =
      ERROR_MESSAGES[code] ||
      nested?.message ||
      data?.message ||
      '认证请求失败'

    throw new ApiError(
      response.status,
      code,
      message,
      Number(data?.retry_after ?? nested?.retry_after ?? data?.detail?.retry_after ?? response.headers.get("Retry-After") ?? 0)
    )
  }

  return data as T
}

// 将后端角色和用户字段转换为前端模型
export function normalizeAuthUser(
  user: AuthUserResponse
): AuthUser {
  if (
    !user ||
    typeof user.user_id !== 'string' ||
    !user.user_id ||
    typeof user.username !== 'string' ||
    !user.username ||
    typeof user.role !== 'string' ||
    !user.role
  ) {
    throw new Error('后端返回的用户信息不完整')
  }

  return {
    id: user.user_id,
    username: user.username,
    displayName:
      user.display_name || user.username,

    // 角色完全以服务端返回值为准
    roles: [user.role],
  }
}

function normalizeSession(
  result: LoginResponse
): AuthSession {
  if (
    result.next !== 'done' ||
    !result.user ||
    typeof result.access_token !== 'string' ||
    !result.access_token ||
    typeof result.expires_in !== 'number' ||
    !Number.isFinite(result.expires_in) ||
    result.expires_in <= 0
  ) {
    throw new Error('后端返回的认证会话不完整')
  }

  return {
    user: normalizeAuthUser(result.user),
    accessToken: result.access_token,

    // 使用服务端返回的有效期，不自行解析 JWT
    expiresAt:
      Date.now() + result.expires_in * 1000,
  }
}

// 首次绑定与已绑定用户均走第二阶段登录，不使用 Bearer。
async function verifyTotpLogin(challengeId: string, code: string) {
  const result = await authRequest<LoginResponse>(
    '/api/auth/login/totp',
    'POST',
    { password_token: challengeId, code }
  )

  return {
    session: normalizeSession(result),
    recoveryCodes: result.recovery_codes,
  }
}

// 正式认证适配器
export const authApi: AuthAdapter = {
  async login(
    credentials: LoginCredentials
  ): Promise<LoginResult> {
    const result =
      await authRequest<LoginResponse>(
        '/api/auth/login',
        'POST',
        {
          username: credentials.username,
          password: credentials.password,
        }
      )

    if (result.next === 'done') {
      return {
        type: 'authenticated',
        session: normalizeSession(result),
      }
    }

    if (result.next === 'totp') {
      if (
        typeof result.password_token !== 'string' ||
        !result.password_token
      ) {
        throw new Error('后端未返回认证挑战凭证')
      }

      const expiresIn =
        result.expires_in ?? 300

      if (
        !Number.isFinite(expiresIn) ||
        expiresIn <= 0
      ) {
        throw new Error('认证挑战有效期不合法')
      }

      return {
        type: 'mfa_required',
        challenge: {
          challengeId: result.password_token,
          username: credentials.username,
          expiresAt:
            Date.now() + expiresIn * 1000,
        },
      }
    }

if (result.next === 'enroll') {
  if (
    !result.password_token ||
    !result.otpauth_url ||
    !result.otpauth_url.startsWith('otpauth://totp/')
  ) {
    throw new Error('后端返回的绑定信息不完整')
  }

  return {
    type: 'enroll_required',
    challenge: {
      challengeId: result.password_token,
      username: credentials.username,
      expiresAt:
        Date.now() + (result.expires_in ?? 300) * 1000,
      otpauthUrl: result.otpauth_url,
      // 首次绑定仅依赖 password_token，保留旧类型字段但不再使用
      activationToken: undefined,
    },
  }
}

    throw new Error('无法识别后端登录响应')
  },

  async verifyTotp(
    challengeId: string,
    code: string
  ): Promise<AuthSession> {
    const result = await verifyTotpLogin(challengeId, code)
    return result.session
  },
}

// 其余认证接口，供后续绑定及会话管理使用
export const authEndpoints = {
  verifyEnrollment: verifyTotpLogin,

  enroll(accessToken: string) {
    return authRequest<TotpEnrollResponse>(
      '/api/auth/totp/enroll',
      'POST',
      undefined,
      accessToken
    )
  },

  activate(
    accessToken: string,
    code: string
  ) {
    return authRequest<TotpActivateResponse>(
      '/api/auth/totp/activate',
      'POST',
      { code },
      accessToken
    )
  },

  async me(accessToken: string) {
    const result =
      await authRequest<{ user: AuthUserResponse } | AuthUserResponse>(
        '/api/auth/me',
        'GET',
        undefined,
        accessToken
      )

    return normalizeAuthUser('user' in result ? result.user : result)
  },

  logout(accessToken: string) {
    return authRequest<void>(
      '/api/auth/logout',
      'POST',
      undefined,
      accessToken
    )
  },
}