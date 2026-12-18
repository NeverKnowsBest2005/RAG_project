
<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import {
  ClipboardCheck,
  CheckCircle2,
  AlertCircle,
  Clock3,
  LoaderCircle,
  Ban,
  Copy
} from 'lucide-vue-next'

import type {
  NpcWritebackResult
} from '../agent/types'

const props = defineProps<{
  result: NpcWritebackResult
}>()

const copyMessage = ref('')

const statusConfig = {
  pending: {
    label: '等待工单结果',
    icon: LoaderCircle
  },
  success: {
    label: '工单结果已返回',
    icon: CheckCircle2
  },
  failed: {
    label: '工单处理失败',
    icon: AlertCircle
  },
  cancelled: {
    label: '已停止等待',
    icon: Ban
  },
  unconfirmed: {
    label: '工单结果未确认',
    icon: Clock3
  }
}

const current = computed(() =>
  statusConfig[props.result.status]
)

watch(
  () => props.result,
  () => {
    copyMessage.value = ''
  }
)

async function copyTicketId(ticketId: string) {
  const result = props.result

  try {
    await navigator.clipboard.writeText(ticketId)

    if (props.result !== result) return

    copyMessage.value = '工单编号已复制'
  } catch {
    if (props.result !== result) return

    copyMessage.value =
      '复制失败，请手动选择工单编号'
  }
}
</script>

<template>
  <section
    class="writeback-panel"
    :class="`status-${result.status}`"
  >
    <header class="writeback-header">
      <div class="header-icon">
        <ClipboardCheck :size="21" />
      </div>

      <div class="header-copy">
        <strong>NPC 回写结果</strong>

        <span class="status-text">
          <component
            :is="current.icon"
            :size="14"
            :class="{
              spinning: result.status === 'pending'
            }"
          />

          {{ current.label }}
        </span>
      </div>
    </header>

    <p
      v-if="result.message"
      class="result-message"
    >
      {{ result.message }}
    </p>

    <div
      v-for="(ticket, index) in result.tickets || []"
      :key="`${ticket.ticketId}-${index}`"
      class="ticket-card"
    >
      <div class="ticket-label">
        工单编号
      </div>

      <div class="ticket-heading">
        <code>{{ ticket.ticketId }}</code>

        <button
          type="button"
          class="copy-button"
          :aria-label="`复制工单编号 ${ticket.ticketId}`"
          @click="copyTicketId(ticket.ticketId)"
        >
          <Copy :size="14" />
          复制
        </button>
      </div>

      <div class="ticket-divider"></div>

      <div class="ticket-label">
        工单状态
      </div>

      <strong class="ticket-status">
        {{ ticket.status }}
      </strong>

      <template v-if="ticket.nextStep">
        <div class="ticket-label next-step-label">
          下一步
        </div>

        <p class="next-step">
          {{ ticket.nextStep }}
        </p>
      </template>
    </div>

    <p
      v-if="copyMessage"
      class="copy-message"
      role="status"
    >
      {{ copyMessage }}
    </p>

    <p
      v-if="result.status === 'cancelled'"
      class="boundary-notice"
    >
      停止等待不代表服务器端工单操作已撤销。
    </p>
  </section>
</template>

<style scoped>
.writeback-panel {
  margin: 10px 0;
  padding: 14px;
  border: 1px solid #e2e8f0;
  border-radius: 11px;
  background: #f8fafc;
  color: #334155;
}

.writeback-header {
  display: flex;
  align-items: center;
  gap: 10px;
}

.header-icon {
  display: grid;
  place-items: center;
  width: 40px;
  height: 40px;
  border-radius: 10px;
  background: #e2e8f0;
  flex-shrink: 0;
}

.header-copy {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}

.header-copy strong {
  font-size: 14px;
}

.status-text {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
}

.status-success {
  border-color: #bbf7d0;
  background: #f0fdf4;
}

.status-success .header-icon {
  background: #dcfce7;
  color: #15803d;
}

.status-success .status-text {
  color: #15803d;
}

.status-failed {
  border-color: #fecaca;
  background: #fef2f2;
}

.status-failed .header-icon {
  background: #fee2e2;
  color: #b91c1c;
}

.status-failed .status-text {
  color: #b91c1c;
}

.status-unconfirmed {
  border-color: #fde68a;
  background: #fffbeb;
}

.status-unconfirmed .header-icon {
  background: #fef3c7;
  color: #92400e;
}

.status-unconfirmed .status-text {
  color: #92400e;
}

.status-pending .status-text {
  color: #2563eb;
}

.result-message,
.boundary-notice {
  margin: 10px 0 0;
  font-size: 12px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}

.ticket-card {
  margin-top: 12px;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 9px;
  background: #ffffff;
}

.ticket-label {
  margin-bottom: 5px;
  color: #64748b;
  font-size: 11px;
}

.ticket-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.ticket-heading code {
  font-size: 13px;
  font-weight: 600;
  color: #1e293b;
  overflow-wrap: anywhere;
}

.copy-button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 8px;
  border: 1px solid #cbd5e1;
  border-radius: 6px;
  background: #ffffff;
  color: #475569;
  cursor: pointer;
  font-size: 11px;
}

.copy-button:hover {
  background: #f1f5f9;
}

.copy-button:focus-visible {
  outline: 2px solid #2563eb;
  outline-offset: 2px;
}

.ticket-divider {
  height: 1px;
  margin: 10px 0;
  background: #e2e8f0;
}

.ticket-status {
  font-size: 13px;
  overflow-wrap: anywhere;
}

.next-step-label {
  margin-top: 12px;
}

.next-step {
  margin: 0;
  font-size: 12px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}

.copy-message {
  margin: 8px 0 0;
  font-size: 12px;
  color: #475569;
}

.spinning {
  animation: writeback-spin 1s linear infinite;
}

@keyframes writeback-spin {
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