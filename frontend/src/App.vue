<script setup>
import { Bot, X, PanelLeft, ChevronDown, Server, Layers } from 'lucide-vue-next'
import {
  ref,
  computed,
  nextTick,
  onMounted,
  onUnmounted,
  watch
} from 'vue'
import { streamChat } from './api/protocol'
import { sessionApi } from './api/services'
import { DEMO_USER_ID } from './api/client'
import MessageList from './components/MessageList.vue'
import InputArea from './components/InputArea.vue'
import KnowledgeBaseView from './views/KnowledgeBaseView.vue'
import CitationDrawer from './components/CitationDrawer.vue'
import SessionSidebar from './components/SessionSidebar.vue'
import MemoryPanel from './components/MemoryPanel.vue'
import DeploymentStatus from './components/DeploymentStatus.vue'
import { runtimeConfig } from './config/runtime'
import LoginView from './components/LoginView.vue'
import TotpVerify from './components/TotpVerify.vue'
import { useAuth } from './auth/useAuth'
import { authApi, authEndpoints } from './api/auth'
import { authSessionStore } from './auth/session'
import { authGuard } from './auth/authGuard'
import UserIdentity from './components/UserIdentity.vue'
import { PERMISSIONS, hasPermission } from './auth/permissions'
import { getCurrentUserId } from './auth/requestAuth'
import LogoutButton from './components/LogoutButton.vue'
import { createRequestScope } from './auth/requestScope'
import NpcSelector from './components/NpcSelector.vue'
import {
  normalizeToolCall,
  normalizeToolResult,
  upsertToolRecord,
  finalizeToolRecords,
  normalizeTicketResult
} from './agent/eventAdapter'
import TotpEnrollView from './components/TotpEnrollView.vue'
import {
  saveStoredSession,
  clearStoredSession,
  restoreStoredSession
} from './auth/sessionPersistence'
import { npcApi } from './api/npc'
import {
  normalizeSkillEvent,
  normalizeNpcEvent
} from './agent/v3Adapter'

/* 视图切换状态 */
const activeView = ref('chat')

// Agent 功能开关
const enableNpc = runtimeConfig.ENABLE_NPC
const enableSkill = runtimeConfig.ENABLE_SKILL

// 等待后端正式提供 NPC 角色目录
// 不在生产环境注入开发样例角色
const npcCatalog = ref([])
const assistantPanel = ref(null)
const statusPanel = ref(null)
function closeMobileSessions() { if (window.innerWidth <= 760) sessionsOpen.value = false }
const sessionsOpen = ref(!window.matchMedia('(max-width: 760px)').matches)
const selectedNpcId = ref('')

const npcLoading = ref(false)
const npcError = ref('')
const skillAuto = ref(true)

let npcRequestVersion = 0

// ========== 用户认证状态 ==========

const authRequired =
  runtimeConfig.ENABLE_LDAP ||
  runtimeConfig.ENABLE_TOTP

const {
  status: authStatus,
  error: authError,
  loading: authLoading,
  lockSeconds,
  isAuthenticated,
  requiresTotp,
  username: authUsername,

  requiresEnrollment,
  enrollment,
  restoreSession,

recoveryCodes,
enrollmentLoading,
activateEnrollment,
completeEnrollment,

  currentUser: authUser,

  login: handleLogin,
  verifyTotp: handleTotpVerify,
  backToLogin: handleBackToLogin,
  logout: authLogout,
  clearError: clearAuthError
} = useAuth(authApi, authSessionStore)

watch(
  authSessionStore.session,
  (current) => {
    if (!authRequired) return

    if (current) {
      saveStoredSession(current)
    } else {
      clearStoredSession()
    }
  },
  { flush: 'sync' }
)

if (authRequired) {
  void restoreSession(restoreStoredSession)
} else {
  clearStoredSession()
}

const canAccessWorkspace = computed(() =>
  !authRequired || isAuthenticated.value
)

// ========== 工作台导航权限 ==========

const canUseChat = computed(() =>
  hasPermission(PERMISSIONS.CHAT_USE) &&
  hasPermission(PERMISSIONS.SESSION_MANAGE)
)

const canUseKnowledge = computed(() =>
  hasPermission(PERMISSIONS.KB_READ)
)

const canUseMemory = computed(() =>
  hasPermission(PERMISSIONS.MEMORY_MANAGE)
)

