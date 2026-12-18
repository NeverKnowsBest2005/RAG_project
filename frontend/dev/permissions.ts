
import {
  createSessionStore,
  authSessionStore
} from '../src/auth/session'

import {
  PERMISSIONS as P,
  createPermissionManager,
  PermissionDeniedError,
  getRoleLabel
} from '../src/auth/permissions'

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

  const store = createSessionStore()

  const secure =
    createPermissionManager(store, true)

  const demo =
    createPermissionManager(store, false)

  function setRoles(
    roles: string[],
    duration = 60000
  ) {
    const session: AuthSession = {
      user: {
        id: 'rbac-test-user',
        username: 'test_user',
        displayName: '权限测试用户',
        roles
      },

      accessToken: 'MOCK_RBAC_TEST_ONLY',

      expiresAt: Date.now() + duration
    }

    store.setSession(session)
  }

  // 一、未登录与演示模式

  test(
    '未登录时没有任何业务权限',
    secure.getPermissions().length === 0
  )

  test(
    '未登录时不能使用问答',
    !secure.hasPermission(P.CHAT_USE)
  )

  test(
    '演示模式保留全部实验功能',
    demo.getPermissions().length ===
      Object.values(P).length
  )

  // 二、普通用户

  setRoles(['user'])

  test(
    '普通用户可以使用智能问答',
    secure.hasPermission(P.CHAT_USE)
  )

  test(
    '普通用户可以查看知识库',
    secure.hasPermission(P.KB_READ)
  )

  test(
    '普通用户可以下载文档',
    secure.hasPermission(P.DOCUMENT_DOWNLOAD)
  )

  test(
    '普通用户不能上传文档',
    !secure.hasPermission(P.DOCUMENT_UPLOAD)
  )

  test(
    '普通用户不能重新索引',
    !secure.hasPermission(P.DOCUMENT_REINDEX)
  )

  test(
    '普通用户不能删除文档',
    !secure.hasPermission(P.DOCUMENT_DELETE)
  )

  // 三、编辑者

  setRoles(['editor'])

  test(
    '编辑者继承普通用户权限',
    secure.hasPermission(P.CHAT_USE)
  )

  test(
    '编辑者可以上传文档',
    secure.hasPermission(P.DOCUMENT_UPLOAD)
  )

  test(
    '编辑者可以重新索引',
    secure.hasPermission(P.DOCUMENT_REINDEX)
  )

  test(
    '编辑者不能删除文档',
    !secure.hasPermission(P.DOCUMENT_DELETE)
  )

  // 四、管理员

  setRoles(['admin'])

  test(
    '管理员拥有全部已定义权限',
    secure.getPermissions().length ===
      Object.values(P).length
  )

  test(
    '管理员可以删除文档',
    secure.hasPermission(P.DOCUMENT_DELETE)
  )

  // 五、多角色权限

  setRoles(['user', 'editor'])

  test(
    '多角色权限正确合并',
    secure.hasPermission(P.CHAT_USE) &&
    secure.hasPermission(P.DOCUMENT_UPLOAD)
  )

  test(
    '多角色权限不会重复',
    secure.getPermissions().length ===
      new Set(secure.getPermissions()).size
  )

  test(
    '任意权限判断正确',
    secure.hasAnyPermission([
      P.DOCUMENT_DELETE,
      P.DOCUMENT_UPLOAD
    ])
  )

  test(
    '全部权限判断正确',
    secure.hasAllPermissions([
      P.CHAT_USE,
      P.DOCUMENT_UPLOAD
    ])
  )

  test(
    '缺少一项权限时全部判断失败',
    !secure.hasAllPermissions([
      P.CHAT_USE,
      P.DOCUMENT_DELETE
    ])
  )

  test(
    '空权限集合默认拒绝',
    !secure.hasAllPermissions([])
  )

  // 六、未知角色

  setRoles(['unknown-role'])

  test(
    '未知角色没有任何权限',
    secure.getPermissions().length === 0
  )

  setRoles(['constructor', '__proto__'])

  test(
    '特殊角色名称不能获得权限',
    secure.getPermissions().length === 0
  )

  // 七、操作权限拦截

  setRoles(['user'])

  let blocked = false

  try {
    secure.requirePermission(
      P.DOCUMENT_DELETE
    )
  } catch (error) {
    blocked =
      error instanceof PermissionDeniedError &&
      error.status === 403
  }

  test(
    '无权限操作抛出权限异常',
    blocked
  )

  let allowed = true

  try {
    secure.requirePermission(P.CHAT_USE)
  } catch {
    allowed = false
  }

  test(
    '有权限操作可以正常执行',
    allowed
  )

  // 八、角色名称

  test(
    '角色中文名称正确',
    getRoleLabel('admin') === '管理员'
  )

  test(
    '未知角色显示安全默认名称',
    getRoleLabel('unknown') === '未知角色'
  )

  // 九、会话失效

  store.clearSession()

  test(
    '退出登录后权限全部清除',
    secure.getPermissions().length === 0
  )

  setRoles(['admin'], 1000)

  await new Promise<void>(resolve =>
    setTimeout(resolve, 1500)
  )

  test(
    '过期管理员会话没有管理权限',
    !secure.hasPermission(P.DOCUMENT_DELETE)
  )

  test(
    '过期会话不影响演示模式',
    demo.hasPermission(P.DOCUMENT_UPLOAD)
  )

  test(
    '模拟角色不污染正式全局会话',
    authSessionStore.session.value === null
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
}

if (import.meta.env.DEV) {
  void runTests()
}