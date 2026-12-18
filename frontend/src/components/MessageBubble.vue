<script setup>
import { computed } from 'vue'
import SourcePanel from './SourcePanel.vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import AgentExecution from './AgentExecution.vue'
import NpcWriteback from './NpcWriteback.vue'
import { runtimeConfig } from '../config/runtime'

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
const emit = defineEmits([
  'retry',
  'open-citation'
])

const isUser = computed(() => props.message.role === 'user')
const isLoading = computed(() => props.message.role === 'bot' && props.message.status === 'loading')
const isError = computed(() => props.message.role === 'bot' && props.message.status === 'error')
const showSources = computed(() => props.message.role === 'bot' && props.message.sources && props.message.sources.length > 0)
const enableNpc = runtimeConfig.ENABLE_NPC
const enableSkill = runtimeConfig.ENABLE_SKILL

const writebacks = computed(() =>
  Object.entries(
    props.message.agentWritebacks || {}
  )
)

const showAgentExecution = computed(() =>
  (
    enableSkill &&
    (props.message.agentSkills || []).length > 0
  ) ||
  (
    (enableNpc || enableSkill) &&
    (props.message.agentTools || []).length > 0
  )
)

const onRetry = () => emit('retry', props.message)

function onOpenCitation(source) {
  emit('open-citation', source)
}


const renderMdHtml = computed(() => {
  const text = props.message.content || ''
  const raw = marked.parse(text)

  // 保留安全过滤
  const safeHtml = DOMPurify.sanitize(raw)

  const container = document.createElement('div')
  container.innerHTML = safeHtml

  const refs = new Set(
    (props.message.sources || []).map(
      source => String(source.ref_id)
    )
  )

  // 仅处理普通正文中的引用，不修改代码块和链接
  const walker = document.createTreeWalker(
    container,
    NodeFilter.SHOW_TEXT
  )

  const nodes = []
  let node

  while ((node = walker.nextNode())) {
    if (!node.parentElement?.closest(
      'pre, code, a, button'
    )) {
      nodes.push(node)
    }
  }

  for (const textNode of nodes) {
    const value = textNode.textContent || ''
    const pattern = /\[(\d+)\]/g
    const fragment = document.createDocumentFragment()

    let last = 0
    let match

    while ((match = pattern.exec(value))) {
      fragment.append(
        document.createTextNode(
          value.slice(last, match.index)
        )
      )

      if (refs.has(match[1])) {
        const button = document.createElement('button')
        button.type = 'button'
        button.className = 'inline-citation'
        button.dataset.refId = match[1]
        button.textContent = match[0]
        button.title = '查看引用来源'
        fragment.append(button)
      } else {
        // 未匹配到真实引用时保留原文字
        fragment.append(
          document.createTextNode(match[0])
        )
      }

      last = pattern.lastIndex
    }

    if (last > 0) {
      fragment.append(
        document.createTextNode(value.slice(last))
      )

      textNode.replaceWith(fragment)
    }
  }

  return container.innerHTML
})

function handleCitationClick(event) {
  const target = event.target

  if (!(target instanceof Element)) return

  const button = target.closest(
    'button.inline-citation[data-ref-id]'
  )

  if (!button) return

  const refId = button.dataset.refId

  const source = (props.message.sources || []).find(
    item => String(item.ref_id) === refId
  )

  if (source) {
    emit('open-citation', source)
  }
}
</script>


<template>
  <div class="bubble-row" :class="isUser ? 'is-user' : 'is-bot'">
    <div class="avatar" :class="isUser ? 'avatar-user' : 'avatar-bot'">
      {{ isUser ? '我' : 'AI' }}
    </div>

    <div class="bubble-content">
      <!-- 气泡主体 -->
      <div class="bubble" :class="isUser ? 'bubble-user' : 'bubble-bot'">
        <!-- 用户消息直接显示 -->
        <template v-if="isUser">
          <span class="bubble-text">{{ message.content }}</span>
        </template>

        <!-- 机器人消息 -->
        <template v-else>

<div
  v-if="enableNpc && message.npcResult"
  class="npc-identity"
>
  <strong>{{ message.npcResult.npcName }}</strong>

  <span v-if="message.npcDepartment">
    · {{ message.npcDepartment }}
  </span>
</div>
        
<div
  v-if="message.memory?.compressed"
  class="memory-notice"
>
  🧠 已压缩历史上下文
  <span v-if="message.memory.kept_turns != null">
    · 保留最近 {{ message.memory.kept_turns }} 轮
  </span>
</div>

<div
  v-if="message.memory?.applied_preferences?.length"
  class="memory-notice"
>
  已应用偏好：
  {{ message.memory.applied_preferences.join('、') }}
</div>

