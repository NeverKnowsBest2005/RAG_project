
<script setup lang="ts">
import { ref, computed } from 'vue'
import {
  ShieldCheck,
  UserRound,
  LockKeyhole,
  Eye,
  EyeOff,
  ArrowRight,
  LoaderCircle,
  AlertCircle,
  Database,
  MessageSquare,
  BookOpen
} from 'lucide-vue-next'
import { runtimeConfig } from '../config/runtime'

// 由父组件控制认证请求状态
const props = withDefaults(
  defineProps<{
    lockSeconds?: number
    loading?: boolean
    error?: string
  }>(),
  {
    lockSeconds: 0,
    loading: false,
    error: ''
  }
)

// 登录组件只负责收集表单信息
// 实际身份认证交给父组件和后端
const emit = defineEmits<{
  submit: [credentials: {
    username: string
    password: string
  }]
}>()

const username = ref('')
const password = ref('')
const showPassword = ref(false)
const localError = ref('')

const displayError = computed(
  () => props.lockSeconds > 0 ? `账号已锁定，请 ${props.lockSeconds} 秒后重试` : localError.value || props.error
)

const canSubmit = computed(() => {
  return (
    username.value.trim().length > 0 &&
    password.value.length > 0 &&
    !props.loading && props.lockSeconds === 0
  )
})

function handleSubmit() {
  localError.value = ''

  if (props.loading || props.lockSeconds > 0) return

  if (!username.value.trim()) {
    localError.value = '请输入企业账号'
    return
  }

  if (!password.value) {
    localError.value = '请输入密码'
    return
  }

  emit('submit', {
    username: username.value.trim(),
    password: password.value
  })

  // 提交后清除组件中的密码
  password.value = ''
  showPassword.value = false
}

function clearLocalError() {
  localError.value = ''
}
</script>

<template>
  <div class="login-page">
    <div class="login-layout">

      <!-- 左侧品牌展示区域 -->
      <section class="brand-panel">
        <div class="brand-logo">
          <ShieldCheck :size="30" />
          <span>RAG Enterprise</span>
        </div>

        <div class="brand-content">
          <div class="brand-tag">
            企业智能知识平台
          </div>

          <h1>让知识<br />触手可及</h1>

          <p>
            连接企业知识、智能问答与安全身份认证，
            打造统一的知识服务体验。
          </p>

          <div class="feature-list">
            <div class="feature-item">
              <Database :size="20" />
              <span>统一企业知识管理</span>
            </div>

            <div class="feature-item">
              <MessageSquare :size="20" />
              <span>智能检索与知识问答</span>
            </div>

            <div class="feature-item">
              <BookOpen :size="20" />
              <span>知识沉淀与持续学习</span>
            </div>
          </div>
        </div>

        <div class="brand-footer">
          Enterprise Knowledge Platform
        </div>
      </section>

      <!-- 右侧登录表单 -->
      <section class="form-panel">
        <div class="login-card">
          <div class="login-icon">
            <ShieldCheck :size="30" />
          </div>

          <h2>欢迎登录</h2>

          <p class="app-name">
            {{ runtimeConfig.APP_NAME }}
          </p>

          <p class="login-description">
            请使用企业账号完成身份认证
          </p>

          <form
            class="login-form"
            @submit.prevent="handleSubmit"
          >
            <div class="form-group">
              <label for="login-username">
                企业账号
              </label>

              <div class="input-wrapper">
                <UserRound :size="19" />

                <input
                  id="login-username"
                  v-model="username"
                  type="text"
                  name="username"
                  autocomplete="username"
                  placeholder="请输入企业账号"
                  required
                  :disabled="loading"
                  @input="clearLocalError"
                />
              </div>
            </div>

            <div class="form-group">
              <label for="login-password">
                密码
              </label>

              <div class="input-wrapper">
                <LockKeyhole :size="19" />

                <input
                  id="login-password"
                  v-model="password"
                  :type="showPassword ? 'text' : 'password'"
                  name="password"
                  autocomplete="current-password"
                  placeholder="请输入密码"
                  required
                  :disabled="loading"
                  @input="clearLocalError"
                />

                <button
                  type="button"
                  class="password-toggle"
                  :aria-label="showPassword ? '隐藏密码' : '显示密码'"
                  :aria-pressed="showPassword"
                  :disabled="loading"
                  @click="showPassword = !showPassword"
                >
                  <EyeOff
                    v-if="showPassword"
                    :size="19"
                  />
                  <Eye v-else :size="19" />
                </button>
              </div>
            </div>

            <div
              v-if="displayError"
              class="error-message"
              role="alert"
            >
              <AlertCircle :size="18" />
              <span>{{ displayError }}</span>
            </div>

            <button
              type="submit"
              class="login-button"
              :disabled="!canSubmit"
              :aria-busy="loading"
            >
              <LoaderCircle
                v-if="loading"
                class="loading-icon"
                :size="20"
              />

              <span>
                {{ loading ? '正在验证身份...' : '登录系统' }}
              </span>

              <ArrowRight
                v-if="!loading"
                :size="19"
              />
            </button>
          </form>

          <div class="security-tip">
            <ShieldCheck :size="16" />
            <span>LDAP 企业身份认证</span>
          </div>

          <div class="version-info">
            Version {{ runtimeConfig.APP_VERSION }}
          </div>
        </div>
      </section>

    </div>
  </div>
