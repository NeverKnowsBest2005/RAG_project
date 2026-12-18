
<script setup lang="ts">
import {
  ref,
  computed,
  nextTick,
  onMounted
} from 'vue'

import {
  ShieldCheck,
  Smartphone,
  UserRound,
  ArrowRight,
  ArrowLeft,
  LoaderCircle,
  AlertCircle
} from 'lucide-vue-next'

import { runtimeConfig } from '../config/runtime'

const props = withDefaults(
  defineProps<{
    username?: string
    loading?: boolean
    error?: string
  }>(),
  {
    username: '',
    loading: false,
    error: ''
  }
)

const emit = defineEmits<{
  submit: [code: string]
  back: []
  clearError: []
}>()

// 六位验证码分别存储
const digits = ref<string[]>(
  Array(6).fill('')
)

// 保存输入框 DOM 引用
const inputRefs = ref<
  (HTMLInputElement | null)[]
>([])

const localError = ref('')

// 将六个数字拼接成完整验证码
const code = computed(() =>
  digits.value.join('')
)

const canSubmit = computed(() =>
  /^\d{6}$/.test(code.value) &&
  !props.loading
)

const displayError = computed(() =>
  localError.value || props.error
)

// 保存输入框引用
function setInputRef(
  el: unknown,
  index: number
) {
  inputRefs.value[index] =
    el as HTMLInputElement | null
}

// 聚焦指定输入框
async function focusInput(index: number) {
  await nextTick()

  const target = inputRefs.value[index]

  target?.focus()
  target?.select()
}

function clearError() {
  localError.value = ''
  emit('clearError')
}

// 从指定位置填充数字
function fillDigits(
  value: string,
  startIndex: number
) {
  const numbers = value
    .replace(/\D/g, '')
    .slice(0, 6 - startIndex)

  if (!numbers) return

  for (let i = 0; i < numbers.length; i++) {
    digits.value[startIndex + i] = numbers[i]
  }

  const nextIndex = Math.min(
    startIndex + numbers.length,
    5
  )

  void focusInput(nextIndex)
}

// 处理单格输入
function handleInput(
  event: Event,
  index: number
) {
  const target = event.target as HTMLInputElement

  const value = target.value.replace(/\D/g, '')

  clearError()

  if (!value) {
    digits.value[index] = ''
    target.value = ''
    return
  }

  // 支持浏览器自动填充完整验证码
  if (value.length >= 6) {
    fillDigits(value, 0)
  } else {
    fillDigits(value, index)
  }

  target.value = digits.value[index]
}

// 处理键盘交互
function handleKeydown(
  event: KeyboardEvent,
  index: number
) {
  if (props.loading) return

  if (event.key === 'Backspace') {
    event.preventDefault()
    clearError()

    if (digits.value[index]) {
      digits.value[index] = ''
    } else if (index > 0) {
      digits.value[index - 1] = ''
      void focusInput(index - 1)
    }

    return
  }

  if (event.key === 'ArrowLeft') {
    event.preventDefault()
    void focusInput(Math.max(0, index - 1))
  }

  if (event.key === 'ArrowRight') {
    event.preventDefault()
    void focusInput(Math.min(5, index + 1))
  }

  if (event.key === 'Delete') {
    event.preventDefault()
    digits.value[index] = ''
    clearError()
  }
}

// 支持粘贴完整验证码
function handlePaste(
  event: ClipboardEvent,
  index: number
) {
  event.preventDefault()

  if (props.loading) return

  const text =
    event.clipboardData?.getData('text') || ''

  const numbers = text.replace(/\D/g, '')

  if (!numbers) return

  clearError()

  // 完整验证码从第一格开始填充
  if (numbers.length >= 6) {
    digits.value = Array(6).fill('')
    fillDigits(numbers, 0)
  } else {
    fillDigits(numbers, index)
  }
}

function resetCode() {
  digits.value = Array(6).fill('')
}

function handleSubmit() {
  if (props.loading) return

  if (!/^\d{6}$/.test(code.value)) {
    localError.value = '请输入完整的六位验证码'
    return
  }

  localError.value = ''

  // 只提交验证码，不在前端进行真实验证
  emit('submit', code.value)

  resetCode()
  void focusInput(0)
}

function handleBack() {
  if (props.loading) return

  resetCode()
  clearError()
  emit('back')
}

onMounted(() => {
  void focusInput(0)
})
</script>

