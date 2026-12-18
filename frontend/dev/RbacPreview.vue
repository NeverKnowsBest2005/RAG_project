
<script setup lang="ts">
import { ref, computed, watch } from 'vue'

import UserIdentity
  from '../src/components/UserIdentity.vue'

import PermissionGate
  from '../src/components/PermissionGate.vue'

import {
  createSessionStore
} from '../src/auth/session'

import {
  PERMISSIONS as P,
  createPermissionManager
} from '../src/auth/permissions'

const selectedRole = ref('user')

const store = createSessionStore()

const secureManager =
  createPermissionManager(store, true)

const demoManager =
  createPermissionManager(store, false)

const demoMode = computed(() =>
  selectedRole.value === 'demo'
)

const manager = computed(() =>
  demoMode.value
    ? demoManager
    : secureManager
)

const currentUser = store.currentUser

const actions = [
  { label: '智能问答', permission: P.CHAT_USE },

  { label: '历史会话', permission: P.SESSION_MANAGE },

  { label: '知识库查看', permission: P.KB_READ },

  { label: '文档下载', permission: P.DOCUMENT_DOWNLOAD },

  { label: '文档上传', permission: P.DOCUMENT_UPLOAD },

  { label: '重新索引', permission: P.DOCUMENT_REINDEX },

  { label: '删除文档', permission: P.DOCUMENT_DELETE },

  { label: '个人记忆', permission: P.MEMORY_MANAGE }
]

const allowedCount = computed(() =>
  manager.value.getPermissions().length
)

const result = ref('')

function applyRole(role: string) {
  result.value = ''

  store.clearSession()

  if (
    role === 'anonymous' ||
    role === 'demo'
  ) {
    return
  }

  store.setSession({
    user: {
      id: `mock-${role}`,
      username: `test_${role}`,
      displayName: '模拟测试用户',
      roles: [role]
    },

    accessToken: 'MOCK_RBAC_PREVIEW_ONLY',

    expiresAt: Date.now() + 600000
  })
}

watch(
  selectedRole,
  applyRole,
  { immediate: true }
)

function simulateAction(
  action: typeof actions[number]
) {
  try {
    manager.value.requirePermission(
      action.permission
    )

    result.value =
      `模拟操作成功：${action.label}`
  } catch {
    result.value =
      `权限不足：${action.label}`
  }
}
</script>

<template>
  <main class="preview-page">
    <div class="dev-banner">
      DEV ONLY · RBAC 角色权限模拟测试
    </div>

    <section class="preview-card">
      <h1>角色权限测试工作台</h1>

      <p class="subtitle">
        切换角色，观察权限与身份组件的变化。
      </p>

      <label class="role-selector">
        当前测试角色

        <select v-model="selectedRole">
          <option value="admin">
            管理员
          </option>

          <option value="editor">
            编辑者
          </option>

          <option value="user">
            普通用户
          </option>

          <option value="unknown">
            未知角色
          </option>

          <option value="anonymous">
            未登录
          </option>

          <option value="demo">
            演示模式
          </option>
        </select>
      </label>

      <div class="identity-row">
        <UserIdentity
          :user="currentUser"
          :demo-mode="demoMode"
        />

        <span class="permission-count">
          {{ allowedCount }} / {{ actions.length }}
        </span>
      </div>

      <div class="action-grid">
        <div
          v-for="action in actions"
          :key="action.permission"
          class="action-card"
        >
          <h3>{{ action.label }}</h3>

          <code>{{ action.permission }}</code>

          <PermissionGate
            :permission="action.permission"
            :manager="manager"
          >
            <button
              @click="simulateAction(action)"
            >
              执行模拟操作
            </button>

            <template #fallback>
              <button disabled>
                权限不足
              </button>
            </template>
          </PermissionGate>
        </div>
      </div>

      <div
        v-if="result"
        class="result"
        role="status"
      >
        {{ result }}
      </div>

      <p class="notice">
        本页面仅使用独立模拟会话，
        不发送真实业务请求，
        不修改正式应用认证状态。
      </p>
    </section>
  </main>
</template>

<style scoped>
.preview-page {
  min-height: 100vh;
  background: #f5f7fa;
  color: #1e293b;
}

.dev-banner {
  padding: 12px;
  text-align: center;
  font-size: 13px;
  font-weight: 600;
  color: #92400e;
  background: #fef3c7;
}

.preview-card {
  max-width: 860px;
  margin: 32px auto;
  padding: 32px;
  background: white;
  border: 1px solid #e2e8f0;
  border-radius: 18px;
  box-shadow: 0 8px 30px #1e293b08;
}

h1 {
  margin: 0 0 10px;
  font-size: 26px;
}

.subtitle,
.notice {
  color: #64748b;
  font-size: 13px;
  line-height: 1.7;
}

.role-selector {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 24px 0;
  font-size: 13px;
  font-weight: 600;
}

select {
  padding: 12px;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  background: white;
  color: #1e293b;
}

.identity-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 24px;
}

.permission-count {
  color: #2563eb;
  font-size: 24px;
  font-weight: 700;
}

.action-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 14px;
}

.action-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 18px;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
}

.action-card h3 {
  margin: 0;
  font-size: 15px;
}

.action-card code {
  font-size: 11px;
  color: #64748b;
}

button {
  padding: 10px;
  border: 0;
  border-radius: 7px;
  background: #2563eb;
  color: white;
  cursor: pointer;
}

button:disabled {
  background: #f1f5f9;
  color: #94a3b8;
  cursor: not-allowed;
}

.result {
  margin-top: 20px;
  padding: 14px;
  border-radius: 8px;
  background: #eff6ff;
  color: #1d4ed8;
  font-size: 14px;
}

.notice {
  margin-top: 24px;
}

@media (max-width: 600px) {
  .preview-card {
    margin: 12px;
    padding: 20px;
  }

  .action-grid {
    grid-template-columns: 1fr;
  }
}
</style>