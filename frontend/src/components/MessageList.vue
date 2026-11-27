<script setup>
import MessageBubble from './MessageBubble.vue'

// 对话列表组件：渲染所有消息气泡
defineProps({
  messages: {
    type: Array,
    default: () => [],
  },
})

// 转发重试事件
const emit = defineEmits([
  'retry',
  'open-citation'
])
const onRetry = (msg) => emit('retry', msg)

function onOpenCitation(source) {
  emit('open-citation', source)
}

</script>

<template>
  <div class="message-list">
    <!-- 空状态引导 -->
    <div v-if="messages.length === 0" class="empty-state">
      <div class="empty-icon">💬</div>
      <h2>欢迎使用企业智能知识库</h2>
      <p>在下方输入您的问题，系统将基于企业内部文档为您提供解答</p>
    </div>

    <!-- 消息气泡列表 -->
    <MessageBubble
      v-for="msg in messages"
      :key="msg.id"
      :message="msg"
      @retry="onRetry"
      @open-citation="onOpenCitation"
    />
  </div>
</template>

<style scoped>
.message-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

/* 空状态 */
.empty-state {
  text-align: center;
  padding: var(--space-4) var(--space-2);
  color: var(--color-text-muted);
}
.empty-icon {
  font-size: 48px;
  margin-bottom: var(--space-2);
}
.empty-state h2 {
  font-size: 18px;
  color: var(--color-text);
  font-weight: 600;
  margin-bottom: var(--space-1);
}
.empty-state p {
  font-size: 13px;
}
</style>