<div
  v-if="message.toolStatus && !showAgentExecution"
  class="tool-notice"
  role="status"
>
  {{ message.toolStatus }}
</div>

<AgentExecution
  v-if="showAgentExecution"
  :skills="message.agentSkills || []"
  :tools="message.agentTools || []"
  :show-skills="enableSkill"
  :show-tools="enableNpc || enableSkill"
/>
          <!-- 加载中（尚无文本）-->
          <div v-if="isLoading && !message.content" class="loading-dots">
            <span></span><span></span><span></span>
          </div>

          <!-- 流式文本 Markdown渲染 -->
          <div v-else class="bubble-text">
            <div
              class="md-body"
              v-html="renderMdHtml"
              @click="handleCitationClick"
            ></div>
             <span v-if="isLoading" class="cursor-blink">▋</span>
          </div>
          <div
            v-for="(warning, i) in (message.warnings || [])"
            :key="i"
            class="warning-notice"
          >
            ⚠ {{ warning }}
          </div>

<div
  v-if="enableNpc && message.npcResult"
  class="npc-result-card"
>
  <strong>NPC 答疑结果</strong>

  <div
    :class="
      message.npcResult.writebackConfirmed
        ? 'npc-success'
        : 'npc-pending'
    "
  >
    {{
      message.npcResult.writebackConfirmed
        ? '✓ 已回写'
        : '回写结果未确认'
    }}
  </div>

  <div
    v-if="message.npcResult.writebackConfirmed"
  >
    回写记录：
    #{{ message.npcResult.writebackId }}
  </div>

  <div>
    {{
      message.npcResult.resolved
        ? '问题已解决'
        : '问题尚未解决'
    }}
  </div>

  <div v-if="message.npcResult.ticketNo">
    已转工单：
    {{ message.npcResult.ticketNo }}
  </div>
</div>

<div
  v-else-if="
    enableNpc &&
    message.npcRequested &&
    message.status === 'done'
  "
  class="npc-result-card npc-pending"
>
  本轮未收到 NPC 回写确认事件。
</div>

<div
  v-if="
    enableSkill &&
    message.agentSummary?.tokensSaved > 0
  "
  class="memory-notice"
>
  后端报告节省
  {{ message.agentSummary.tokensSaved }}
  tokens
</div>

<template v-if="enableNpc">
  <NpcWriteback
    v-for="[callId, result] in writebacks"
    :key="callId"
    :result="result"
  />
</template>

          <!-- 错误状态 -->
          <div v-if="isError" class="error-box">
            <div class="error-text">⚠ {{ message.error }}</div>
            <button class="retry-btn" @click="onRetry">重新提问</button>
          </div>
        </template>
      </div>

      <!-- 引用来源面板（仅 bot 且有来源时）-->
      <SourcePanel
        v-if="showSources && !isError"
        :sources="message.sources"
        :loading="isLoading"
        @open-citation="onOpenCitation"
      />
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
  min-width: 0;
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
.whitespace-pre-wrap {
  white-space: pre-wrap;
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
/* ---- Markdown渲染样式 ---- */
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
  border-left:3px solid #4285f4;
  padding-left:8px;
}
.md-body :deep(p) {
  margin:4px 0;
}
.md-body :deep(strong) {
  font-weight:600;
}
.md-body :deep(ul), .md-body :deep(ol) {
  padding-left:22px;
  margin:6px 0;
}
.md-body :deep(code) {
  background:#f1f3f4;
  padding: 2px 4px;
  border-radius:4px;
  font-family:monospace;
}
.memory-notice,
.tool-notice {
  padding: 6px 10px;
  margin-bottom: 8px;
  border-radius: 6px;
  font-size: 12px;
  color: #475569;
  background: #f1f5f9;
}

.memory-notice {
  background: #eff6ff;
  color: #2563eb;
}

.warning-notice {
  padding: 8px 10px;
  margin-top: 8px;
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 6px;
  color: #92400e;
  font-size: 12px;
}
.md-body :deep(.inline-citation) {
  display: inline;
  padding: 1px 5px;
  margin: 0 2px;
  border: none;
  border-radius: 4px;
  background: #dbeafe;
  color: #1d4ed8;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.md-body :deep(.inline-citation:hover) {
  background: #bfdbfe;
  text-decoration: underline;
}

.npc-identity {
  font-size: 13px;
  color: #2563eb;
  margin-bottom: 10px;
  padding-bottom: 8px;
  border-bottom: 1px solid #e2e8f0;
}

.npc-result-card {
  margin-top: 12px;
  padding: 12px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.8;
  overflow-wrap: anywhere;
}

.npc-success {
  color: #15803d;
  font-weight: 600;
}

.npc-pending {
  color: #a16207;
}
</style>
