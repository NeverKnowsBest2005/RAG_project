
import {
  createRequestScope
} from '../src/auth/requestScope'

async function runTests() {
  const lines: string[] = []

  let passed = 0
  let failed = 0

  function test(
    name: string,
    condition: boolean
  ) {
    if (condition) {
      passed++
      lines.push(`PASS  ${name}`)
    } else {
      failed++
      lines.push(`FAIL  ${name}`)
    }
  }

  const scope = createRequestScope()

  const a = scope.capture()

  test(
    '初始请求有效',
    scope.isCurrent(a)
  )

  test(
    '同一生命周期编号一致',
    scope.capture() === a
  )

  scope.invalidate()

  test(
    '退出后旧请求失效',
    !scope.isCurrent(a)
  )

  const b = scope.capture()

  test(
    '新用户请求有效',
    scope.isCurrent(b)
  )

  test(
    '新旧用户生命周期不同',
    a !== b
  )

  scope.invalidate()

  test(
    '再次退出使新请求失效',
    !scope.isCurrent(b)
  )

  test(
    '更早的请求不会恢复有效',
    !scope.isCurrent(a)
  )

  // 模拟异步响应延迟返回
  const asyncScope = createRequestScope()

  let workspaceData = '用户 A 的数据'

  const oldVersion = asyncScope.capture()

  const oldRequest = new Promise<void>(
    resolve => {
      setTimeout(() => {
        if (
          asyncScope.isCurrent(oldVersion)
        ) {
          workspaceData = '用户 A 的旧响应'
        }

        resolve()
      }, 100)
    }
  )

  // 模拟退出并登录用户 B
  asyncScope.invalidate()

  workspaceData = '用户 B 的数据'

  const newVersion = asyncScope.capture()

  await oldRequest

  test(
    '延迟返回的旧响应不能覆盖新用户数据',
    workspaceData === '用户 B 的数据'
  )

  if (asyncScope.isCurrent(newVersion)) {
    workspaceData = '用户 B 的新响应'
  }

  test(
    '新用户响应可以正常更新数据',
    workspaceData === '用户 B 的新响应'
  )

  const isolatedScope = createRequestScope()
  const isolatedVersion = isolatedScope.capture()

  asyncScope.invalidate()

  test(
    '不同生命周期实例相互隔离',
    isolatedScope.isCurrent(isolatedVersion)
  )

  lines.push('')
  lines.push(
    `测试完成：${passed} 通过，${failed} 失败`
  )

  const output = document.getElementById('result')

  if (output) {
    output.textContent = lines.join('\n')
  }

  console.log(lines.join('\n'))
}

if (import.meta.env.DEV) {
  void runTests()
}