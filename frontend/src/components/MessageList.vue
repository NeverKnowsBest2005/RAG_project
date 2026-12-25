<script setup>
import { BookOpen, ArrowUpRight } from 'lucide-vue-next'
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
  'suggest', 'retry',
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
      <div class="welcome"><BookOpen :size="30"/></div>
      <h2>今天想了解什么？</h2>
      <p>从企业文档中查找答案，查看引用原文。</p>
      <div class="suggestions">
        <button v-for="q in ['年假申请须提前几个工作日？','差旅报销需要哪些材料？','知识库接入规范']" :key="q" @click="emit('suggest', q)">{{ q }}<ArrowUpRight :size="15"/></button>
      </div>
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

.message-list {min-height:100%}
.empty-state {margin:auto;padding:16px 0}
.welcome {margin:0 auto 16px;display:grid;place-items:center;border-radius:18px;background:linear-gradient(135deg,#e1efff,#efedff);color:#3064e8;width:60px;height:60px}
.empty-state h2 {font-size:clamp(22px,2.3vw,30px);letter-spacing:-.5px}
.empty-state p {font-size:14px;color:#687993}
.suggestions {display:flex;gap:10px;flex-wrap:wrap;justify-content:center;margin:26px auto 0}
.suggestions button {display:flex;align-items:center;gap:10px;border:1px solid #dfe6ef;background:white;color:#40526c;border-radius:14px;padding:12px 15px;cursor:pointer;font-size:13px}
.suggestions button:hover {border-color:#9bbafa;background:#f6f9ff;color:#245dd6}
</style>
