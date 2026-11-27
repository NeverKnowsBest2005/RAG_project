<script setup>
import { ref, computed, nextTick, onMounted, watch } from 'vue'
import { streamChat } from './api/protocol'
import { sessionApi } from './api/services'
import { DEMO_USER_ID } from './api/client'
import MessageList from './components/MessageList.vue'
import InputArea from './components/InputArea.vue'
import KnowledgeBaseView from './views/KnowledgeBaseView.vue'
import CitationDrawer from './components/CitationDrawer.vue'
import SessionSidebar from './components/SessionSidebar.vue'
import MemoryPanel from './components/MemoryPanel.vue'

/* 新增：视图切换状态 */
const activeView = ref('chat')

/* ========== 对话状态 ========== */
/* 每条消息结构： 
 { 
  id, role: 'user'|'bot', 
  content: '', 
  sources: [], 
  status: 'loading'|'done'|'error', 
  error: '' 
 } 
*/


/* ========== 真实后端会话管理 ========== */
const sessions = ref([])
const activeSessionId = ref('')
// 仅记录用户最后选中的会话，不保存聊天内容
const ACTIVE_SESSION_KEY = `rag-active-session-${DEMO_USER_ID}`

function readActiveSession() {
  try {
    return localStorage.getItem(ACTIVE_SESSION_KEY) || ''
  } catch {
    return ''
  }
}

watch(activeSessionId, (id) => {
  try {
    if (id) {
      localStorage.setItem(ACTIVE_SESSION_KEY, id)
    } else {
      localStorage.removeItem(ACTIVE_SESSION_KEY)
    }
  } catch {
    // 浏览器禁止本地存储时，不影响正常聊天
  }
})
const sessionBusy = ref(false)
const sessionError = ref('')

// 让现有的 MessageList 继续使用原来的消息结构
const messages = computed({
  get() {
    return sessions.value.find(
      s => s.id === activeSessionId.value
    )?.messages ?? []
  },
  set(nextMessages) {
    const session = sessions.value.find(
      s => s.id === activeSessionId.value
    )
    if (session) session.messages = nextMessages
  }
})
function toSession(record) {
  return {
    id: record.session_id,
    name: record.title || '新对话',
    messages: []
  }
}
function toMessage(record) {
  return {
    id: record.message_id,
    role: record.role === 'assistant' ? 'bot' : record.role,
    content: record.content || '',
    sources: record.refs || [],
    status: 'done',
    error: ''
  }
}
// 页面加载时读取真实会话
async function loadSessions() {
  sessionBusy.value = true
  sessionError.value = ''
  try {
    const result = await sessionApi.list()
    sessions.value = (result.items || []).map(toSession)
    if (sessions.value.length) {
      const savedId = readActiveSession()

      const savedSession = sessions.value.find(
      s => s.id === savedId
    )

      activeSessionId.value =
        savedSession?.id || sessions.value[0].id

      await loadSessionMessages(activeSessionId.value)
    } else {
      activeSessionId.value = ''
    }
  } catch (error) {
    sessionError.value =
      error instanceof Error ? error.message : '加载会话失败'
    console.error('加载会话失败', error)
  } finally {
    sessionBusy.value = false
  }
}
// 加载某个会话的历史消息
async function loadSessionMessages(id) {
  const result = await sessionApi.messages(id)
  const session = sessions.value.find(s => s.id === id)
  if (session) {
    session.messages = (result.items || []).map(toMessage)
  }
  if (activeSessionId.value === id) {
    await scrollToBottom()
  }
}
// 创建真实会话
async function createSession() {
  if (isRequesting.value || sessionBusy.value) return
  sessionBusy.value = true
  sessionError.value = ''
  try {
    const record = await sessionApi.create({
      title: '新对话'
    })
    const newSession = toSession(record)
    sessions.value.unshift(newSession)
    activeSessionId.value = newSession.id
    citationVisible.value = false
  } catch (error) {
    sessionError.value =
      error instanceof Error ? error.message : '创建会话失败'
  } finally {
    sessionBusy.value = false
  }
}
// 切换会话并加载历史
async function switchSession(id) {
  if (isRequesting.value || sessionBusy.value) return
  if (!sessions.value.some(s => s.id === id)) return
  sessionBusy.value = true
  sessionError.value = ''
  try {
    await loadSessionMessages(id)
    activeSessionId.value = id
    citationVisible.value = false
    await scrollToBottom()
  } catch (error) {
    sessionError.value =
      error instanceof Error ? error.message : '切换会话失败'
  } finally {
    sessionBusy.value = false
  }
}
// 真实重命名
async function renameSession(id, name) {
  if (sessionBusy.value || isRequesting.value) return
  sessionBusy.value = true
  sessionError.value = ''
  try {
    const record = await sessionApi.rename(id, name)

    const session = sessions.value.find(s => s.id === id)
    if (session) session.name = record.title
  } catch (error) {
    sessionError.value =
      error instanceof Error ? error.message : '重命名失败'
  } finally {
    sessionBusy.value = false
  }
}
// 真实删除
async function deleteSession(id) {
  if (sessionBusy.value || isRequesting.value) return
  sessionBusy.value = true
  sessionError.value = ''
  try {
    await sessionApi.remove(id)
    sessions.value = sessions.value.filter(s => s.id !== id)
    if (activeSessionId.value === id) {
      activeSessionId.value = sessions.value[0]?.id || ''
      citationVisible.value = false
      if (activeSessionId.value) {
        await loadSessionMessages(activeSessionId.value)
      }
    }
  } catch (error) {
    sessionError.value =
      error instanceof Error ? error.message : '删除会话失败'
  } finally {
    sessionBusy.value = false
  }
}

