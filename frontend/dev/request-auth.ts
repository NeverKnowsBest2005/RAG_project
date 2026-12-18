
import {
  createSessionStore,
  authSessionStore
} from '../src/auth/session'

import {
  createRequestAuth,
  RequestAuthError
} from '../src/auth/requestAuth'

import type {
  AuthSession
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

  function isBlocked(action: () => unknown) {
    try {
      action()
      return false
    } catch (error) {
      return error instanceof RequestAuthError
    }
  }

  const store = createSessionStore()

  const demo = createRequestAuth(
    store,
    false,
    'u_demo'
  )

  const secure = createRequestAuth(
    store,
    true,
    'u_demo'
  )

  // 一、演示模式
  const demoHeaders = demo.buildAuthHeaders()

  test(
    '演示模式使用默认用户 ID',
    demoHeaders.get('X-User-Id') === 'u_demo'
  )

  test(
    '演示模式不携带访问令牌',
    !demoHeaders.has('Authorization')
  )

  test(
    '演示模式无需认证会话',
    demo.getCurrentUserId() === 'u_demo'
  )

  // 二、认证模式未登录
  test(
    '未登录时拒绝生成认证请求头',
    isBlocked(() => secure.buildAuthHeaders())
  )

  test(
    '未登录时不回退到演示用户',
    isBlocked(() => secure.getCurrentUserId())
  )

  // 三、设置独立模拟会话
  const mockSession: AuthSession = {
    user: {
      id: 'mock-auth-user',
      username: 'test_user',
      displayName: '测试用户',
      roles: ['user']
    },

    accessToken: 'MOCK_HEADER_TEST_ONLY',

    expiresAt: Date.now() + 60000
  }

  store.setSession(mockSession)

  const authHeaders = secure.buildAuthHeaders()

  test(
    '认证模式正确携带用户 ID',
    authHeaders.get('X-User-Id') ===
      'mock-auth-user'
  )

  test(
    '认证模式正确携带 Bearer Token',
    authHeaders.get('Authorization') ===
      'Bearer MOCK_HEADER_TEST_ONLY'
  )

  test(
    '认证模式正确获取当前用户',
    secure.getCurrentUserId() ===
      'mock-auth-user'
  )

  // 四、请求头合并与覆盖
  const mergedHeaders = secure.buildAuthHeaders({
    'Content-Type': 'application/json',
    'X-Custom-Header': 'custom-value',
    'X-User-Id': 'wrong-user',
    'Authorization': 'Bearer old-token'
  })

  test(
    '保留原有 Content-Type',
    mergedHeaders.get('Content-Type') ===
      'application/json'
  )

  test(
    '保留自定义业务请求头',
    mergedHeaders.get('X-Custom-Header') ===
      'custom-value'
  )

  test(
    '覆盖错误用户身份',
    mergedHeaders.get('X-User-Id') ===
      'mock-auth-user'
  )

  test(
    '覆盖旧访问令牌',
    mergedHeaders.get('Authorization') ===
      'Bearer MOCK_HEADER_TEST_ONLY'
  )

  test(
    '不主动设置上传 Content-Type',
    !secure.buildAuthHeaders().has('Content-Type')
  )

  // 五、模式隔离
  test(
    '演示模式不使用认证用户身份',
    demo.getCurrentUserId() === 'u_demo'
  )

  test(
    '演示模式清除旧认证请求头',
    !demo.buildAuthHeaders({
      Authorization: 'Bearer old-token'
    }).has('Authorization')
  )

  test(
    '独立测试不污染正式全局会话',
    authSessionStore.session.value === null
  )

  // 六、退出登录
  store.clearSession()

  test(
    '清除会话后拒绝认证请求',
    isBlocked(() => secure.buildAuthHeaders())
  )

  test(
    '清除会话不影响演示模式',
    demo.getCurrentUserId() === 'u_demo'
  )

  // 七、会话自然过期
  store.setSession({
    ...mockSession,
    expiresAt: Date.now() + 1000
  })

  await new Promise<void>(resolve =>
    setTimeout(resolve, 1500)
  )

  test(
    '过期会话无法生成认证请求头',
    isBlocked(() => secure.buildAuthHeaders())
  )

  test(
    '过期会话不回退到演示身份',
    isBlocked(() => secure.getCurrentUserId())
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