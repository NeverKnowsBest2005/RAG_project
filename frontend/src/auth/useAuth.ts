
import {
  ref,
  computed,
  shallowRef,
  watch
} from 'vue'

import type {
  EnrollmentChallenge,
  AuthStatus,
  AuthAdapter,
  AuthSession,
  MfaChallenge,
  LoginCredentials
} from './types'

import {
  createSessionStore
} from './session'

import type {
  SessionStore
} from './session'

import { authApi, authEndpoints } from '../api/auth'

export function useAuth(
  adapter: AuthAdapter = authApi,
  store: SessionStore = createSessionStore()
) {
  const status = ref<AuthStatus>('anonymous')

  const error = ref('')
  const lockedUntil = ref(0)
  const lockSeconds = ref(0)
  let lockTimer: ReturnType<typeof setInterval> | undefined

  function applyLock(err: unknown) {
    const e = err as { status?: number; retryAfter?: number }
    if (e?.status !== 429) return
    const seconds = Number(e.retryAfter)
    if (!Number.isFinite(seconds) || seconds <= 0) return
    lockedUntil.value = Date.now() + seconds * 1000
    const tick = () => {
      lockSeconds.value = Math.max(0, Math.ceil((lockedUntil.value - Date.now()) / 1000))
      if (!lockSeconds.value && lockTimer !== undefined) {
        clearInterval(lockTimer)
        lockTimer = undefined
      }
    }
    if (lockTimer !== undefined) clearInterval(lockTimer)
    tick()
    lockTimer = setInterval(tick, 1000)
  }

  const session = store.session

  const challenge =
    shallowRef<MfaChallenge | null>(null)

const enrollment =
  shallowRef<EnrollmentChallenge | null>(null)

const requiresEnrollment = computed(() =>
  status.value === 'enroll_required'
)

  // 防止已取消的旧请求覆盖当前状态
  let requestVersion = 0

  const loading = computed(() =>
    status.value === 'authenticating' ||
    status.value === 'verifying'
  )

  const isAuthenticated = computed(() =>
    status.value === 'authenticated' &&
    session.value !== null &&
    store.hasValidSession()
  )

  const requiresTotp = computed(() =>
    status.value === 'mfa_required' ||
    status.value === 'verifying'
  )

  const username = computed(() =>
    challenge.value?.username ||
    session.value?.user.username ||
    ''
  )

  const currentUser = computed(() =>
    session.value?.user ?? null
  )

  function clearError() {
    error.value = ''
  }

  function getErrorMessage(err: unknown) {
    return err instanceof Error
      ? err.message
      : '认证请求失败，请稍后重试'
  }

  function completeAuthentication(
    result: AuthSession
  ) {
    store.setSession(result)
    challenge.value = null
    error.value = ''
    status.value = 'authenticated'
    enrollment.value = null
  }
  async function restoreSession(
  loader: () => Promise<AuthSession | null>
) {
  if (status.value !== 'anonymous') return

  const version = ++requestVersion

  status.value = 'authenticating'

  try {
    const result = await loader()

    if (version !== requestVersion) return

    if (result) {
      completeAuthentication(result)
    } else {
      status.value = 'anonymous'
    }
  } catch {
    if (version !== requestVersion) return

    store.clearSession()
    status.value = 'anonymous'
    error.value = '会话恢复失败，请重新登录'
  }
}

  // 第一阶段：LDAP 登录
  async function login(
    credentials: LoginCredentials
  ) {
    if (status.value !== 'anonymous' || Date.now() < lockedUntil.value) {
      return
    }

    clearError()

    if (
      !credentials.username.trim() ||
      !credentials.password
    ) {
      error.value = '请输入完整的账号和密码'
      return
    }

    const version = ++requestVersion

    status.value = 'authenticating'

    try {
      const result =
        await adapter.login(credentials)

      if (version !== requestVersion) return

if (result.type === 'enroll_required') {
  store.clearSession()
  enrollment.value = result.challenge
  challenge.value = result.challenge
  status.value = 'enroll_required'

} else if (result.type === 'mfa_required') {
  store.clearSession()
  enrollment.value = null
  challenge.value = result.challenge
  status.value = 'mfa_required'

} else {
  enrollment.value = null
  completeAuthentication(result.session)
}
    } catch (err) {
      if (version !== requestVersion) return

      store.clearSession()
      challenge.value = null
      applyLock(err)
      error.value = getErrorMessage(err)
      status.value = 'anonymous'
      enrollment.value = null
    }
  }

  // 第二阶段：TOTP 验证
  async function verifyTotp(code: string) {
    if (status.value !== 'mfa_required') {
      return
    }

    clearError()

    if (!/^\d{6}$/.test(code)) {
      error.value = '请输入六位数字验证码'
      return
    }

    const currentChallenge = challenge.value

    if (!currentChallenge) {
      backToLogin()
      error.value = '认证挑战不存在，请重新登录'
      return
    }

    if (
      Date.now() >= currentChallenge.expiresAt
    ) {
      backToLogin()
      error.value = '认证挑战已过期，请重新登录'
      return
    }

    const version = ++requestVersion

    status.value = 'verifying'

    try {
      const result =
        await adapter.verifyTotp(
          currentChallenge.challengeId,
          code
        )

      if (version !== requestVersion) return

      completeAuthentication(result)
    } catch (err) {
      if (version !== requestVersion) return

      // 后端在校验之前消费 password_token，失败后必须重新登录。
      backToLogin()
      applyLock(err)
      error.value = getErrorMessage(err) + '；请重新登录获取新的认证凭证'
    }
  }

const recoveryCodes = ref<string[]>([])
const enrollmentLoading = ref(false)

// 完成恢复码确认之前，只在内存中保留认证会话。
let pendingEnrollmentSession: AuthSession | null = null

async function activateEnrollment(code: string) {
  const current = enrollment.value

  if (
    !current ||
    status.value !== 'enroll_required' ||
    enrollmentLoading.value ||
    pendingEnrollmentSession
  ) return

  if (!current.challengeId) {
    backToLogin()
    error.value = '绑定凭证无效，请重新登录'
    return
  }

  if (Date.now() >= current.expiresAt) {
    backToLogin()
    error.value = '绑定凭证已过期，请重新登录'
    return
  }

  if (!/^\d{6}$/.test(code)) {
    error.value = '请输入六位动态验证码'
    return
  }

  const version = ++requestVersion

  enrollmentLoading.value = true
  error.value = ''

  try {
    const result = await authEndpoints.verifyEnrollment(
      current.challengeId,
      code
    )

    if (version !== requestVersion) return

    if (
      !Array.isArray(result.recoveryCodes) ||
      result.recoveryCodes.length !== 10 ||
      !result.recoveryCodes.every(
        item => typeof item === 'string' && item.length > 0
      )
    ) {
      throw new Error('绑定服务未返回完整恢复码')
    }

    pendingEnrollmentSession = result.session
    recoveryCodes.value = result.recoveryCodes
  } catch (err) {
    if (version !== requestVersion) return

    // 凭证已经使用或结果未知；不要再次提交旧凭证。
    backToLogin()
    applyLock(err)
      error.value = getErrorMessage(err) + '；请重新登录，如仍需绑定请扫描新二维码'
  } finally {
    if (version === requestVersion) {
      enrollmentLoading.value = false
    }
  }
}

function completeEnrollment() {
  const result = pendingEnrollmentSession
  if (status.value !== 'enroll_required' || !result) return

  pendingEnrollmentSession = null
  recoveryCodes.value = []

  if (Date.now() >= result.expiresAt) {
    backToLogin()
    error.value = '绑定已完成，但会话已过期，请重新登录'
    return
  }

  // 用户确认保存恢复码后，正式建立认证会话并进入工作台。
  completeAuthentication(result)
}

  // 取消二次认证，返回登录
  function backToLogin() {
    requestVersion++

    challenge.value = null
    store.clearSession()
    error.value = ''
    status.value = 'anonymous'

    enrollment.value = null
    recoveryCodes.value = []
    pendingEnrollmentSession = null
    enrollmentLoading.value = false
  }

  // 清除前端认证状态
  function logout() {
    backToLogin()
  }

  function checkSession(): boolean {
    if (
      status.value !== 'authenticated'
    ) {
      return false
    }
    if (!store.hasValidSession()) {
      backToLogin()
      error.value =
        '登录会话已过期，请重新登录'
      return false
    }
    return true
  }

  watch(
    store.session,
    (current, previous) => {
      if (
        previous &&
        !current &&
        status.value === 'authenticated'
      ) {
        requestVersion++
        challenge.value = null
        status.value = 'anonymous'
      }
    },

    {
      flush: 'sync'
    }
  )

  return {
    lockSeconds,
    recoveryCodes,
    enrollmentLoading,
    activateEnrollment,
    completeEnrollment,
    restoreSession,
    requiresEnrollment,
    enrollment,
    status,
    error,
    loading,
    isAuthenticated,
    requiresTotp,
    username,
    currentUser,

    login,
    verifyTotp,
    backToLogin,
    logout,
    checkSession,
    clearError
  }
}