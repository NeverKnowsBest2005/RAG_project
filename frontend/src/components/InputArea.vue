<script setup>
import { computed } from 'vue'

// 输入区组件：多行文本框 + 发送按钮
const props = defineProps({
  modelValue: {
    type: String,
    default: '',
  },
  disabled: {
    type: Boolean,
    default: false,
  },
})
const emit = defineEmits(['update:modelValue', 'send'])

const text = computed({
  get: () => props.modelValue,
  set: (val) => emit('update:modelValue', val),
})

const canSend = computed(() => text.value.trim().length > 0 && !props.disabled)

// 回车发送（Shift+Enter 换行）
const handleKeydown = (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    if (canSend.value) emit('send')
  }
}

const handleSend = () => {
  if (canSend.value) emit('send')
}
</script>

<template>
  <div class="input-area">
    <div class="input-box">
      <textarea
        v-model="text"
        class="input-textarea"
        placeholder="请输入您的问题，回车发送，Shift+Enter 换行"
        rows="3"
        :disabled="disabled"
        @keydown="handleKeydown"
      ></textarea>
      <button
        class="send-btn"
        :class="{ 'send-btn-loading': disabled }"
        :disabled="!canSend"
        @click="handleSend"
        type="button"
      >
        <span v-if="!disabled" class="send-label">发送</span>
        <span v-else class="send-spinner"></span>
      </button>
    </div>
    <div class="input-hint">
      <span>回车发送 · Shift+Enter 换行</span>
    </div>
  </div>
</template>

<style scoped>
.input-area {
  flex-shrink: 0;
  border-top: 1px solid var(--color-border);
  background: var(--color-surface);
  padding: var(--space-2) var(--space-3);
}

.input-box {
  display: flex;
  gap: var(--space-2);
  align-items: flex-end;
}

.input-textarea {
  flex: 1;
  resize: none;
  padding: 10px 12px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  font-size: 14px;
  line-height: 1.6;
  font-family: inherit;
  color: var(--color-text);
  background: var(--color-bg);
  transition: border-color 0.2s, box-shadow 0.2s;
  outline: none;
}
.input-textarea:focus {
  border-color: var(--color-primary-light);
  box-shadow: 0 0 0 3px rgba(43, 108, 176, 0.12);
  background: var(--color-surface);
}
.input-textarea:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

/* 发送按钮 */
.send-btn {
  flex-shrink: 0;
  height: 42px;
  min-width: 72px;
  padding: 0 16px;
  border: none;
  border-radius: var(--radius-md);
  background: var(--color-primary);
  color: #fff;
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
  transition: background 0.2s, opacity 0.2s;
  display: flex;
  align-items: center;
  justify-content: center;
}
.send-btn:hover:not(:disabled) {
  background: var(--color-primary-light);
}
.send-btn:disabled {
  background: #a0aec0;
  cursor: not-allowed;
  opacity: 0.7;
}
.send-btn-loading {
  background: var(--color-primary-light) !important;
}

/* 加载旋转动画 */
.send-spinner {
  width: 16px;
  height: 16px;
  border: 2px solid rgba(255, 255, 255, 0.4);
  border-top-color: #fff;
  border-radius: 50%;
  animation: spin 0.7s linear infinite;
}
@keyframes spin {
  to { transform: rotate(360deg); }
}

.input-hint {
  margin-top: 6px;
  font-size: 11px;
  color: var(--color-text-muted);
  text-align: right;
}
</style>