<template>
  <div class="totp-page">
    <section class="totp-card">

      <div class="security-icon">
        <ShieldCheck :size="34" />
      </div>

      <h1>二次身份验证</h1>

      <p class="subtitle">
        为您的企业账号提供额外安全保护
      </p>

      <div
        v-if="username"
        class="account-badge"
      >
        <UserRound :size="16" />
        <span>{{ username }}</span>
      </div>

      <div class="instruction-panel">
        <div class="instruction-title">
          <Smartphone :size="22" />
          <strong>身份验证器</strong>
        </div>

        <p>
          请打开您的身份验证器应用，
          输入当前显示的六位动态验证码。
        </p>
      </div>

      <form
        class="totp-form"
        @submit.prevent="handleSubmit"
      >
        <label class="code-label">
          请输入六位验证码
        </label>

        <div
          class="code-inputs"
          role="group"
          aria-label="六位动态验证码"
        >
          <input
            v-for="(_, index) in digits"
            :key="index"
            :ref="el => setInputRef(el, index)"
            :value="digits[index]"
            type="text"
            inputmode="numeric"
            :autocomplete="
              index === 0
                ? 'one-time-code'
                : 'off'
            "
            :aria-label="`验证码第 ${index + 1} 位`"
            :disabled="loading"
            :class="{
              filled: digits[index],
              invalid: displayError
            }"
            placeholder="·"
            @input="handleInput($event, index)"
            @keydown="handleKeydown($event, index)"
            @paste="handlePaste($event, index)"
            @focus="($event.target as HTMLInputElement).select()"
          />
        </div>

        <div class="code-tip">
          支持直接粘贴完整验证码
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
          class="verify-button"
          :disabled="!canSubmit"
          :aria-busy="loading"
        >
          <LoaderCircle
            v-if="loading"
            class="loading-icon"
            :size="20"
          />

          <span>
            {{ loading ? '正在验证...' : '验证身份' }}
          </span>

          <ArrowRight
            v-if="!loading"
            :size="19"
          />
        </button>

        <button
          type="button"
          class="back-button"
          :disabled="loading"
          @click="handleBack"
        >
          <ArrowLeft :size="17" />
          返回登录
        </button>
      </form>

      <div class="footer">
        <span>{{ runtimeConfig.APP_NAME }}</span>
        <span>Version {{ runtimeConfig.APP_VERSION }}</span>
      </div>

    </section>
  </div>
</template>

<style scoped>
.totp-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  box-sizing: border-box;
  padding: 24px;
  background: #edf3fb;
  color: #1e293b;
}

.totp-card {
  width: 100%;
  max-width: 460px;
  box-sizing: border-box;
  padding: 42px;
  border: 1px solid #dce5f0;
  border-radius: 24px;
  background: #fff;
  box-shadow: 0 20px 60px rgba(30, 58, 138, 0.1);
}

.security-icon {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 66px;
  height: 66px;
  margin: 0 auto 22px;
  border-radius: 20px;
  background: #eff6ff;
  color: #2563eb;
}

.totp-card h1 {
  margin: 0 0 12px;
  font-size: 27px;
  font-weight: 700;
  text-align: center;
}

.subtitle {
  margin: 0 0 20px;
  color: #64748b;
  font-size: 13px;
  line-height: 1.7;
  text-align: center;
}

.account-badge {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  width: fit-content;
  max-width: 100%;
  margin: 0 auto 26px;
  padding: 8px 15px;
  box-sizing: border-box;
  border-radius: 20px;
  background: #f1f5f9;
  color: #475569;
  font-size: 13px;
  overflow-wrap: anywhere;
}

.instruction-panel {
  padding: 18px;
  margin-bottom: 28px;
  border: 1px solid #dbeafe;
  border-radius: 12px;
  background: #eff6ff;
}

.instruction-title {
  display: flex;
  align-items: center;
  gap: 10px;
  color: #1d4ed8;
  font-size: 14px;
}

.instruction-panel p {
  margin: 12px 0 0;
  color: #64748b;
  font-size: 13px;
  line-height: 1.8;
}

.totp-form {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.code-label {
  color: #334155;
  font-size: 14px;
  font-weight: 500;
}

.code-inputs {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 9px;
}

.code-inputs input {
  width: 100%;
  min-width: 0;
  height: 56px;
  box-sizing: border-box;
  padding: 0;
  border: 1px solid #cbd5e1;
  border-radius: 9px;
  outline: none;
  background: #fff;
  color: #1e293b;
  font-size: 25px;
  font-weight: 600;
  text-align: center;
  transition: border-color 0.2s,
              box-shadow 0.2s;
}

.code-inputs input::placeholder {
  color: #cbd5e1;
}

.code-inputs input.filled {
  border-color: #93c5fd;
  background: #f8fbff;
}

.code-inputs input.invalid {
  border-color: #fca5a5;
}

.code-inputs input:focus {
  border-color: #2563eb;
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.1);
}

.code-tip {
  color: #94a3b8;
  font-size: 12px;
  text-align: center;
}

.verify-button {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 48px;
  margin-top: 8px;
  border: none;
  border-radius: 9px;
  background: #2563eb;
  color: #fff;
  font-size: 15px;
  font-weight: 600;
  cursor: pointer;
}

.verify-button:hover:not(:disabled) {
  background: #1d4ed8;
}

.verify-button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.back-button {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 36px;
  border: none;
  background: transparent;
  color: #64748b;
  font-size: 13px;
  cursor: pointer;
}

.back-button:hover:not(:disabled) {
  color: #2563eb;
}

.back-button:disabled {
  opacity: 0.5;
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

.footer {
  display: flex;
  flex-direction: column;
  gap: 7px;
  margin-top: 24px;
  padding-top: 20px;
  border-top: 1px solid #e2e8f0;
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

@media (max-width: 480px) {
  .totp-page {
    padding: 16px;
  }

  .totp-card {
    padding: 28px 20px;
  }

  .code-inputs {
    gap: 6px;
  }

  .code-inputs input {
    height: 48px;
    font-size: 22px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .loading-icon {
    animation: none;
  }

  .code-inputs input {
    transition: none;
  }
}
</style>