const hasWorkspacePermission = computed(() =>
  canUseChat.value ||
  canUseKnowledge.value ||
  canUseMemory.value
)

function switchView(view) {
  if (!canAccessWorkspace.value) return

  const allowedViews = {
    chat: canUseChat.value,
    knowledge: canUseKnowledge.value,
    memory: canUseMemory.value
  }

  if (allowedViews[view] !== true) return

  activeView.value = view
}

watch(
  [
    canAccessWorkspace,
    canUseChat,
    canUseKnowledge,
    canUseMemory
  ],
  ([accessible, chat, knowledge, memory]) => {
    if (!accessible) return

    const allowedViews = {
      chat,
      knowledge,
      memory
    }

    if (allowedViews[activeView.value]) return

    if (chat) {
      activeView.value = 'chat'
    } else if (knowledge) {
      activeView.value = 'knowledge'
    } else if (memory) {
      activeView.value = 'memory'
    } else {
      activeView.value = ''
    }
  },
  { immediate: true }
)

const authFailureMessage =
  authGuard.failureMessage

function submitLogin(credentials) {
  authGuard.clearFailure()

  return handleLogin(credentials)
}

let authCheckTimer = null

function checkAuthSession() {
  if (
    authRequired &&
    authStatus.value === 'authenticated'
  ) {
    authGuard.checkSession()
  }
}

function handleVisibilityChange() {
  if (!document.hidden) {
    checkAuthSession()
  }
}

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

function getActiveSessionKey() {
  if (!canAccessWorkspace.value) {
    return null
  }

  try {
    const userId = getCurrentUserId()

    // 保留原有演示模式缓存键
    if (!authRequired) {
      return `rag-active-session-${userId}`
    }

    // 认证用户使用独立命名空间
    return `rag-active-session-auth-${encodeURIComponent(userId)}`

  } catch {
    return null
  }
}

function readActiveSession() {
  const key = getActiveSessionKey()

  if (!key) return ''

  try {
    return localStorage.getItem(key) || ''
  } catch {
    return ''
  }
}

watch(
  activeSessionId,

  id => {
    const key = getActiveSessionKey()

    if (!key) return

    try {
      if (id) {
        localStorage.setItem(key, id)
      } else {
        localStorage.removeItem(key)
      }
    } catch {
      // 本地存储不可用时不影响业务功能
    }
  },

  { flush: 'sync' }
)

const sessionBusy = ref(false)
const sessionError = ref('')

const workspaceScope = createRequestScope()
const workspaceMountKey = ref(0)

function isWorkspaceRequestCurrent(version) {
  return (
    workspaceScope.isCurrent(version) &&
    canAccessWorkspace.value
  )
}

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
  if (
    !canAccessWorkspace.value ||
    !canUseChat.value
  ) return

  const version = workspaceScope.capture()

  sessionBusy.value = true
  sessionError.value = ''
  try {
    const result = await sessionApi.list()

    if (!isWorkspaceRequestCurrent(version)) return

    sessions.value =
      (result.items || []).map(toSession)

    if (sessions.value.length) {
      const savedId = readActiveSession()

      const savedSession = sessions.value.find(
        s => s.id === savedId
      )

      activeSessionId.value =
        savedSession?.id ||
        sessions.value[0].id

      await loadSessionMessages(
        activeSessionId.value,
        version
      )
    } else {
      activeSessionId.value = ''
    }
  } catch (error) {
    if (!isWorkspaceRequestCurrent(version)) return

    sessionError.value =
      error instanceof Error
        ? error.message
        : '加载会话失败'

    console.error('加载会话失败', error)
  } finally {
    if (isWorkspaceRequestCurrent(version)) {
      sessionBusy.value = false
    }
  }
}
// 加载某个会话的历史消息
async function loadSessionMessages(
  id,
  version = workspaceScope.capture()
) {
  if (!isWorkspaceRequestCurrent(version)) return

  const result = await sessionApi.messages(id)

  if (!isWorkspaceRequestCurrent(version)) return

  const session = sessions.value.find(
    s => s.id === id
  )

  if (session) {
    session.messages =
      (result.items || []).map(toMessage)
  }
  if (activeSessionId.value === id) {
    await scrollToBottom()
  }
}
// 创建真实会话

