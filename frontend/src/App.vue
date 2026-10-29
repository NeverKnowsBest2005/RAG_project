<script setup>
import { ref, nextTick, onMounted } from 'vue'
import { streamChat } from './api/protocol'
import MessageList from './components/MessageList.vue'
import InputArea from './components/InputArea.vue'

// ========== 对话状态 ==========
// 每条消息：{ id, role:'user'|'bot', content, sources, status:'loading'|'done'|'error', error, toolStatus }
const messages = ref([])
const inputText = ref('')
const isRequesting = ref(false)

let currentCancel = null
let msgSeq = 0
let sessionId = null

const scrollRef = ref(null)

const scrollToBottom = async () => {
  await nextTick()
  if (scrollRef.value) scrollRef.value.scrollTop = scrollRef.value.scrollHeight
}

/** 按 id 更新某条消息的字段（整体替换对象以触发响应式）。 */
const patchMessage = (id, patch) => {
  const idx = messages.value.findIndex((m) => m.id === id)
  if (idx === -1) return
  messages.value[idx] = { ...messages.value[idx], ...patch }
}

/** 往某条消息的可变字段上追加文本。 */
const appendToMessage = (id, field, text) => {
  const idx = messages.value.findIndex((m) => m.id === id)
  if (idx === -1) return
  messages.value[idx] = { ...messages.value[idx], [field]: (messages.value[idx][field] ?? '') + text }
}

// ========== 核心：跑一条流 ==========
// 主流程和「重新提问」共用这一个函数，避免两套逻辑走岔。
const runStream = (botMsg, question) => {
  currentCancel = streamChat(
    question,
    {
      onStart: (e) => {
        sessionId = e.session_id
      },
      onDelta: (delta) => {
        appendToMessage(botMsg.id, 'content', delta)
        scrollToBottom()
      },
      onToolCall: () => {
        // 检索中是一个临时状态，绝不能拼进 content（否则会被当成答案）
        patchMessage(botMsg.id, { toolStatus: '正在检索知识库…' })
      },
      onToolResult: () => {
        patchMessage(botMsg.id, { toolStatus: '' })
      },
      onCitation: (refs) => {
        patchMessage(botMsg.id, { sources: refs })
      },
      onDone: () => {
        patchMessage(botMsg.id, { status: 'done', toolStatus: '' })
        isRequesting.value = false
        currentCancel = null
        scrollToBottom()
      },
      onError: (code, message) => {
        patchMessage(botMsg.id, {
          status: 'error',
          error: message || '请求失败，请重试',
          toolStatus: '',
        })
        isRequesting.value = false
        currentCancel = null
      },
    },
    { sessionId },
  )
}

// ========== 发送提问 ==========
const handleSend = () => {
  const question = inputText.value.trim()
  if (!question || isRequesting.value) return

  messages.value.push({
    id: ++msgSeq,
    role: 'user',
    content: question,
    sources: [],
    status: 'done',
    error: '',
    toolStatus: '',
  })

  const botMsg = {
    id: ++msgSeq,
    role: 'bot',
    content: '',
    sources: [],
    status: 'loading',
    error: '',
    toolStatus: '',
  }
  messages.value.push(botMsg)

  inputText.value = ''
  isRequesting.value = true
  scrollToBottom()

  runStream(botMsg, question)
}

// ========== 重新提问（针对失败的那条消息）==========
const handleRetry = (botMsg) => {
  if (isRequesting.value) return

  const idx = messages.value.findIndex((m) => m.id === botMsg.id)
  if (idx === -1) return

  // 向前找到对应的用户问题
  let question = ''
  for (let i = idx - 1; i >= 0; i -= 1) {
    if (messages.value[i].role === 'user') {
      question = messages.value[i].content
      break
    }
  }
  if (!question) return

  patchMessage(botMsg.id, { content: '', sources: [], status: 'loading', error: '', toolStatus: '' })
  isRequesting.value = true
  scrollToBottom()

  runStream(botMsg, question)
}

onMounted(() => {
  scrollToBottom()
})
</script>

<template>
  <div class="app">
    <!-- 顶部标题栏 -->
    <header class="app-header">
      <div class="header-inner">
        <div class="header-logo">
          <span class="logo-icon">KB</span>
        </div>
        <div class="header-title">
          <h1>企业智能知识库问答系统</h1>
          <p>基于 RAG 检索增强生成的企业制度问答</p>
        </div>
      </div>
    </header>

    <!-- 主体：上面对话列表 + 下面输入区 -->
    <main class="app-main">
      <div class="chat-wrapper">
        <div class="chat-list" ref="scrollRef">
          <MessageList :messages="messages" @retry="handleRetry" />
        </div>

        <InputArea v-model="inputText" :disabled="isRequesting" @send="handleSend" />
      </div>
    </main>
  </div>
</template>

<style scoped>
.app {
  display: flex;
  flex-direction: column;
  height: 100%;
}

/* 顶部标题栏 */
.app-header {
  background: linear-gradient(135deg, var(--color-primary) 0%, var(--color-primary-light) 100%);
  color: #fff;
  flex-shrink: 0;
  box-shadow: var(--shadow-md);
}
.header-inner {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  max-width: 960px;
  margin: 0 auto;
  padding: var(--space-2) var(--space-3);
}
.header-logo {
  flex-shrink: 0;
}
.logo-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  background: rgba(255, 255, 255, 0.18);
  border: 1px solid rgba(255, 255, 255, 0.3);
  border-radius: var(--radius-md);
  font-weight: 700;
  font-size: 15px;
  letter-spacing: 1px;
}
.header-title h1 {
  font-size: 18px;
  font-weight: 600;
  line-height: 1.3;
}
.header-title p {
  font-size: 12px;
  opacity: 0.8;
  margin-top: 2px;
}

/* 主体 */
.app-main {
  flex: 1;
  overflow: hidden;
  display: flex;
  justify-content: center;
}
.chat-wrapper {
  display: flex;
  flex-direction: column;
  width: 100%;
  max-width: 960px;
  height: 100%;
  background: var(--color-surface);
  border-left: 1px solid var(--color-border);
  border-right: 1px solid var(--color-border);
}
.chat-list {
  flex: 1;
  overflow-y: auto;
  padding: var(--space-3);
}
</style>
