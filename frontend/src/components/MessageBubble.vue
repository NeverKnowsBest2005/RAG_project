<script setup>
import { computed } from 'vue'
import SourcePanel from './SourcePanel.vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'

marked.setOptions({
  gfm: true,
  breaks: true,
})

const props = defineProps({
  message: {
    type: Object,
    required: true,
  },
})
const emit = defineEmits(['retry'])

const isUser = computed(() => props.message.role === 'user')
const isLoading = computed(() => props.message.role === 'bot' && props.message.status === 'loading')
const isError = computed(() => props.message.role === 'bot' && props.message.status === 'error')
const hasSources = computed(
  () => props.message.role === 'bot' && Array.isArray(props.message.sources) && props.message.sources.length > 0,
)

const onRetry = () => emit('retry', props.message)

// 流式过程中每个 token 都会重算一次 Markdown，开销可接受；
// 但必须经过 DOMPurify，防止模型输出里的 <script> 被注入。
const renderMdHtml = computed(() => {
  const text = props.message.content || ''
  return DOMPurify.sanitize(marked.parse(text))
})
</script>

<template>
  <div class="bubble-row" :class="isUser ? 'is-user' : 'is-bot'">
    <div class="avatar" :class="isUser ? 'avatar-user' : 'avatar-bot'">
      {{ isUser ? '我' : 'AI' }}
    </div>

    <div class="bubble-content">
      <!-- 气泡主体 -->
      <div class="bubble" :class="isUser ? 'bubble-user' : 'bubble-bot'">
        <!-- 用户消息 -->
        <span v-if="isUser" class="bubble-text">{{ message.content }}</span>

        <!-- 机器人消息 -->
        <template v-else>
          <!-- 尚无文本时的加载态 -->
          <div v-if="isLoading && !message.content" class="loading-dots">
            <span></span><span></span><span></span>
          </div>

          <!-- 流式文本（Markdown 渲染） -->
          <div v-else class="bubble-text">
            <div class="md-body" v-html="renderMdHtml"></div>
            <span v-if="isLoading" class="cursor-blink">▋</span>
          </div>

          <!-- 检索中的临时状态（不进入 content） -->
          <div v-if="isLoading && message.toolStatus" class="tool-status">
            <span class="tool-spinner"></span>{{ message.toolStatus }}
          </div>

          <!-- 错误态 -->
          <div v-if="isError" class="error-box">
            <div class="error-text">⚠ {{ message.error }}</div>
            <button class="retry-btn" type="button" @click="onRetry">重新提问</button>
          </div>
        </template>
      </div>

      <!-- 引用来源（仅机器人、有引用、且不是错误态时展示） -->
      <SourcePanel v-if="hasSources && !isError" :sources="message.sources" :loading="isLoading" />
    </div>
  </div>
</template>

<style scoped>
.bubble-row {
  display: flex;
  gap: var(--space-2);
  max-width: 100%;
}
.bubble-row.is-user {
  flex-direction: row-reverse;
}

/* 头像 */
.avatar {
  flex-shrink: 0;
  width: 36px;
  height: 36px;
  border-radius: var(--radius-md);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  font-weight: 600;
  color: #fff;
}
.avatar-user {
  background: var(--color-primary);
}
.avatar-bot {
  background: var(--color-accent);
}

.bubble-content {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  max-width: 78%;
}
.is-user .bubble-content {
  align-items: flex-end;
}

/* 气泡 */
.bubble {
  padding: 10px 14px;
  border-radius: var(--radius-lg);
  font-size: 14px;
  line-height: 1.7;
  word-break: break-word;
  box-shadow: var(--shadow-sm);
}
.bubble-user {
  background: var(--color-primary);
  color: #fff;
  border-bottom-right-radius: 4px;
}
.bubble-bot {
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  color: var(--color-text);
  border-bottom-left-radius: 4px;
}
.bubble-text {
  white-space: normal;
}

/* 流式光标 */
.cursor-blink {
  display: inline-block;
  animation: blink 1s steps(2) infinite;
  color: var(--color-primary);
  margin-left: 1px;
}
@keyframes blink {
  0%, 50% { opacity: 1; }
  51%, 100% { opacity: 0; }
}

/* 加载动画（三点）*/
.loading-dots {
  display: flex;
  gap: 5px;
  padding: 4px 0;
}
.loading-dots span {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--color-text-muted);
  animation: dot-bounce 1.2s infinite ease-in-out;
}
.loading-dots span:nth-child(2) { animation-delay: 0.15s; }
.loading-dots span:nth-child(3) { animation-delay: 0.3s; }
@keyframes dot-bounce {
  0%, 80%, 100% { transform: scale(0.6); opacity: 0.4; }
  40% { transform: scale(1); opacity: 1; }
}

/* 检索中状态 */
.tool-status {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 6px;
  font-size: 12px;
  color: var(--color-text-muted);
}
.tool-spinner {
  width: 10px;
  height: 10px;
  border: 2px solid var(--color-border);
  border-top-color: var(--color-primary);
  border-radius: 50%;
  animation: spin 0.7s linear infinite;
}
@keyframes spin {
  to { transform: rotate(360deg); }
}

/* 错误状态 */
.error-box {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  align-items: flex-start;
}
.error-text {
  color: var(--color-error);
  font-size: 13px;
}
.retry-btn {
  padding: 5px 14px;
  border: 1px solid var(--color-error);
  background: var(--color-error-bg);
  color: var(--color-error);
  border-radius: var(--radius-sm);
  font-size: 12px;
  cursor: pointer;
  transition: all 0.2s;
}
.retry-btn:hover {
  background: var(--color-error);
  color: #fff;
}

/* ---- Markdown 渲染样式 ---- */
.md-body {
  line-height: 1.7;
}
.md-body :deep(h1),
.md-body :deep(h2),
.md-body :deep(h3) {
  margin: 8px 0 4px;
  font-weight: 600;
}
.md-body :deep(h3) {
  font-size: 15px;
  border-left: 3px solid #4285f4;
  padding-left: 8px;
}
.md-body :deep(p) {
  margin: 4px 0;
}
.md-body :deep(strong) {
  font-weight: 600;
}
.md-body :deep(ul),
.md-body :deep(ol) {
  padding-left: 22px;
  margin: 6px 0;
}
.md-body :deep(code) {
  background: #f1f3f4;
  padding: 2px 4px;
  border-radius: 4px;
  font-family: monospace;
}
</style>