async function createSession() {
  if (
    !canAccessWorkspace.value ||
    !canUseChat.value ||
    isRequesting.value ||
    sessionBusy.value
  ) return

  const version = workspaceScope.capture()

  sessionBusy.value = true
  sessionError.value = ''
  try {
    const record = await sessionApi.create({
      title: '新对话'
    })

    if (!isWorkspaceRequestCurrent(version)) return

    const newSession = toSession(record)
    sessions.value.unshift(newSession)
    activeSessionId.value = newSession.id
    citationVisible.value = false
    return newSession.id
  } catch (error) {
    if (!isWorkspaceRequestCurrent(version)) return

    sessionError.value =
      error instanceof Error
        ? error.message
        : '创建会话失败'

  } finally {
    if (isWorkspaceRequestCurrent(version)) {
      sessionBusy.value = false
    }
  }
}
// 切换会话并加载历史

async function switchSession(id) {
  if (
    !canAccessWorkspace.value ||
    !canUseChat.value ||
    isRequesting.value ||
    sessionBusy.value
  ) return

  if (!sessions.value.some(s => s.id === id)) return

  const version = workspaceScope.capture()

  sessionBusy.value = true
  sessionError.value = ''
  try {
    await loadSessionMessages(id, version)

    if (!isWorkspaceRequestCurrent(version)) return

    activeSessionId.value = id
    citationVisible.value = false
    await scrollToBottom()
  } catch (error) {
    if (!isWorkspaceRequestCurrent(version)) return

    sessionError.value =
      error instanceof Error
        ? error.message
        : '切换会话失败'

  } finally {
    if (isWorkspaceRequestCurrent(version)) {
      sessionBusy.value = false
    }
  }
}
// 真实重命名

