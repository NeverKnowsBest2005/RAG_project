
<script setup lang="ts">
import { ref } from 'vue'
import TotpVerify from '../src/components/TotpVerify.vue'

const loading = ref(false)
const error = ref('')
const stage = ref('totp')

// 仅用于组件交互测试
// 不生成 Token，不访问业务系统
async function handleVerify(code: string) {
  if (loading.value) return

  loading.value = true
  error.value = ''

  try {
    // 模拟网络请求延迟
    await new Promise(resolve =>
      setTimeout(resolve, 1000)
    )

    // 固定测试数据，不是真实 TOTP 认证
    if (code === '123456') {
      stage.value = 'success'
    } else {
      error.value = '验证码错误或已过期，请重试'
    }
  } finally {
    loading.value = false
  }
}

function handleBack() {
  stage.value = 'back'
  error.value = ''
}

function restart() {
  error.value = ''
  stage.value = 'totp'
}
</script>

<template>
  <div class="preview-banner">
    DEV ONLY · TOTP 组件模拟测试
    · 不执行真实身份认证
  </div>

  <TotpVerify
    v-if="stage === 'totp'"
    username="test_user"
    :loading="loading"
    :error="error"
    @submit="handleVerify"
    @back="handleBack"
    @clear-error="error = ''"
  />

  <div v-else class="result-page">
    <div class="result-card">
      <h1>
        {{
          stage === 'success'
            ? '模拟验证通过'
            : '返回登录事件触发成功'
        }}
      </h1>

      <p>
        当前仅为组件测试，不代表真实认证成功。
      </p>

      <button @click="restart">
        重新测试
      </button>
    </div>
  </div>
</template>

<style scoped>
.preview-banner {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  z-index: 100;
  padding: 9px;
  background: #92400e;
  color: #fff;
  font-size: 12px;
  text-align: center;
}

.result-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #edf3fb;
}

.result-card {
  padding: 36px;
  border-radius: 16px;
  background: #fff;
  color: #1e293b;
  text-align: center;
}

.result-card button {
  padding: 12px 24px;
  border: none;
  border-radius: 8px;
  background: #2563eb;
  color: #fff;
  cursor: pointer;
}
</style>