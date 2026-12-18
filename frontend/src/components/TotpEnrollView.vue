
<script setup lang="ts">
import { ref, watch } from 'vue'
import QRCode from 'qrcode'
import { ShieldCheck } from 'lucide-vue-next'

const props = withDefaults(defineProps<{
  username: string
  otpauthUrl: string
  loading?: boolean
  error?: string
  recoveryCodes?: string[]
  canActivate?: boolean
}>(), {
  loading: false,
  error: '',
  recoveryCodes: () => [],
  canActivate: false
})

const emit = defineEmits<{
  submit: [code: string]
  back: []
  complete: []
}>()

const qrImage = ref('')
const qrError = ref('')
const code = ref('')
const confirmed = ref(false)

let qrVersion = 0

watch(
  () => props.otpauthUrl,
  async (url) => {
    const version = ++qrVersion

    qrImage.value = ''
    qrError.value = ''
    code.value = ''

    if (!url.startsWith('otpauth://totp/')) {
      qrError.value = '认证服务返回的绑定地址无效'
      return
    }

    try {
      const image = await QRCode.toDataURL(url, {
        width: 220,
        margin: 2,
        errorCorrectionLevel: 'M'
      })

      if (version === qrVersion) {
        qrImage.value = image
      }
    } catch {
      if (version === qrVersion) {
        qrError.value = '二维码生成失败'
      }
    }
  },
  { immediate: true }
)

function submit() {
  if (
    props.loading ||
    !props.canActivate ||
    !/^\d{6}$/.test(code.value)
  ) return

  emit('submit', code.value)
  code.value = ''
}
</script>

<template>
  <main class="enroll-page">
    <section class="enroll-card">
      <div class="heading-icon">
        <ShieldCheck :size="30" />
      </div>

      <template v-if="recoveryCodes.length">
        <h1>保存恢复码</h1>

        <p>
          动态验证码绑定成功。
          请妥善保存以下一次性恢复码。
        </p>

        <div class="recovery-grid">
          <code
            v-for="item in recoveryCodes"
            :key="item"
          >
            {{ item }}
          </code>
        </div>

        <label class="confirmation">
          <input
            v-model="confirmed"
            type="checkbox"
          />
          我已安全保存恢复码
        </label>

        <button
          class="primary"
          :disabled="!confirmed"
          @click="emit('complete')"
        >
          完成绑定
        </button>
      </template>

      <template v-else>
        <h1>绑定动态验证码</h1>

        <p>账号：{{ username }}</p>

        <p>
          使用身份验证器扫描二维码，
          然后输入生成的六位动态验证码。
        </p>

        <img
          v-if="qrImage"
          :src="qrImage"
          alt="TOTP 绑定二维码"
          class="qr-image"
        />

        <p v-if="qrError" class="error">
          {{ qrError }}
        </p>

        <form @submit.prevent="submit">
          <input
            :value="code"
            @input="code = String(
              ($event.target as HTMLInputElement).value
            ).replace(/\D/g, '').slice(0, 6)"
            type="text"
            inputmode="numeric"
            autocomplete="one-time-code"
            maxlength="6"
            placeholder="请输入六位验证码"
            aria-label="动态验证码"
            class="code-input"
            :disabled="loading"
          />

          <p v-if="error" class="error" role="alert">
            {{ error }}
          </p>

          <p v-if="!canActivate" class="notice">
            绑定激活服务尚未就绪，请联系管理员。
          </p>

          <button
            class="primary"
            type="submit"
            :disabled="
              loading ||
              !canActivate ||
              !qrImage ||
              code.length !== 6
            "
          >
            {{ loading ? '正在验证...' : '验证并绑定' }}
          </button>
        </form>

        <button
          class="secondary"
          @click="emit('back')"
        >
          返回登录
        </button>
      </template>
    </section>
  </main>
</template>

<style scoped>
.enroll-page {
  min-height: 100vh;
  display: grid;
  place-items: center;
  background: #f1f5f9;
  padding: 24px;
  box-sizing: border-box;
}

.enroll-card {
  width: 100%;
  max-width: 440px;
  padding: 32px;
  background: white;
  border: 1px solid #e2e8f0;
  border-radius: 20px;
  box-sizing: border-box;
  box-shadow: 0 12px 40px #1e293b0d;
  text-align: center;
}

.heading-icon {
  display: inline-flex;
  padding: 14px;
  border-radius: 16px;
  color: #2563eb;
  background: #eff6ff;
}

h1 {
  font-size: 24px;
  color: #1e293b;
}

p {
  font-size: 14px;
  color: #64748b;
  line-height: 1.7;
}

.qr-image {
  display: block;
  width: 220px;
  max-width: 100%;
  margin: 20px auto;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
}

.code-input {
  width: 100%;
  padding: 14px;
  box-sizing: border-box;
  border: 1px solid #cbd5e1;
  border-radius: 10px;
  text-align: center;
  font-size: 18px;
}

.primary,
.secondary {
  width: 100%;
  padding: 12px;
  margin-top: 14px;
  border-radius: 10px;
  font-size: 14px;
  cursor: pointer;
}

.primary {
  border: none;
  color: white;
  background: #2563eb;
}

.primary:disabled {
  opacity: .5;
  cursor: not-allowed;
}

.secondary {
  border: 1px solid #e2e8f0;
  background: white;
  color: #475569;
}

.error {
  color: #dc2626;
}

.notice {
  color: #92400e;
  background: #fffbeb;
  padding: 10px;
  border-radius: 8px;
}

.recovery-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 10px;
  margin: 20px 0;
}

.recovery-grid code {
  padding: 10px 4px;
  background: #f1f5f9;
  border-radius: 6px;
  overflow-wrap: anywhere;
}

.confirmation {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  font-size: 14px;
  color: #475569;
}
</style>