async function renameSession(id, name) {
  if (
    !canAccessWorkspace.value ||
    !canUseChat.value ||
    sessionBusy.value ||
    isRequesting.value
  ) return

  const version = workspaceScope.capture()

  sessionBusy.value = true
  sessionError.value = ''
  try {
    const record = await sessionApi.rename(id, name)

    if (!isWorkspaceRequestCurrent(version)) return

    const session = sessions.value.find(
      s => s.id === id
    )

    if (session) {
      session.name = record.title
    }

  } catch (error) {
    if (!isWorkspaceRequestCurrent(version)) return

    sessionError.value =
      error instanceof Error
        ? error.message
        : '重命名失败'

  } finally {
    if (isWorkspaceRequestCurrent(version)) {
      sessionBusy.value = false
    }
  }
}
// 真实删除
async function deleteSession(id) {
  if (
    !canAccessWorkspace.value ||
    !canUseChat.value ||
    sessionBusy.value ||
    isRequesting.value
  ) return

  const version = workspaceScope.capture()

  sessionBusy.value = true
  sessionError.value = ''
  try {
    await sessionApi.remove(id)

    if (!isWorkspaceRequestCurrent(version)) return

    sessions.value = sessions.value.filter(
      s => s.id !== id
    )

    if (activeSessionId.value === id) {
      activeSessionId.value =
        sessions.value[0]?.id || ''

      citationVisible.value = false
      if (activeSessionId.value) {
        await loadSessionMessages(
          activeSessionId.value,
          version
        )
      }
    }
  } catch (error) {
    if (!isWorkspaceRequestCurrent(version)) return

    sessionError.value =
      error instanceof Error
        ? error.message
        : '删除会话失败'

  } finally {
    if (isWorkspaceRequestCurrent(version)) {
      sessionBusy.value = false
    }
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
let chatRequestVersion = 0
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

function isTicketTool(tool) {
  return (
    tool === 'ticket_create' ||
    tool === 'ticket_query'
  )
}

function applyAgentEvent(message, event, isResult) {
  const incoming = isResult
    ? normalizeToolResult(event)
    : normalizeToolCall(event)

  if (!incoming) return {}

  const previous = message.agentTools || []

  const records = upsertToolRecord(
    previous,
    incoming
  )

  // 重复事件或编号冲突不更新回写记录
  if (records === previous) return {}

  const patch = {
    agentTools: records
  }

  if (!isTicketTool(incoming.tool)) {
    return patch
  }

  const writebacks = {
    ...(message.agentWritebacks || {})
  }

  if (isResult) {
    const result = normalizeTicketResult(event)

    if (result) {
      writebacks[incoming.callId] = result
    }
  } else {
    writebacks[incoming.callId] = {
      status: 'pending',
      message: '等待工单工具返回结果'
    }
  }

  patch.agentWritebacks = writebacks

  return patch
}

function finishAgentRecords(message) {
  const writebacks = Object.fromEntries(
    Object.entries(
      message.agentWritebacks || {}
    ).map(([callId, result]) => [
      callId,
      result.status === 'pending'
        ? {
            ...result,
            status: 'unconfirmed',
            message: '事件流已结束，工单结果尚未确认'
          }
        : result
    ])
  )

  return {
    agentTools: finalizeToolRecords(
      message.agentTools || []
    ),
    agentWritebacks: writebacks
  }
}

/* ========== 统一流式聊天处理 ========== */

function runChat(question, botId, retryOptions) {
  if (
    !canAccessWorkspace.value ||
    !canUseChat.value
  ) return

  const sessionId = activeSessionId.value
const selectedNpc = enableNpc
  ? npcCatalog.value.find(
      item =>
        item.id === selectedNpcId.value &&
        item.enabled
    )
  : null

const agentOptions = retryOptions ?? {
  ...(selectedNpc
    ? { npcId: selectedNpc.id }
    : {}),

  ...(enableSkill
    ? { skillAuto: skillAuto.value }
    : {})
}

const requestNpc = npcCatalog.value.find(
  item => item.id === agentOptions.npcId
)
  const workspaceVersion =
    workspaceScope.capture()

  const chatVersion =
    ++chatRequestVersion

  function isCurrentChat() {
    return (
      isWorkspaceRequestCurrent(workspaceVersion) &&
      chatVersion === chatRequestVersion
    )
  }

  // 始终更新请求所属的会话，避免消息串到其他会话
  function updateBot(patch) {
    if (!isCurrentChat()) return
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
updateBot({
  agentOptions,
  npcRequested: agentOptions.npcId || null,
  npcDepartment: requestNpc?.title || '',
  npcResult: null,
  agentSummary: null
})
  let currentTool = ''

  isRequesting.value = true

  try {
    currentCancel = streamChat(question, {
    onDelta: (token) => {
      if (!isCurrentChat()) return
      updateBot(msg => ({
        content: msg.content + token,
        status: 'loading'
      }))
      scrollToBottom()
    },

    onCitation: (refs) => {
      if (!isCurrentChat()) return
      updateBot({
        sources: refs || []
      })
    },

    // 只有后端实际发送 memory 事件才展示
    onMemory: (event) => {
      if (!isCurrentChat()) return
      updateBot({
        memory: event
      })
    },

onSkill: (event) => {
  if (!isCurrentChat() || !enableSkill) return

  const record = normalizeSkillEvent(event)

  if (!record) return

  updateBot(old => ({
    agentSkills: [
      ...(old.agentSkills || []).filter(
        item =>
          item.executionId !== record.executionId
      ),
      record
    ]
  }))

  scrollToBottom()
},

onNpc: (event) => {
  if (!isCurrentChat() || !enableNpc) return

  const result = normalizeNpcEvent(event)

  if (!result) return

  const persona = npcCatalog.value.find(
    item => item.id === result.npcId
  )

  updateBot({
    npcResult: result,
    npcDepartment: persona?.title || ''
  })

  scrollToBottom()
},

    onToolCall: (event) => {
      if (!isCurrentChat()) return
      currentTool = event.tool || ''

      const labels = {
        kb_search: '正在检索知识库…',
        kb_get_document: '正在读取文档…',
        ticket_create: '正在创建工单…',
        ticket_query: '正在查询工单…'
      }

      updateBot(old => ({
        ...(
          enableNpc || enableSkill
            ? applyAgentEvent(old, event, false)
            : {}
        ),
        toolStatus:
          labels[currentTool] ||
          '正在调用工具…'
      }))
      scrollToBottom()
    },

    onToolResult: (event) => {
      if (!isCurrentChat()) return
      const names = {
        kb_search: '知识库检索',
        kb_get_document: '文档读取',
        ticket_create: '工单创建',
        ticket_query: '工单查询'
      }

      const tool = event.tool || currentTool
      const label = names[tool] || '工具调用'

      const suffix =
        typeof event.hit_count === 'number' &&
        Number.isFinite(event.hit_count) &&
        event.hit_count >= 0
          ? ` · 命中 ${event.hit_count} 个片段`
          : ''

      updateBot(old => ({
        ...(
          enableNpc || enableSkill
            ? applyAgentEvent(old, event, true)
            : {}
        ),

        toolStatus:
          event.ok === true
            ? `${label}成功${suffix}`
            : event.ok === false
              ? `${label}失败`
              : `${label}结果未确认`
      }))

      scrollToBottom()
    },

    onDone: (finishReason, event) => {
      if (!isCurrentChat()) return

      updateBot(old => ({
        ...finishAgentRecords(old),
agentSummary: {
  skillUsed: event?.skill_used ?? null,
  npcId: event?.npc_id ?? null,
  tokensSaved: event?.tokens_saved ?? null
},

        status:
          finishReason === 'error'
            ? 'error'
            : 'done',

        error:
          finishReason === 'error'
            ? 'Agent 执行异常结束'
            : '',

        toolStatus: ''
      }))

      isRequesting.value = false
      currentCancel = null
      scrollToBottom()
    },

    onError: (code, msg, fatal = true) => {
      if (!isCurrentChat()) return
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
      updateBot(old => ({
        ...finishAgentRecords(old),
        status: 'error',
        error: detail,
        toolStatus: ''
      }))

      isRequesting.value = false
      currentCancel = null
    }
  }, {
    sessionId,
    ...agentOptions
  })
  } catch (error) {
   if (!isCurrentChat()) return

    updateBot(old => ({
      ...finishAgentRecords(old),

      status: 'error',

      error: error instanceof Error
        ? error.message
        : '无法发起问答请求',

      toolStatus: ''
    }))

    isRequesting.value = false
    currentCancel = null
  }
}

/* ========== 发送提问 ========== */
const handleSend = async () => {
  if (
    !canAccessWorkspace.value ||
    !canUseChat.value
  ) return
  const question = inputText.value.trim()
  if (
    !question ||
    isRequesting.value ||
    sessionBusy.value
  ) return
  if (!activeSessionId.value) {
    const id = await createSession()
    if (!id || id !== activeSessionId.value) return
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
    toolStatus: '',
    agentTools: [],
    agentSkills: [],
    agentWritebacks: {}
  })
  inputText.value = ''
  scrollToBottom()
  runChat(question, botId)
}

/* ========== 失败重试 ========== */
const handleRetry = (botMsg) => {
  const idx = messages.value.findIndex(
    m => m.id === botMsg.id
  )
  if (idx === -1) return
  if (
  messages.value[idx].npcRequested ||
  messages.value[idx].npcResult
) {
  sessionError.value =
    '该轮涉及 NPC 回写，请确认处理结果后重新发起提问'
  return
}
  if (
    !canAccessWorkspace.value ||
    !canUseChat.value
  ) return
  if (
    isRequesting.value ||
    sessionBusy.value ||
    !activeSessionId.value
  ) return
  if (
   (messages.value[idx].agentTools || [])
      .some(item => item.tool === 'ticket_create')
  ) {
    sessionError.value =
      '本轮涉及工单创建，请先确认工单状态，避免重复提交'
   return
  }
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
    toolStatus: '',
    agentTools: [],
    agentSkills: [],
    agentWritebacks: {}
  }
  scrollToBottom()
runChat(
  question,
  botMsg.id,
  botMsg.agentOptions
)
}

onMounted(() => {
  if (
    canAccessWorkspace.value &&
    canUseChat.value
  ) {
    void loadSessions()
  }

  if (authRequired) {
    authCheckTimer = window.setInterval(
      checkAuthSession,
      1000
    )

    window.addEventListener(
      'focus',
      checkAuthSession
    )

    document.addEventListener(
      'visibilitychange',
      handleVisibilityChange
    )
  }
})

onUnmounted(() => {
  resetWorkspace()
  if (authCheckTimer !== null) {
    window.clearInterval(authCheckTimer)
  }

  window.removeEventListener(
    'focus',
    checkAuthSession
  )

  document.removeEventListener(
    'visibilitychange',
    handleVisibilityChange
  )
})

// 后续真实认证成功后，自动初始化业务工作台
watch(
  () =>
    canAccessWorkspace.value &&
    canUseChat.value,

  (allowed, previous) => {
    if (allowed && !previous) {
      void loadSessions()
    }
  }
)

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


function resetWorkspace() {
  // 1. 首先让所有旧请求失效
  workspaceScope.invalidate()
  chatRequestVersion++
  workspaceMountKey.value++

  // 2. 取消正在进行的 SSE 请求
  const cancel = currentCancel

  currentCancel = null

  if (cancel) {
    try {
      cancel()
    } catch (error) {
      console.warn('取消问答请求失败', error)
    }
  }

  // 3. 清理会话及聊天状态
  sessions.value = []
  activeSessionId.value = ''

  sessionBusy.value = false
  sessionError.value = ''

  inputText.value = ''
  isRequesting.value = false
  selectedNpcId.value = ''
  npcCatalog.value = []
  npcRequestVersion++
  npcLoading.value = false
  npcError.value = ''
  skillAuto.value = true

  // 4. 清理引用抽屉
  citationVisible.value = false

  currentCitation.value = {
    doc_id: '',
    doc_name: '',
    page_no: 0,
    start_line: 0,
    end_line: 0,
    snippet: ''
  }

  // 5. 重置消息编号及页面状态
  msgSeq = 0
  activeView.value = 'chat'
}

async function loadNpcCatalog() {
  if (
    !enableNpc ||
    !canAccessWorkspace.value ||
    !canUseChat.value
  ) return

  const version = ++npcRequestVersion
  const workspaceVersion = workspaceScope.capture()

  function isCurrent() {
    return (
      version === npcRequestVersion &&
      isWorkspaceRequestCurrent(workspaceVersion) &&
      canUseChat.value
    )
  }

  npcLoading.value = true
  npcError.value = ''

  try {
    const catalog = await npcApi.listPersonas()

    if (!isCurrent()) return

    npcCatalog.value = catalog

    if (!catalog.some(
      item =>
        item.id === selectedNpcId.value &&
        item.enabled
    )) {
      selectedNpcId.value = ''
    }
  } catch {
    if (!isCurrent()) return

    npcCatalog.value = []
    selectedNpcId.value = ''

    npcError.value =
      'NPC 角色服务暂不可用，当前使用普通知识库问答。'
  } finally {
    if (isCurrent()) {
      npcLoading.value = false
    }
  }
}

watch(
  () =>
    enableNpc &&
    canAccessWorkspace.value &&
    canUseChat.value,

  (allowed) => {
    if (allowed) {
      void loadNpcCatalog()
    } else {
      npcRequestVersion++
      npcCatalog.value = []
      selectedNpcId.value = ''
      npcLoading.value = false
      npcError.value = ''
    }
  },

  { immediate: true }
)

function handleLogout() {
  if (!authRequired) return

  const token =
    authSessionStore.getAccessToken()

  authGuard.clearFailure()

  // 立即清理本地身份及业务数据
  authLogout()
  clearStoredSession()

  // 通知服务端撤销旧令牌
  if (token) {
    void authEndpoints.logout(token).catch(() => {
      console.warn('服务端退出登录请求未成功')
    })
  }
}

watch(
  authSessionStore.session,

  (current, previous) => {
    if (!authRequired) return

    if (previous && !current) {
      resetWorkspace()
    }
  },

  { flush: 'sync' }
)

</script>

<template>
  <!-- 尚未通过认证时显示登录页面 -->
<TotpEnrollView
  v-if="!canAccessWorkspace && requiresEnrollment"
  :username="authUsername"
  :otpauth-url="enrollment?.otpauthUrl || ''"
  :loading="enrollmentLoading"
  :error="authError"
  :can-activate="!!enrollment?.challengeId"
  :recovery-codes="recoveryCodes"
  @submit="activateEnrollment"
  @complete="completeEnrollment"
  @back="handleBackToLogin"
/>
  <!-- 第一阶段：LDAP 登录 -->
  <LoginView
    v-else-if="!canAccessWorkspace && !requiresTotp"
    :loading="authLoading"
    :error="authError || authFailureMessage"
    :lock-seconds="lockSeconds"
    @submit="submitLogin"
  />
  <!-- 第二阶段：TOTP 二次认证 -->
  <TotpVerify
    v-else-if="!canAccessWorkspace && requiresTotp"
    :username="authUsername"
    :loading="authLoading"
    :error="authError"
    @submit="handleTotpVerify"
    @back="handleBackToLogin"
    @clear-error="clearAuthError"
  />
  <!-- 允许访问时显示原有业务工作台 -->
  <div
    v-else
    :key="workspaceMountKey"
    class="app-shell"
  >
  <!-- 顶部导航栏：切换按钮 -->
  <header class="app-header">
    <div class="header-inner">
      <div class="header-title">
        <Layers :size="22" color="#2563eb"/><h1>{{ runtimeConfig.APP_NAME }}</h1>
      </div>
      <nav class="nav-tabs">
        <button
          v-if="canUseChat"
          class="nav-btn"
          :class="{ active: activeView === 'chat' }"
          @click="switchView('chat')"
        >
          知识问答
        </button>
        <button
          v-if="canUseKnowledge"
          class="nav-btn"
          :class="{ active: activeView === 'knowledge' }"
          @click="switchView('knowledge')"
        >
          知识库管理
        </button>
        <button
          v-if="canUseMemory"
          class="nav-btn"
          :class="{ active: activeView === 'memory' }"
          @click="switchView('memory')"
        >
          记忆与偏好
        </button>
      </nav>
      <div class="header-user-actions">
        <button class="quiet" aria-label="部署状态" title="部署状态" @click="statusPanel.showModal()"><Server :size="17"/></button>
        <UserIdentity
          :user="authUser"
          :demo-mode="!authRequired"
          :demo-user-id="DEMO_USER_ID"
        />
        <LogoutButton
          v-if="authRequired && isAuthenticated"
          @logout="handleLogout"
        />
      </div>
    </div>
  </header>
  <!-- 运行时部署状态 -->
  <dialog ref="statusPanel" class="drawer" aria-label="部署状态" @click.self="statusPanel.close()">
    <div class="sheet"><div class="row"><strong>部署状态</strong><button class="quiet" aria-label="关闭" @click="statusPanel.close()"><X :size="18"/></button></div>
    <DeploymentStatus /></div>
  </dialog>
  <main class="app-main">
    <!-- Chat session sidebar + message pane -->
    <div v-if="activeView === 'chat' && canUseChat" class="chat-layout">
      <SessionSidebar v-show="sessionsOpen"
        :sessions="sessions"
        :current-id="activeSessionId"
        :busy="isRequesting || sessionBusy"
        @create-session="createSession(); closeMobileSessions()"
        @switch-session="switchSession($event); closeMobileSessions()"
        @rename-session="renameSession"
        @delete-session="deleteSession"
      />
      <div class="chat-wrapper">
        <p v-if="sessionError" class="session-error" role="alert">{{ sessionError }}</p>

        <div class="chat-tools">
          <button class="quiet" title="会话列表" aria-label="会话列表" :aria-expanded="sessionsOpen" @click="sessionsOpen = !sessionsOpen"><PanelLeft :size="18"/></button>
          <button v-if="enableNpc" class="quiet picker" @click="assistantPanel.showModal()">
            <Bot :size="18"/>{{ npcCatalog.find(n => n.id === selectedNpcId)?.name || '通用助手' }}<ChevronDown :size="15"/>
          </button>
          <label v-if="enableSkill" class="auto"><input v-model="skillAuto" type="checkbox" :disabled="isRequesting || sessionBusy"/>自动匹配技能</label>
        </div>
        <dialog ref="assistantPanel" class="drawer" aria-label="NPC 智能助手" @click.self="assistantPanel.close()">
          <div class="sheet">
            <div class="row"><strong>选择助手</strong><button class="quiet" aria-label="关闭" @click="assistantPanel.close()"><X :size="18"/></button></div>
  <p
    v-if="npcLoading"
    class="agent-integration-notice"
  >
    正在加载 NPC 角色目录……
  </p>

  <NpcSelector
    v-if="npcCatalog.length"
    v-model="selectedNpcId"
    :npcs="npcCatalog"
    :disabled="isRequesting || sessionBusy"
    :show-skills="enableSkill"
  />

  <button
    v-if="selectedNpcId"
    type="button"
    :disabled="isRequesting || sessionBusy"
    @click="selectedNpcId = ''"
  >
    切换为通用助手
  </button>

  <p
    v-if="npcError"
    class="agent-integration-notice"
  >
    {{ npcError }}

    <button
      type="button"
      :disabled="npcLoading || isRequesting"
      @click="loadNpcCatalog"
    >
      重新加载
    </button>
  </p>

  <p
    v-else-if="!npcLoading && !npcCatalog.length"
    class="agent-integration-notice"
  >
    暂无可用 NPC，当前使用通用助手。
  </p>
            <button class="apply" @click="assistantPanel.close()">完成</button>
          </div>
        </dialog>
        <div class="chat-list" ref="scrollRef">
          <MessageList @suggest="inputText = $event"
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
    <KnowledgeBaseView v-if="activeView === 'knowledge' && canUseKnowledge" />
    <!-- 记忆与偏好管理页面 -->
    <div
      v-if="activeView === 'memory' && canUseMemory"
      class="memory-view"
    >
      <MemoryPanel />
    </div>
    <div
      v-if="!hasWorkspacePermission"
      class="workspace-denied"
    >
      <div class="workspace-denied-card">
        <h2>暂无工作台访问权限</h2>

        <p>
          当前账号尚未分配可用的业务权限，
          请联系系统管理员。
        </p>
      </div>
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
  <div v-if="authGuard.forbiddenMessage.value" role="alert" class="global-forbidden">
    {{ authGuard.forbiddenMessage.value }}
  </div>
</template>


<style scoped>
.global-forbidden {
  position: fixed; top: 20px; right: 20px; z-index: 9999;
  background: #fff; color: #991b1b; border: 1px solid #fecaca;
  padding: 14px 20px; border-radius: 8px; box-shadow: 0 4px 18px #0002;
}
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
  max-width: none;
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

.workspace-denied {
  width: 100%;
  min-height: 300px;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
}

.workspace-denied-card {
  padding: 36px;
  text-align: center;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 16px;
}

.workspace-denied-card h2 {
  margin: 0 0 12px;
  font-size: 20px;
  color: #1e293b;
}

.workspace-denied-card p {
  margin: 0;
  font-size: 14px;
  color: #64748b;
}

.header-user-actions {
  display: flex;
  align-items: center;
  gap: 12px;
}


.header-title,.quiet,.chat-tools,.auto,.row {display:flex;align-items:center;gap:8px}
.header-inner {max-width:none;gap:12px;padding:0 18px}
.header-title h1 {font-size:16px}
.nav-btn {padding:8px 14px;border-radius:9px}
.nav-btn.active {background:#edf3ff;color:#245dd6;border-color:transparent}
.chat-layout {position:relative}
.chat-wrapper {border:0}
.chat-tools {padding:9px 20px;flex:none}
.quiet {background:none;border:0;color:#51627b;padding:8px;cursor:pointer;border-radius:9px;font:inherit;font-size:14px}
.quiet:hover {background:#eff4fc}
.picker {font-weight:600;color:#24364e}
.auto {margin-left:auto;font-size:13px;color:#53647d;cursor:pointer}
.auto input {accent-color:#2563eb}
.chat-list {padding:12px max(20px, (100% - 920px)/2)}
.drawer {margin:0 0 0 auto;padding:0;border:none;height:100dvh;max-height:none;width:min(420px,100vw);max-width:none;color:#162740;box-shadow:-8px 0 40px #14254b12}
.drawer::backdrop {background:#14244040}
.sheet {min-height:100%;padding:18px;background:#f7f9fc}
.row {justify-content:space-between;margin-bottom:16px}
.sheet :deep(.npc-grid) {grid-template-columns:1fr;gap:8px}
.sheet :deep(.npc-card) {display:grid;grid-template-columns:52px 1fr;gap:3px;padding:12px;min-height:0;text-align:left}
.sheet :deep(.card-top) {grid-row:span 2;position:static}
.sheet :deep(.unselected-icon),.sheet :deep(.selected-icon) {display:none}
.sheet :deep(.npc-card.selected) {background:#eaf2ff;border-color:#3976f0}
.sheet :deep(.panel-header) {display:none}
.sheet button:not(.quiet):not(.npc-card) {cursor:pointer}
.sheet > button {margin-top:14px;border:0;color:#245dd6;background:#eaf1ff;border-radius:10px;padding:11px;width:100%}
.sheet > button.apply {background:#2563eb;color:white}
@media(max-width:760px){
 .header-inner {flex-wrap:wrap;height:auto;padding:6px 10px;gap:4px}
 .header-title h1 {font-size:0}
 .header-title h1:after {content:'企业知识库';font-size:15px}
 .nav-tabs {order:3;width:100%;justify-content:center}
 .nav-btn {font-size:13px;padding:6px 9px}
 .chat-tools {padding:6px 10px;gap:2px}
 .chat-layout > :first-child {position:absolute;z-index:5;width:min(78vw,280px);box-shadow:0 0 0 100vmax #14244025}
 .chat-layout > :first-child + .chat-wrapper .chat-tools {justify-content:flex-end}
 .chat-layout:has(.session-sidebar:not([style*="display: none"])) .chat-tools > :first-child {position:absolute;right:8px;top:8px;z-index:6;background:white}
 .auto {font-size:12px}
}
</style>
