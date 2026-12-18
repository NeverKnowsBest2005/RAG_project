
import {
  createSessionStore,
  authSessionStore
} from '../src/auth/session'

import {
  createAuthGuard
} from '../src/auth/authGuard'

import {
  useAuth
} from '../src/auth/useAuth'

import type {
  AuthSession,
  AuthAdapter
} from '../src/auth/types'

async function runTests() {
  let passed = 0
  let failed = 0

  const lines: string[] = []

  function test(
    name: string,
    condition: boolean
  ) {
    const message = condition
      ? `PASS: ${name}`
      : `FAIL: ${name}`

    lines.push(message)

    if (condition) {
      passed++
      console.log(message)
    } else {
      failed++
      console.error(message)
    }
  }

  const store = createSessionStore()

  const secure = createAuthGuard(store, true)

  const demo = createAuthGuard(store, false)

  function makeSession(
    userId: string,
    duration = 60000
  ): AuthSession {
    return {
      user: {
        id: userId,
        username: userId,
        displayName: '模拟测试用户',
        roles: ['user']
      },

      accessToken: 'MOCK_GUARD_TEST_ONLY',

      expiresAt: Date.now() + duration
    }
  }

  // 一、初始状态

  test(
    '认证模式未登录时拒绝访问',
    !secure.checkSession()
  )

  test(
    '演示模式允许正常访问',
    demo.checkSession()
  )

  // 二、有效会话

  const sessionA = makeSession('user-a')

  store.setSession(sessionA)

  test(
    '有效会话允许访问',
    secure.checkSession()
  )

  // 三、HTTP 状态码

  test(
    'HTTP 200 不触发认证失效',
    !secure.handleHttpStatus(200, sessionA)
  )

  test(
    'HTTP 403 不触发退出登录',
    !secure.handleHttpStatus(403, sessionA)
  )

  test(
    'HTTP 500 不触发退出登录',
    !secure.handleHttpStatus(500, sessionA)
  )

  test(
    '非 401 响应保留有效会话',
    store.hasValidSession()
  )

  test(
    '演示模式忽略 HTTP 401',
    !demo.handleHttpStatus(401, sessionA)
  )

  test(
    '演示模式不会清除会话',
    store.hasValidSession()
  )

  test(
    '认证模式 HTTP 401 触发失效',
    secure.handleHttpStatus(401, sessionA)
  )

  test(
    'HTTP 401 后会话被清除',
    store.session.value === null
  )

  test(
    'HTTP 401 后显示失效原因',
    secure.failureMessage.value.includes(
      '登录凭证已失效'
    )
  )

  test(
    '重复 HTTP 401 不重复处理',
    !secure.handleHttpStatus(401, sessionA)
  )

  // 四、旧请求保护

  const sessionB = makeSession('user-b')

  store.setSession(sessionB)

  secure.clearFailure()

  test(
    '旧会话 HTTP 401 不影响新会话',
    !secure.handleHttpStatus(401, sessionA)
  )

  test(
    '新会话身份保持不变',
    store.getUserId() === 'user-b'
  )

  test(
    '失效提示可以清除',
    secure.failureMessage.value === ''
  )

  // 五、会话自然过期

  store.setSession(
    makeSession('short-user', 1000)
  )

  await new Promise<void>(resolve =>
    setTimeout(resolve, 1500)
  )

  test(
    '自然过期后拒绝访问',
    !secure.checkSession()
  )

  test(
    '自然过期后自动清除会话',
    store.session.value === null
  )

  test(
    '自然过期后提示重新登录',
    secure.failureMessage.value.includes(
      '登录会话已过期'
    )
  )

  // 六、认证状态机联动

  const mockAdapter: AuthAdapter = {
    async login() {
      return {
        type: 'authenticated',
        session: makeSession('guard-user')
      }
    },

    async verifyTotp() {
      throw new Error('本测试不需要 TOTP')
    }
  }

  const auth = useAuth(mockAdapter, store)

  await auth.login({
    username: 'guard-user',
    password: 'mock-password'
  })

  test(
    '模拟登录后认证状态正常',
    auth.isAuthenticated.value
  )

  const activeSession = store.session.value

  secure.handleHttpStatus(
    401,
    activeSession
  )

  test(
    '外部清除会话后认证状态自动更新',
    !auth.isAuthenticated.value &&
    auth.status.value === 'anonymous'
  )

  test(
    '独立测试不污染正式全局会话',
    authSessionStore.session.value === null
  )

  const summary =
    `测试完成：${passed} 通过，${failed} 失败`

  lines.push('', summary)

  console.log(summary)

  const result = document.getElementById('result')

  if (result) {
    result.textContent = lines.join('\n')

    result.style.color =
      failed === 0 ? 'green' : 'red'
  }
}

if (import.meta.env.DEV) {
  void runTests()
}