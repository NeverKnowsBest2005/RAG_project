
<script setup lang="ts">
import { ref, computed, onBeforeUnmount } from 'vue'

import { createSessionStore } from '../src/auth/session'
import { createRequestAuth } from '../src/auth/requestAuth'
import { createAuthGuard } from '../src/auth/authGuard'
import { createRequestScope } from '../src/auth/requestScope'

import {
  createPermissionManager,
  PERMISSIONS
} from '../src/auth/permissions'

import type { AuthSession } from '../src/auth/types'

// 独立测试实例，不使用正式应用的全局会话
const store = createSessionStore()
const guard = createAuthGuard(store, true)
const requestAuth = createRequestAuth(store, true)
const scope = createRequestScope()
const permissions = createPermissionManager(store, true)

const logs = ref<string[]>([])
const messages = ref<string[]>([])
const memory = ref<string[]>([])
const sessions = ref<string[]>([])

const loading = ref(false)
const running = ref(false)

const passed = ref(0)
const failed = ref(0)

const currentUser = store.currentUser

const userLabel = computed(() =>
  currentUser.value?.displayName || '未登录'
)

const permissionCount = computed(() =>
  permissions.getPermissions().length
)

const canDelete = computed(() =>
  permissions.hasPermission(
    PERMISSIONS.DOCUMENT_DELETE
  )
)

let mounted = true

function delay(ms: number) {
  return new Promise<void>(
    resolve => setTimeout(resolve, ms)
  )
}

function log(message: string) {
  if (!mounted) return
  logs.value.push(message)
}

function test(name: string, condition: boolean) {
  if (!mounted) return

  if (condition) {
    passed.value++
    log(`PASS  ${name}`)
  } else {
    failed.value++
    log(`FAIL  ${name}`)
  }
}

function createUser(
  name: 'a' | 'b',
  expiresIn = 600000
): AuthSession {
  return {
    user: {
      id: `isolation-user-${name}`,
      username: `test_${name}`,
      displayName: `测试用户 ${name.toUpperCase()}`,
      roles: name === 'a'
        ? ['admin']
        : ['user']
    },

    accessToken: `MOCK_ISOLATION_ONLY_${name}`,

    expiresAt: Date.now() + expiresIn
  }
}

function clearWorkspace() {
  scope.invalidate()

  messages.value = []
  memory.value = []
  sessions.value = []
  loading.value = false
}

function logout() {
  clearWorkspace()
  store.clearSession()
}

function login(name: 'a' | 'b') {
  logout()
  guard.clearFailure()

  store.setSession(createUser(name))

  const label = name.toUpperCase()

  messages.value = [`用户 ${label} 的消息`]
  memory.value = [`用户 ${label} 的个人记忆`]
  sessions.value = [`用户 ${label} 的历史会话`]

  log(`EVENT 用户 ${label} 登录`)
}

async function simulateResponse(
  type: 'chat' | 'memory' | 'session',
  value: string,
  duration: number
): Promise<boolean> {
  const version = scope.capture()
  const requestSession = store.session.value

  await delay(duration)

  if (
    !mounted ||
    !scope.isCurrent(version) ||
    !store.hasValidSession() ||
    store.session.value !== requestSession
  ) {
    log(`BLOCK 已拦截旧响应：${value}`)
    return false
  }

  if (type === 'chat') {
    messages.value.push(value)
  }

  if (type === 'memory') {
    memory.value.push(value)
  }

  if (type === 'session') {
    sessions.value.push(value)
  }

  return true
}

