
<script setup>
import { ref, computed, onMounted } from 'vue'
import {
  Container,
  Code2,
  ChevronDown,
  ChevronUp,
  RefreshCw
} from 'lucide-vue-next'

import { runtimeConfig } from '../config/runtime'
import { apiRequest } from '../api/client'

// 配置详情展开状态
const expanded = ref(false)

// 后端健康检查状态
const backendStatus = ref('checking')
const backendMode = ref('')

// 部署环境中文映射
const environmentNames = {
  development: '本地开发',
  docker: 'Docker 部署',
  testing: '测试环境',
  production: '生产环境'
}

const environmentLabel = computed(() => {
  return environmentNames[runtimeConfig.DEPLOY_ENV]
    || runtimeConfig.DEPLOY_ENV
})

// 根据实际构建模式区分本地开发与部署版本
const deploymentLabel = import.meta.env.DEV
  ? 'Vite 本地开发'
  : '容器部署配置'

// 功能开关状态
const features = [
  {
    name: 'LDAP 登录',
    enabled: runtimeConfig.ENABLE_LDAP
  },
  {
    name: 'TOTP 二次认证',
    enabled: runtimeConfig.ENABLE_TOTP
  },
  {
    name: 'NPC 助手',
    enabled: runtimeConfig.ENABLE_NPC
  },
  {
    name: 'SKILL 技能',
    enabled: runtimeConfig.ENABLE_SKILL
  }
]

// 后端状态中文映射
const statusLabel = computed(() => {
  const labels = {
    checking: '正在检测',
    online: '后端在线',
    offline: '后端异常'
  }

  return labels[backendStatus.value]
})

// 执行真实的后端健康检查
async function checkBackend() {
  backendStatus.value = 'checking'
  backendMode.value = ''

  try {
    const result = await apiRequest('/health')

    backendStatus.value = result?.status === 'ok'
      ? 'online'
      : 'offline'

    backendMode.value = result?.mode || ''
  } catch {
    backendStatus.value = 'offline'
  }
}

// 页面加载时自动检查一次
onMounted(() => {
  void checkBackend()
})
</script>

<template>
  <section class="deployment-status">
    <div class="status-inner">

      <!-- 部署状态摘要 -->
      <div class="status-summary">
        <button
          class="summary-toggle"
          type="button"
          :aria-expanded="expanded"
          @click="expanded = !expanded"
        >
          <Code2
            v-if="runtimeConfig.DEPLOY_ENV === 'development'"
            :size="16"
          />
          <Container v-else :size="16" />

          <span class="environment-badge">
            {{ environmentLabel }}
          </span>

          <span class="version-label">
            v{{ runtimeConfig.APP_VERSION }}
          </span>

          <span class="detail-label">
            部署详情
          </span>

          <ChevronUp v-if="expanded" :size="14" />
          <ChevronDown v-else :size="14" />
        </button>

        <!-- 后端健康状态 -->
        <div class="backend-group">
          <span
            class="backend-state"
            :class="backendStatus"
            role="status"
          >
            <span class="status-dot"></span>
            {{ statusLabel }}
          </span>

          <button
            class="refresh-btn"
            type="button"
            title="重新检测后端连接"
            aria-label="重新检测后端连接"
            :disabled="backendStatus === 'checking'"
            @click="checkBackend"
          >
            <RefreshCw
              :size="14"
              :class="{
                spinning: backendStatus === 'checking'
              }"
            />
          </button>
        </div>
      </div>

      <!-- 展开的运行时配置详情 -->
      <div v-if="expanded" class="status-details">
        <div class="deployment-info">
          <div class="info-item">
            <span class="info-label">运行方式</span>
            <span>{{ deploymentLabel }}</span>
          </div>

          <div class="info-item">
            <span class="info-label">部署环境</span>
            <span>{{ runtimeConfig.DEPLOY_ENV }}</span>
          </div>

          <div class="info-item">
            <span class="info-label">应用版本</span>
            <span>{{ runtimeConfig.APP_VERSION }}</span>
          </div>

          <div class="info-item">
            <span class="info-label">后端模式</span>
            <span>{{ backendMode || '未知' }}</span>
          </div>
        </div>

        <div class="feature-title">
          运行时功能配置
        </div>

        <div class="feature-grid">
          <div
            v-for="feature in features"
            :key="feature.name"
            class="feature-item"
          >
            <span>{{ feature.name }}</span>

            <span
              class="feature-badge"
              :class="{ enabled: feature.enabled }"
            >
              {{ feature.enabled ? '开启' : '关闭' }}
            </span>
          </div>
        </div>

        <p class="config-note">
          功能状态由部署配置决定，
          不代表对应业务模块已完成或已获得访问权限。
        </p>
      </div>

    </div>
  </section>
</template>

<style scoped>
.deployment-status {
  flex-shrink: 0;
  background: #ffffff;
  border-bottom: 1px solid #e5e7eb;
  font-size: 12px;
}

.status-inner {
  max-width: 1280px;
  margin: 0 auto;
  padding: 0 24px;
}

.status-summary {
  min-height: 38px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.summary-toggle {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 6px 0;
  border: none;
  background: transparent;
  color: #2563eb;
  font: inherit;
  cursor: pointer;
}

.environment-badge {
  padding: 3px 8px;
  border-radius: 5px;
  background: #eff6ff;
  color: #2563eb;
  font-weight: 500;
}

.version-label {
  color: #64748b;
  font-family: monospace;
}

.detail-label {
  color: #64748b;
}

.backend-group {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.backend-state {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: #64748b;
}

.status-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
}

.backend-state.online {
  color: #16a34a;
}

.backend-state.offline {
  color: #dc2626;
}

.backend-state.checking {
  color: #d97706;
}

.refresh-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border: 1px solid #e5e7eb;
  border-radius: 6px;
  background: #ffffff;
  color: #64748b;
  cursor: pointer;
}

.refresh-btn:hover:not(:disabled) {
  color: #2563eb;
  background: #eff6ff;
}

.refresh-btn:disabled {
  cursor: wait;
  opacity: 0.6;
}

.status-details {
  padding: 14px;
  margin-bottom: 12px;
  background: #f8fafc;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
}

.deployment-info {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.info-item {
  display: flex;
  flex-direction: column;
  gap: 5px;
  color: #334155;
  overflow-wrap: anywhere;
}

.info-label {
  color: #94a3b8;
}

.feature-title {
  margin: 14px 0 8px;
  padding-top: 12px;
  border-top: 1px solid #e5e7eb;
  color: #475569;
  font-weight: 600;
}

.feature-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.feature-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  background: #ffffff;
  border: 1px solid #e5e7eb;
  border-radius: 6px;
  color: #475569;
}

.feature-badge {
  padding: 2px 6px;
  border-radius: 4px;
  background: #f1f5f9;
  color: #94a3b8;
  white-space: nowrap;
}

.feature-badge.enabled {
  background: #dcfce7;
  color: #15803d;
}

.config-note {
  margin: 10px 0 0;
  color: #94a3b8;
  line-height: 1.6;
}

.spinning {
  animation: spin 1s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 900px) {
  .deployment-info,
  .feature-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 600px) {
  .status-inner {
    padding: 0 12px;
  }

  .detail-label {
    display: none;
  }

  .status-summary {
    flex-wrap: wrap;
  }
}

@media (prefers-reduced-motion: reduce) {
  .spinning {
    animation: none;
  }
}
</style>