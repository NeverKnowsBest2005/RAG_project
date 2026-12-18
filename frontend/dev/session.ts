
import {
  createSessionStore,
  authSessionStore
} from '../src/auth/session'

import type {
  AuthSession
} from '../src/auth/types'

function runTests() {
  const store = createSessionStore()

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

  // 独立模拟会话
  const mockSession: AuthSession = {
    user: {
      id: 'mock-user-001',
      username: 'test_user',
      displayName: '测试用户',
      roles: ['user', 'editor']
    },

    accessToken: 'MOCK_SESSION_TEST_ONLY',

    expiresAt: Date.now() + 60000
  }

  // 1. 初始状态
  test(
    '初始状态不存在有效会话',
    !store.hasValidSession()
  )

  test(
    '初始状态无法获取 Token',
    store.getAccessToken() === null
  )

  test(
    '初始状态无法获取用户 ID',
    store.getUserId() === null
  )

  // 2. 设置会话
  store.setSession(mockSession)

  test(
    '成功保存认证会话',
    store.hasValidSession()
  )

  test(
    '正确获取访问令牌',
    store.getAccessToken() ===
      mockSession.accessToken
  )

  test(
    '正确获取用户 ID',
    store.getUserId() === 'mock-user-001'
  )

  test(
    '正确获取用户名',
    store.currentUser.value?.username ===
      'test_user'
  )

  // 3. 角色判断
  test(
    '拥有 user 角色',
    store.hasRole('user')
  )

  test(
    '拥有 editor 角色',
    store.hasRole('editor')
  )

  test(
    '不拥有 admin 角色',
    !store.hasRole('admin')
  )

  test(
    '任意角色匹配成功',
    store.hasAnyRole(['admin', 'editor'])
  )

  test(
    '任意角色匹配失败',
    !store.hasAnyRole(['admin', 'auditor'])
  )

  // 4. 独立实例隔离
  test(
    'Mock 会话不影响正式全局会话',
    authSessionStore.session.value === null
  )

  const anotherStore = createSessionStore()

  test(
    '不同会话实例相互隔离',
    !anotherStore.hasValidSession()
  )

  // 5. 拒绝已过期会话
  let expiredRejected = false

  try {
    store.setSession({
      ...mockSession,
      expiresAt: Date.now() - 1000
    })
  } catch {
    expiredRejected = true
  }

  test(
    '拒绝设置已过期会话',
    expiredRejected
  )

  // 6. 拒绝空 Token
  let emptyTokenRejected = false

  try {
    store.setSession({
      ...mockSession,
      accessToken: ''
    })
  } catch {
    emptyTokenRejected = true
  }

  test(
    '拒绝空访问令牌',
    emptyTokenRejected
  )

  // 7. 清除会话
  store.clearSession()

  test(
    '清除会话后认证失效',
    !store.hasValidSession()
  )

  test(
    '清除会话后 Token 不存在',
    store.getAccessToken() === null
  )

  test(
    '清除会话后用户不存在',
    store.currentUser.value === null
  )

  test(
    '清除会话后角色权限失效',
    !store.hasRole('user')
  )


  const summary =
    `测试完成：${passed} 通过，${failed} 失败`

  lines.push('', summary)

  console.log(summary)

  const result =
    document.getElementById('result')

  if (result) {
    result.textContent = lines.join('\n')
    result.style.color =
      failed === 0 ? 'green' : 'red'
  }

  // ========== 会话自然过期测试 ==========
  const shortStore = createSessionStore()

  shortStore.setSession({
    ...mockSession,
    expiresAt: Date.now() + 1000
  })

  console.log('正在等待测试会话过期...')

  if (result) {
    result.textContent +=
      '\n\n正在等待测试会话过期...'
  }

  setTimeout(() => {
    const expired =
      shortStore.getAccessToken() === null &&
      shortStore.getUserId() === null &&
      !shortStore.hasValidSession() &&
      !shortStore.hasRole('user')

    const message = expired
      ? 'PASS: 会话自然过期后访问凭证失效'
      : 'FAIL: 会话过期检测异常'

    if (expired) {
      console.log(message)
    } else {
      console.error(message)
    }

    // 同时将异步测试结果显示在网页中
    if (result) {
      result.textContent += '\n' + message

      if (!expired) {
        result.style.color = 'red'
      }
    }
  }, 1500)
}

if (import.meta.env.DEV) {
  runTests()
}