// 引用查看器是否显示
const citationVisible = ref(false)
// 当前选中的真实引用数据
const currentCitation = ref({
  doc_id: '',
  doc_name: '',
  page_no: 0,
  start_line: 0,
  end_line: 0,
  snippet: ''
})

const inputText = ref('')
const isRequesting = ref(false)
let currentCancel = null
let msgSeq = Math.max(0, ...sessions.value.flatMap(
  s => s.messages.map(m => typeof m.id === 'number' ? m.id : 0)
))

/* 对话列表滚动容器引用 */
const scrollRef = ref(null)

/* 自动滚动到底部 */
const scrollToBottom = async () => {
  await nextTick()
  if (scrollRef.value) {
    scrollRef.value.scrollTop = scrollRef.value.scrollHeight
  }
}


/* ========== 统一流式聊天处理 ========== */

function runChat(question, botId) {
  const sessionId = activeSessionId.value

  // 始终更新请求所属的会话，避免消息串到其他会话
  function updateBot(patch) {
    const session = sessions.value.find(
      s => s.id === sessionId
    )

    if (!session) return

    const idx = session.messages.findIndex(
      m => m.id === botId
    )

    if (idx === -1) return

    const old = session.messages[idx]

    session.messages[idx] = {
      ...old,
      ...(typeof patch === 'function'
        ? patch(old)
        : patch)
    }
  }

  let currentTool = ''

  isRequesting.value = true

  currentCancel = streamChat(question, {
    onDelta: (token) => {
      updateBot(msg => ({
        content: msg.content + token,
        status: 'loading'
      }))
      scrollToBottom()
    },

    onCitation: (refs) => {
      updateBot({
        sources: refs || []
      })
    },

    // 只有后端实际发送 memory 事件才展示
    onMemory: (event) => {
      updateBot({
        memory: event
      })
    },

    onToolCall: (event) => {
      currentTool = event.tool || ''

      const labels = {
        kb_search: '正在检索知识库…',
        kb_get_document: '正在读取文档…',
        ticket_create: '正在创建工单…',
        ticket_query: '正在查询工单…'
      }

      updateBot({
        toolStatus: labels[currentTool] ||
          '正在调用工具…'
      })

      scrollToBottom()
    },

    onToolResult: (event) => {
      const names = {
        kb_search: '知识库检索',
        kb_get_document: '文档读取',
        ticket_create: '工单创建',
        ticket_query: '工单查询'
      }

      const tool = event.tool || currentTool
      const label = names[tool] || '工具调用'

      const suffix = typeof event.hit_count === 'number'
        ? ` · 命中 ${event.hit_count} 个片段`
        : ''

      updateBot({
        toolStatus: event.ok === true
          ? `${label}成功${suffix}`
          : event.ok === false
            ? `${label}失败`
            : `${label}已返回结果`
      })
    },

    onDone: () => {
      updateBot({
        status: 'done'
      })

      isRequesting.value = false
      currentCancel = null
      scrollToBottom()
    },

    onError: (code, msg, fatal = true) => {
      const text = msg || '请求失败，请重试'
      const detail = code ? `[${code}] ${text}` : text

      // 非致命错误：保留回答，让流式输出继续
      if (fatal === false) {
        updateBot(old => ({
          warnings: [
            ...(old.warnings || []),
            detail
          ]
        }))
        return
      }

      // 致命错误：停止加载并提供重试入口
      updateBot({
        status: 'error',
        error: detail,
        toolStatus: ''
      })

      isRequesting.value = false
      currentCancel = null
    }
  }, {
    sessionId
  })
}