async function runTests() {
  if (running.value) return

  running.value = true

  logs.value = []
  passed.value = 0
  failed.value = 0

  try {
    // ===== 用户 A 登录 =====

    login('a')

    const sessionA = store.session.value

    test(
      '用户 A 身份正确',
      requestAuth.getCurrentUserId() ===
        'isolation-user-a'
    )

    test(
      '用户 A 拥有管理员权限',
      canDelete.value
    )

    test(
      '管理员拥有 8 项权限',
      permissionCount.value === 8
    )

    const headersA =
      requestAuth.buildAuthHeaders()

    test(
      '用户 A 请求头身份正确',
      headersA.get('X-User-Id') ===
        'isolation-user-a'
    )

    test(
      '用户 A 使用自己的 Token',
      headersA.get('Authorization') ===
        'Bearer MOCK_ISOLATION_ONLY_a'
    )

    // 模拟 A 的三个慢速业务请求
    const oldChat = simulateResponse(
      'chat',
      '用户 A 的迟到聊天响应',
      600
    )

    const oldMemory = simulateResponse(
      'memory',
      '用户 A 的迟到记忆响应',
      700
    )

    const oldSessions = simulateResponse(
      'session',
      '用户 A 的迟到会话响应',
      800
    )

    // 模拟 A 的旧请求 finally 回调
    const oldVersion = scope.capture()

    loading.value = true

    const oldFinally = delay(500).then(() => {
      if (
        mounted &&
        scope.isCurrent(oldVersion)
      ) {
        loading.value = false
      }
    })

    await delay(150)

    if (!mounted) return

    // ===== 用户 A 退出 =====

    logout()

    log('EVENT 用户 A 退出登录')

    test(
      '退出后认证会话清空',
      store.session.value === null
    )

    test(
      '退出后聊天消息清空',
      messages.value.length === 0
    )

    test(
      '退出后个人记忆清空',
      memory.value.length === 0
    )

    test(
      '退出后历史会话清空',
      sessions.value.length === 0
    )

    test(
      '退出后旧请求生命周期失效',
      !scope.isCurrent(oldVersion)
    )

    test(
      '退出后不再拥有业务权限',
      permissionCount.value === 0
    )

    let rejected = false

    try {
      requestAuth.buildAuthHeaders()
    } catch {
      rejected = true
    }

    test(
      '匿名用户无法生成认证请求头',
      rejected
    )

    // ===== 用户 B 登录 =====

    login('b')

    const sessionB = store.session.value

    loading.value = true

    test(
      '用户 B 身份正确',
      requestAuth.getCurrentUserId() ===
        'isolation-user-b'
    )

    test(
      '普通用户没有删除文档权限',
      !canDelete.value
    )

    test(
      '普通用户拥有 5 项权限',
      permissionCount.value === 5
    )

    const headersB =
      requestAuth.buildAuthHeaders()

    test(
      '用户 B 请求头身份正确',
      headersB.get('X-User-Id') ===
        'isolation-user-b'
    )

    test(
      '用户 B 不会复用用户 A 的 Token',
      headersB.get('Authorization') ===
        'Bearer MOCK_ISOLATION_ONLY_b'
    )

    // ===== 模拟 A 的旧响应返回 =====

    const stale401 = guard.handleHttpStatus(
      401,
      sessionA
    )

    test(
      '用户 A 的旧 401 不会使 B 退出',
      !stale401 &&
        store.session.value === sessionB
    )

    const results = await Promise.all([
      oldChat,
      oldMemory,
      oldSessions
    ])

    await oldFinally

    if (!mounted) return

    test(
      '旧聊天响应被拦截',
      results[0] === false
    )

    test(
      '旧个人记忆响应被拦截',
      results[1] === false
    )

    test(
      '旧历史会话响应被拦截',
      results[2] === false
    )

    test(
      '旧 finally 不会关闭 B 的加载状态',
      loading.value
    )

    test(
      'B 的聊天消息没有受到污染',
      messages.value.every(
        item => !item.includes('用户 A')
      )
    )

    test(
      'B 的个人记忆没有受到污染',
      memory.value.every(
        item => !item.includes('用户 A')
      )
    )

    test(
      'B 的历史会话没有受到污染',
      sessions.value.every(
        item => !item.includes('用户 A')
      )
    )

    // ===== 验证 B 的新请求 =====

    const newResponse = await simulateResponse(
      'chat',
      '用户 B 的新聊天响应',
      200
    )

    if (!mounted) return

    test(
      'B 的新请求能够正常更新数据',
      newResponse &&
        messages.value.includes(
          '用户 B 的新聊天响应'
        )
    )

    loading.value = false

    // ===== 当前用户收到 403 =====

    guard.handleHttpStatus(403, sessionB)

    test(
      '当前用户收到 403 不会退出',
      store.session.value === sessionB
    )

    // ===== 当前用户收到 401 =====

    const invalidated = guard.handleHttpStatus(
      401,
      sessionB
    )

    // 测试环境模拟正式 App 的清理行为
    if (invalidated) {
      clearWorkspace()
    }

    test(
      '当前用户收到 401 后会话失效',
      invalidated &&
        store.session.value === null
    )

    test(
      '401 后工作台数据全部清空',
      messages.value.length === 0 &&
        memory.value.length === 0 &&
        sessions.value.length === 0
    )

    // ===== 会话过期测试 =====

    store.setSession(createUser('b', 500))

    messages.value = ['即将过期的用户消息']

    await delay(700)

    if (!mounted) return

    const valid = guard.checkSession()

    if (!valid) {
      clearWorkspace()
    }

    test(
      '过期会话无法继续访问',
      !valid &&
        store.session.value === null
    )

    test(
      '过期后工作台状态清空',
      messages.value.length === 0
    )

    log('')
    log(
      `测试完成：${passed.value} 通过，${failed.value} 失败`
    )

  } catch (error) {
    failed.value++

    log(
      `FAIL 测试异常：${
        error instanceof Error
          ? error.message
          : String(error)
      }`
    )

  } finally {
    if (mounted) {
      running.value = false
      loading.value = false
    }
  }
}

