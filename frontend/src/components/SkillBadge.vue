
<script setup lang="ts">
import { computed } from 'vue'

import {
  Circle,
  LoaderCircle,
  CheckCircle2,
  AlertCircle,
  Ban
} from 'lucide-vue-next'

import type { SkillStatus } from '../agent/types'

const props = withDefaults(
  defineProps<{
    name: string
    status?: SkillStatus
    description?: string
  }>(),
  {
    status: 'idle',
    description: ''
  }
)

const statusConfig = {
  idle: {
    label: '待加载',
    icon: Circle
  },
  loading: {
    label: '加载中',
    icon: LoaderCircle
  },
  ready: {
    label: '已加载',
    icon: CheckCircle2
  },
  running: {
    label: '执行中',
    icon: LoaderCircle
  },
  success: {
    label: '执行成功',
    icon: CheckCircle2
  },
  failed: {
    label: '执行失败',
    icon: AlertCircle
  },
  cancelled: {
    label: '已取消',
    icon: Ban
  }
}

const current = computed(() =>
  statusConfig[props.status] || statusConfig.idle
)

const spinning = computed(() =>
  props.status === 'loading' ||
  props.status === 'running'
)
</script>

<template>
  <span
    class="skill-badge"
    :class="`status-${status}`"
    :title="description || `${name}：${current.label}`"
  >
    <component
      :is="current.icon"
      :size="14"
      :class="{ spinning }"
      aria-hidden="true"
    />

    <span class="skill-name">
      {{ name }}
    </span>

    <span class="status-divider"></span>

    <span class="status-label">
      {{ current.label }}
    </span>
  </span>
</template>

<style scoped>
.skill-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 5px 9px;
  border: 1px solid;
  border-radius: 7px;
  font-size: 11px;
  line-height: 1.5;
}

.skill-badge svg {
  flex-shrink: 0;
}

.skill-name {
  font-weight: 600;
  overflow-wrap: anywhere;
}

.status-divider {
  width: 1px;
  height: 12px;
  background: currentColor;
  opacity: 0.25;
}

.status-label {
  white-space: nowrap;
}

.status-idle,
.status-cancelled {
  color: #64748b;
  background: #f8fafc;
  border-color: #e2e8f0;
}

.status-loading,
.status-running {
  color: #2563eb;
  background: #eff6ff;
  border-color: #bfdbfe;
}

.status-ready {
  color: #0f766e;
  background: #f0fdfa;
  border-color: #99f6e4;
}

.status-success {
  color: #15803d;
  background: #f0fdf4;
  border-color: #bbf7d0;
}

.status-failed {
  color: #b91c1c;
  background: #fef2f2;
  border-color: #fecaca;
}

.spinning {
  animation: skill-spin 1s linear infinite;
}

@keyframes skill-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .spinning {
    animation: none;
  }
}
</style>