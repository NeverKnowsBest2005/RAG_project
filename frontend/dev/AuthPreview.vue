
<script setup lang="ts">
import { ref } from 'vue'

import LoginView from '../src/components/LoginView.vue'
import TotpVerify from '../src/components/TotpVerify.vue'

import { useAuth } from '../src/auth/useAuth'
import { createMockAuth } from './mockAuth'

import {
  createSessionStore
} from '../src/auth/session'

import {
  createAuthGuard
} from '../src/auth/authGuard'

import LogoutButton from '../src/components/LogoutButton.vue'

const requireMfa = ref(true)

// 根据测试开关创建模拟适配器
let mockAdapter = createMockAuth(true)

const previewStore = createSessionStore()

const previewGuard = createAuthGuard(
  previewStore,
  true
)

const previewFailureMessage =
  previewGuard.failureMessage

const auth = useAuth({
  login(credentials) {
    return mockAdapter.login(credentials)
  },

  verifyTotp(challengeId, code) {
    return mockAdapter.verifyTotp(
      challengeId,
      code
    )
  }
}, previewStore)

const {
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
  clearError
} = auth

function resetTest() {
  logout()

  mockAdapter =
    createMockAuth(requireMfa.value)
  
  previewGuard.clearFailure()
}

function simulateUnauthorized() {
  previewGuard.handleHttpStatus(
    401,
    previewStore.session.value
  )
}

function simulateForbidden() {
  previewGuard.handleHttpStatus(
    403,
    previewStore.session.value
  )

  window.alert(
    '模拟 HTTP 403：权限不足，保留登录状态'
  )
}

</script>

<template>
  <div class="preview">

    <div class="dev-toolbar">
      <strong>
        DEV ONLY · 认证流程模拟测试
      </strong>

      <span>
        当前状态：{{ status }}
      </span>

      <label>
        <input
          v-model="requireMfa"
          type="checkbox"
          :disabled="status !== 'anonymous'"
          @change="resetTest"
        />
        要求二次认证
      </label>

      <button @click="resetTest">
        重置测试
      </button>
    </div>

    <LoginView
      v-if="!isAuthenticated && !requiresTotp"
      :loading="loading"
      :error="error || previewFailureMessage"
      @submit="login"
    />

    <TotpVerify
      v-else-if="requiresTotp"
      :username="username"
      :loading="loading"
      :error="error"
      @submit="verifyTotp"
      @back="backToLogin"
      @clear-error="clearError"
    />

    <div v-else class="success-page">
      <div class="success-card">
        <div class="success-icon">✓</div>

        <h1>模拟认证流程通过</h1>

        <p>
          已完成当前测试要求的认证步骤
        </p>

        <div class="user-info">
          <p>
            用户：{{ currentUser?.username }}
          </p>

          <p>
            显示名称：
            {{ currentUser?.displayName }}
          </p>

          <p>
            角色：
            {{ currentUser?.roles.join(', ') }}
          </p>

          <p>
            状态：{{ status }}
          </p>
        </div>

        <p class="warning">
          当前仅为开发测试，不会进入真实工作台，
          不会签发真实 JWT。
        </p>

        <button @click="resetTest">
          退出模拟认证
        </button>

        <button
          type="button"
          @click="simulateUnauthorized"
        >
          模拟 HTTP 401
        </button>

        <button
          type="button"
          @click="simulateForbidden"
        >
          模拟 HTTP 403
        </button>

        <LogoutButton @logout="resetTest" />

      </div>
    </div>

  </div>
</template>

<style scoped>
.dev-toolbar {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 12px 24px;
  padding: 12px 20px;
  background: #92400e;
  color: #fff;
  font-size: 13px;
}

.dev-toolbar label {
  display: flex;
  align-items: center;
  gap: 6px;
}

.dev-toolbar button {
  padding: 6px 12px;
  border: 1px solid #fed7aa;
  border-radius: 6px;
  background: transparent;
  color: #fff;
  cursor: pointer;
}

.success-page {
  min-height: 85vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: #edf3fb;
}

.success-card {
  width: 100%;
  max-width: 420px;
  padding: 36px;
  box-sizing: border-box;
  border-radius: 20px;
  background: #fff;
  color: #1e293b;
  text-align: center;
  box-shadow: 0 15px 50px rgba(30, 58, 138, .1);
}

.success-icon {
  width: 64px;
  height: 64px;
  margin: 0 auto 20px;
  border-radius: 50%;
  background: #dcfce7;
  color: #15803d;
  font-size: 38px;
  line-height: 64px;
}

.user-info {
  margin: 24px 0;
  padding: 16px;
  border-radius: 10px;
  background: #f1f5f9;
  font-size: 14px;
  text-align: left;
}

.warning {
  color: #92400e;
  font-size: 13px;
  line-height: 1.8;
}

.success-card button {
  padding: 12px 24px;
  border: none;
  border-radius: 8px;
  background: #2563eb;
  color: #fff;
  cursor: pointer;
}
</style>