/* ========== 发送提问 ========== */
const handleSend = () => {
  const question = inputText.value.trim()
  if (
    !question ||
    isRequesting.value ||
    sessionBusy.value
  ) return
  if (!activeSessionId.value) {
    sessionError.value = '请先点击左侧“新建”，创建一个会话'
    return
  }
  sessionError.value = ''
  messages.value.push({
    id: `local-${++msgSeq}`,
    role: 'user',
    content: question,
    sources: [],
    status: 'done'
  })
  const botId = `local-${++msgSeq}`
  messages.value.push({
    id: botId,
    role: 'bot',
    content: '',
    sources: [],
    status: 'loading',
    error: '',
    warnings: [],
    memory: null,
    toolStatus: ''
  })
  inputText.value = ''
  scrollToBottom()
  runChat(question, botId)
}

/* ========== 失败重试 ========== */
const handleRetry = (botMsg) => {
  if (
    isRequesting.value ||
    sessionBusy.value ||
    !activeSessionId.value
  ) return
  const idx = messages.value.findIndex(
    m => m.id === botMsg.id
  )
  if (idx === -1) return
  let question = ''
  for (let i = idx - 1; i >= 0; i--) {
    if (messages.value[i].role === 'user') {
      question = messages.value[i].content
      break
    }
  }
  if (!question) return
  messages.value[idx] = {
    ...messages.value[idx],
    content: '',
    sources: [],
    status: 'loading',
    error: '',
    warnings: [],
    memory: null,
    toolStatus: ''
  }
  scrollToBottom()
  runChat(question, botMsg.id)
}

onMounted(() => {
  void loadSessions()
})

function handleOpenCitation(source) {
  if (!source) return

  currentCitation.value = {
    doc_id: source.doc_id ?? source.docId ?? '',
    doc_name: source.doc_name ??
      source.docName ?? '未知文档',

    page_no: source.page_no ??
      source.locator?.page_no ??
      source.pageNo ?? 0,

    start_line: source.start_line ??
      source.locator?.start_line ??
      source.startLine ?? 0,

    end_line: source.end_line ??
      source.locator?.end_line ??
      source.endLine ?? 0,

    snippet: source.text ?? source.snippet ?? ''
  }

  citationVisible.value = true
}

</script>