onBeforeUnmount(() => {
  mounted = false
  logout()
})
</script>

<template>
  <div class="test-page">
    <header class="page-header">
      <div>
        <div class="dev-label">DEV ONLY</div>
        <h1>双用户数据隔离测试</h1>
        <p>实验四 · S1-04-E</p>
      </div>

      <button
        :disabled="running"
        @click="runTests"
      >
        {{ running ? '正在测试…' : '运行全部测试' }}
      </button>
    </header>

    <div class="notice">
      本页面使用独立模拟会话，不连接真实业务 API，
      不影响正式应用的用户状态。
    </div>

    <div class="metrics">
      <article>
        <span>当前用户</span>
        <strong>{{ userLabel }}</strong>
      </article>

      <article>
        <span>业务权限</span>
        <strong>{{ permissionCount }}</strong>
      </article>

      <article>
        <span>通过</span>
        <strong class="green">{{ passed }}</strong>
      </article>

      <article>
        <span>失败</span>
        <strong class="red">{{ failed }}</strong>
      </article>
    </div>

    <div class="workspace">
      <section>
        <h3>聊天消息</h3>

        <p v-if="!messages.length">暂无数据</p>

        <p v-for="item in messages" :key="item">
          {{ item }}
        </p>
      </section>

      <section>
        <h3>个人记忆</h3>

        <p v-if="!memory.length">暂无数据</p>

        <p v-for="item in memory" :key="item">
          {{ item }}
        </p>
      </section>

      <section>
        <h3>历史会话</h3>

        <p v-if="!sessions.length">暂无数据</p>

        <p v-for="item in sessions" :key="item">
          {{ item }}
        </p>
      </section>
    </div>

    <div class="status">
      请求状态：{{ loading ? '加载中' : '空闲' }}
      · 删除文档权限：{{ canDelete ? '允许' : '禁止' }}
    </div>

    <section class="log-panel">
      <h2>测试日志</h2>

      <div
        v-for="(line, index) in logs"
        :key="index"
        :class="{
          green: line.startsWith('PASS'),
          red: line.startsWith('FAIL'),
          amber: line.startsWith('BLOCK')
        }"
      >
        {{ line }}
      </div>
    </section>
  </div>
</template>

<style scoped>
.test-page {
  max-width: 1100px;
  margin: 0 auto;
  padding: 32px;
  color: #1e293b;
  font-family: system-ui, sans-serif;
}

.page-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
}

.dev-label {
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 2px;
  color: #2563eb;
}

h1 {
  margin: 8px 0;
  font-size: 28px;
}

p {
  color: #64748b;
  font-size: 14px;
}

button {
  padding: 12px 20px;
  border: none;
  border-radius: 9px;
  background: #2563eb;
  color: white;
  cursor: pointer;
}

button:disabled {
  opacity: 0.6;
  cursor: wait;
}

.notice {
  margin: 24px 0;
  padding: 16px;
  border: 1px solid #bfdbfe;
  border-radius: 10px;
  background: #eff6ff;
  color: #1e40af;
  font-size: 14px;
}

.metrics,
.workspace {
  display: grid;
  gap: 16px;
  margin: 20px 0;
}

.metrics {
  grid-template-columns: repeat(4, 1fr);
}

.workspace {
  grid-template-columns: repeat(3, 1fr);
}

.metrics article,
.workspace section {
  padding: 20px;
  background: white;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
}

.metrics span {
  display: block;
  font-size: 13px;
  color: #64748b;
  margin-bottom: 12px;
}

.metrics strong {
  font-size: 24px;
}

.status {
  padding: 12px;
  color: #64748b;
  font-size: 14px;
}

.log-panel {
  margin-top: 20px;
  padding: 24px;
  border-radius: 12px;
  background: #0f172a;
  color: #e2e8f0;
  font-family: monospace;
  font-size: 13px;
  line-height: 1.9;
  overflow-wrap: anywhere;
}

.log-panel h2 {
  margin-top: 0;
  font-size: 18px;
}

.green {
  color: #16a34a;
}

.red {
  color: #dc2626;
}

.log-panel .green {
  color: #4ade80;
}

.log-panel .red {
  color: #f87171;
}

.amber {
  color: #fbbf24;
}

@media (max-width: 700px) {
  .metrics,
  .workspace {
    grid-template-columns: repeat(2, 1fr);
  }

  .page-header {
    align-items: flex-start;
    flex-direction: column;
  }

  .test-page {
    padding: 16px;
  }
}
</style>