</template>

<style scoped>
.login-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 32px;
  box-sizing: border-box;
  background: #edf3fb;
  color: #1e293b;
}

.login-layout {
  width: 100%;
  max-width: 1040px;
  min-height: 610px;
  display: grid;
  grid-template-columns: 1fr 1fr;
  overflow: hidden;
  background: #fff;
  border: 1px solid #dce5f0;
  border-radius: 24px;
  box-shadow: 0 20px 60px rgba(30, 58, 138, 0.1);
}

.brand-panel {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  padding: 44px;
  color: #fff;
  background: linear-gradient(
    145deg,
    #15376e,
    #1d4ed8
  );
}

.brand-logo {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 19px;
  font-weight: 600;
}

.brand-content {
  padding: 36px 0;
}

.brand-tag {
  display: inline-block;
  padding: 6px 12px;
  border: 1px solid rgba(255, 255, 255, 0.25);
  border-radius: 20px;
  background: rgba(255, 255, 255, 0.1);
  font-size: 12px;
}

.brand-content h1 {
  margin: 24px 0 20px;
  font-size: 48px;
  font-weight: 700;
  line-height: 1.25;
  letter-spacing: 2px;
}

.brand-content p {
  color: #dbeafe;
  font-size: 15px;
  line-height: 1.9;
}

.feature-list {
  display: flex;
  flex-direction: column;
  gap: 18px;
  margin-top: 36px;
}

.feature-item {
  display: flex;
  align-items: center;
  gap: 12px;
  color: #dbeafe;
  font-size: 14px;
}

.brand-footer {
  color: #bfdbfe;
  font-size: 12px;
}

.form-panel {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 44px;
}

.login-card {
  width: 100%;
  max-width: 360px;
}

.login-icon {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 58px;
  height: 58px;
  margin-bottom: 24px;
  border-radius: 16px;
  background: #eff6ff;
  color: #2563eb;
}

.login-card h2 {
  margin: 0 0 12px;
  font-size: 30px;
  font-weight: 700;
}

.app-name {
  margin: 0 0 8px;
  color: #334155;
  font-size: 15px;
  font-weight: 500;
}

.login-description {
  margin: 0 0 32px;
  color: #64748b;
  font-size: 13px;
}

.login-form {
  display: flex;
  flex-direction: column;
  gap: 22px;
}

.form-group {
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.form-group label {
  color: #334155;
  font-size: 14px;
  font-weight: 500;
}

.input-wrapper {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 48px;
  padding: 0 14px;
  border: 1px solid #cbd5e1;
  border-radius: 9px;
  background: #fff;
  color: #94a3b8;
  transition: border-color 0.2s,
              box-shadow 0.2s;
}

.input-wrapper:focus-within {
  border-color: #2563eb;
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.1);
}

.input-wrapper input {
  flex: 1;
  min-width: 0;
  width: 100%;
  padding: 12px 0;
  border: none;
  outline: none;
  background: transparent;
  color: #1e293b;
  font-size: 14px;
}

.input-wrapper input::placeholder {
  color: #94a3b8;
}

.password-toggle {
  display: flex;
  align-items: center;
  padding: 4px;
  border: none;
  background: transparent;
  color: #64748b;
  cursor: pointer;
}

.login-button {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 48px;
  border: none;
  border-radius: 9px;
  background: #2563eb;
  color: #fff;
  font-size: 15px;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.2s;
}

.login-button:hover:not(:disabled) {
  background: #1d4ed8;
}

.login-button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.error-message {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px;
  border: 1px solid #fecaca;
  border-radius: 8px;
  background: #fef2f2;
  color: #b91c1c;
  font-size: 13px;
}

.error-message svg {
  flex-shrink: 0;
}

.security-tip {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  margin-top: 28px;
  color: #64748b;
  font-size: 12px;
}

.version-info {
  margin-top: 16px;
  color: #94a3b8;
  font-size: 12px;
  text-align: center;
}

.loading-icon {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 760px) {
  .login-page {
    padding: 16px;
  }

  .login-layout {
    grid-template-columns: 1fr;
    min-height: auto;
  }

  .brand-panel {
    display: none;
  }

  .form-panel {
    padding: 36px 24px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .loading-icon {
    animation: none;
  }

  .input-wrapper,
  .login-button {
    transition: none;
  }
}
</style>