<template>
<div class="app-shell">
  <!-- 顶部导航栏：切换按钮 -->
  <header class="app-header">
    <div class="header-inner">
      <div class="header-title">
        <h1>企业智能知识库问答系统</h1>
      </div>
      <nav class="nav-tabs">
        <button
          class="nav-btn"
          :class="{ active: activeView === 'chat' }"
          @click="activeView = 'chat'"
        >
          聊天对话
        </button>
        <button
          class="nav-btn"
          :class="{ active: activeView === 'knowledge' }"
          @click="activeView = 'knowledge'"
        >
          知识库管理
        </button>
        <button
          class="nav-btn"
          :class="{ active: activeView === 'memory' }"
          @click="activeView = 'memory'"
        >
          记忆与偏好
        </button>
      </nav>
    </div>
  </header>

  <main class="app-main">
    <!-- Chat session sidebar + message pane -->
    <div v-if="activeView === 'chat'" class="chat-layout">
      <SessionSidebar
        :sessions="sessions"
        :current-id="activeSessionId"
        :busy="isRequesting || sessionBusy"
        @create-session="createSession"
        @switch-session="switchSession"
        @rename-session="renameSession"
        @delete-session="deleteSession"
      />
      <p v-if="sessionError" class="session-error">
        {{ sessionError }}
      </p>
      <div class="chat-wrapper">
        <div class="chat-list" ref="scrollRef">
          <MessageList
            :messages="messages"
            @retry="handleRetry"
            @open-citation="handleOpenCitation"
          />
        </div>
        <InputArea
          v-model="inputText"
          :disabled="isRequesting || sessionBusy"
          @send="handleSend"
        />
      </div>
    </div>

    <!-- 知识库管理页面 -->
    <KnowledgeBaseView v-if="activeView === 'knowledge'" />
    <!-- 记忆与偏好管理页面 -->
    <div v-if="activeView === 'memory'" class="memory-view">
      <MemoryPanel />
    </div>
  </main>
  <CitationDrawer
    v-model:visible="citationVisible"
    :doc_id="currentCitation.doc_id"
    :doc_name="currentCitation.doc_name"
    :page_no="currentCitation.page_no"
    :start_line="currentCitation.start_line"
    :end_line="currentCitation.end_line"
    :snippet="currentCitation.snippet"
  />
</div>
</template>


<style scoped>
.app-shell {
  display: flex;
  flex-direction: column;
  height: 100vh;
  background: #f5f7fa;
  color: #1f2937;
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC',
    'Microsoft YaHei', sans-serif;
}

.app-header {
  background: #ffffff;
  border-bottom: 1px solid #e5e7eb;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.04);
}
.header-inner {
  max-width: 1280px;
  margin: 0 auto;
  padding: 0 24px;
  height: 60px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.header-title h1 {
  font-size: 18px;
  font-weight: 600;
  color: #111827;
  margin: 0;
}
.nav-tabs {
  display: flex;
  gap: 8px;
}
.nav-btn {
  appearance: none;
  border: 1px solid transparent;
  background: transparent;
  color: #6b7280;
  font-size: 14px;
  font-weight: 500;
  padding: 8px 18px;
  border-radius: 8px;
  cursor: pointer;
  transition: all 0.2s ease;
}
.nav-btn:hover {
  background: #f3f4f6;
  color: #1f2937;
}
.nav-btn.active {
  background: #2563eb;
  color: #ffffff;
  border-color: #2563eb;
}
.nav-btn.active:hover {
  background: #1d4ed8;
  border-color: #1d4ed8;
  color: #ffffff;
}
.app-main {
  flex: 1;
  min-height: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
.chat-layout {
  display: flex;
  flex: 1;
  min-height: 0;
  width: 100%;
}
.chat-layout > :first-child {
  height: 100%;
}
.chat-wrapper {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 0;
  width: 100%;
  min-width: 0;
  max-width: 960px;
  margin: 0 auto;
  background: #ffffff;
  border-left: 1px solid #e5e7eb;
  border-right: 1px solid #e5e7eb;
}
.chat-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 16px;
}
@media (max-width: 700px) {
  .chat-layout > :first-child {
    width: 190px;
  }
}
/* 记忆与偏好页面 */
.memory-view {
  flex: 1;
  min-height: 0;
  overflow-y: auto;

  display: flex;
  justify-content: center;
  align-items: flex-start;

  padding: 32px 24px;
  background: #f5f7fa;
}
</style>