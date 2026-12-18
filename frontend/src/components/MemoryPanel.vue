<template>
  <section class="memory-panel">
    <!-- Header -->
    <header class="panel-header">
      <div class="header-title">
        <Sparkles class="title-icon" :size="18" />
        <span class="title-text">记忆与偏好</span>
      </div>
      <p class="header-sub">管理回答偏好；自动推断与长期记忆压缩已接入后端</p>
    </header>
    <!-- Auto-infer toggle -->
    <div class="infer-bar">
      <div class="infer-info">
        <Wand2 class="infer-icon" :size="16" />
        <div class="infer-text">
          <span class="infer-label">AI 自动推断偏好</span>
          <span class="infer-desc">根据对话自动识别稳定偏好，可随时关闭</span>
        </div>
      </div>
      <button
        class="toggle-switch"
        :class="{ on: autoInfer }"
        role="switch"
        :aria-checked="autoInfer"
        @click="toggleInfer"
      >
        <span class="toggle-knob" />
      </button>
    </div>
    <!-- Add preference -->
    <div class="add-section">
      <div class="add-row">
        <input
          v-model="newKey"
          class="add-input key-input"
          placeholder="偏好名称，如 answer_style"
          @keyup.enter="focusValue"
        />
        <input
          ref="valueInputRef"
          v-model="newValue"
          class="add-input val-input"
          placeholder="偏好值，如 简洁要点"
          @keyup.enter="addPreference"
        />
        <button class="add-btn" :disabled="!canAdd" @click="addPreference">
          <Plus :size="16" />
          <span>添加</span>
        </button>
      </div>
      <p v-if="duplicateKey" class="hint-error">该偏好已存在，请更换名称</p>
      <p v-if="newKey.trim() && !validKey" class="hint-error">
        仅支持 answer_style、format、language、
        detail_level、department
      </p>
      <p v-if="newValue.trim().length > 200" class="hint-error">
        偏好值最多 200 个字符
      </p>
      <p v-if="errorMsg" class="hint-error">
        {{ errorMsg }}
      </p>
      <p v-if="loading" class="hint-loading">
        正在读取后端偏好...
      </p>
    </div>
    <!-- Preference list -->
    <div class="pref-list">
      <div class="list-header">
        <span class="list-title">已保存偏好 ({{ preferences.length }})</span>
      </div>
      <TransitionGroup name="pref-list" tag="div" class="list-body">
        <div
          v-for="p in preferences"
          :key="p.key"
          class="pref-item"
          :class="{ editing: editingKey === p.key }"
        >
          <!-- 正常显示模式 -->
          <template v-if="editingKey !== p.key">
            <div class="pref-key">
              <Tag class="key-icon" :size="13" />
              <span class="key-text">{{ p.key }}</span>
            </div>
            <span
              class="source-badge"
              :class="p.source === 'inferred' ? 'source-ai' : 'source-user'"
            >
              {{ p.source === 'inferred' ? 'AI 推断' : '用户设置' }}
            </span>
            <div class="pref-value">
              <span class="value-text">{{ p.value }}</span>
            </div>
            <!-- 编辑按钮 -->
            <button
              class="edit-btn"
              type="button"
              :aria-label="`编辑 ${p.key}`"
              @click="startEdit(p)"
            >
              <Pencil :size="14" />
            </button>
            <!-- 删除按钮 -->
            <button
              class="remove-btn"
              type="button"
              :aria-label="`删除 ${p.key}`"
              @click="removePreference(p.key)"
            >
              <X :size="14" />
            </button>
          </template>
          <!-- 编辑模式 -->
          <template v-else>
            <div class="edit-form">
              <div class="edit-label">
                <Tag :size="13" />
                <span>{{ p.key }}</span>
              </div>

              <input
                v-model="editingValue"
                class="edit-input"
                placeholder="请输入新的偏好值"
                @keyup.enter="saveEdit(p.key)"
                @keyup.esc="cancelEdit"
              />
              <div class="edit-actions">
                <button
                  class="cancel-btn"
                  type="button"
                  @click="cancelEdit"
                >
                  取消
                </button>

                <button
                  class="save-btn"
                  type="button"
                  :disabled="!editingValue.trim()"
                  @click="saveEdit(p.key)"
                >
                  保存
                </button>
              </div>
            </div>
          </template>
        </div>
      </TransitionGroup>

      <!-- Empty -->
      <div v-if="preferences.length === 0" class="empty-block">
        <BookOpen :size="26" />
        <p>暂无偏好，在上方添加你的第一条偏好</p>
      </div>
    </div>
    <!-- Memory service status -->
    <div class="memory-info-section">
      <div class="memory-info-heading">
        <span>记忆服务状态</span>
        <span class="memory-status">已接入</span>
      </div>

      <p class="memory-info-text">
        偏好通过后端接口保存和管理。
        AI 自动推断和长期记忆压缩已接入问答链路。
      </p>

      <div class="memory-status-row">
       <span>手动偏好管理</span>
       <span class="status-ready">后端已接入</span>
      </div>

      <div class="memory-status-row">
        <span>AI 自动推断</span>
        <span class="status-ready">已接入</span>
      </div>

      <div class="memory-status-row">
        <span>长期记忆压缩</span>
        <span class="status-ready">已接入</span>
      </div>
    </div>

    <!-- Privacy notice -->
    <div class="privacy-section">
      <div class="privacy-heading">
        隐私与数据说明
      </div>

      <p>
        当前手动设置的偏好将通过后端接口保存。
      </p>

      <p>
        删除偏好会请求后端删除对应记录，但不会删除聊天历史。
        自动推断只会保存白名单内的稳定偏好；长期记忆摘要按会话保存。
      </p>

      <p>
        可在上方关闭 AI 自动推断；关闭后只保留手动设置的偏好。
      </p>
    </div>
  </section>
</template>


<script setup lang="ts">
import {
  ref,
  computed,
  nextTick,
  onMounted,
  onBeforeUnmount
} from 'vue'
import { authSessionStore } from '../auth/session'
import {
  Sparkles, Wand2, Plus, X, Tag,
  BookOpen, Pencil
} from 'lucide-vue-next'
import { preferenceApi } from '../api/services'
import { getCurrentUserId } from '../auth/requestAuth'

const ownerUserId = getCurrentUserId()

const ownerSession = authSessionStore.session.value

let componentAlive = true

function isComponentCurrent(): boolean {
  if (!componentAlive) return false

  if (
    authSessionStore.session.value !== ownerSession
  ) {
    return false
  }

  try {
    return getCurrentUserId() === ownerUserId
  } catch {
    return false
  }
}

onBeforeUnmount(() => {
  componentAlive = false
})

type PreferenceSource = 'user' | 'inferred'

interface Preference {
  key: string
  value: string
  source?: PreferenceSource
}

interface PreferenceListResponse {
  items: Preference[]
  total: number
}

const emit = defineEmits<{
  (e: 'add-preference', key: string, val: string): void
  (e: 'remove-preference', key: string): void
  (e: 'toggle-infer', enable: boolean): void
}>()

// 当前后端支持的五种偏好
const ALLOWED_KEYS = [
  'answer_style',
  'format',
  'language',
  'detail_level',
  'department'
]

const preferences = ref<Preference[]>([])
const loading = ref(false)
const saving = ref(false)
const errorMsg = ref('')

// 后端记忆开关；加载前默认开启，避免误显示为关闭。
const autoInfer = ref(true)

async function toggleInfer() {
  if (saving.value) return
  const next = !autoInfer.value
  saving.value = true
  errorMsg.value = ''
  try {
    if (!isComponentCurrent()) return
    const result = await preferenceApi.updateMemorySettings(
      ownerUserId,
      next
    )
    if (!isComponentCurrent()) return
    autoInfer.value = Boolean(result.inference_enabled)
    emit('toggle-infer', autoInfer.value)
  } catch (error) {
    errorMsg.value = error instanceof Error
      ? error.message
      : '更新记忆设置失败'
  } finally {
    saving.value = false
  }
}

// 读取真实后端偏好
async function loadPreferences() {
  loading.value = true
  errorMsg.value = ''

  try {
    if (!isComponentCurrent()) return
    const result = await preferenceApi.list(
      ownerUserId
    ) as PreferenceListResponse
    if (!isComponentCurrent()) return

    preferences.value = (result.items || []).map(p => ({
      key: p.key,
      value: p.value,
      source: p.source === 'inferred' ? 'inferred' : 'user'
    }))
  } catch (error) {
    errorMsg.value = error instanceof Error
      ? error.message
      : '读取偏好失败'
  } finally {
    loading.value = false
  }
}
const newKey = ref('')
const newValue = ref('')
const valueInputRef = ref<HTMLInputElement | null>(null)

const duplicateKey = computed(() =>
  preferences.value.some(
    p => p.key.toLowerCase() ===
      newKey.value.trim().toLowerCase()
  )
)
const validKey = computed(() =>
  ALLOWED_KEYS.includes(newKey.value.trim())
)
const canAdd = computed(() =>
  !saving.value &&
  validKey.value &&
  newValue.value.trim().length > 0 &&
  newValue.value.trim().length <= 200 &&
  !duplicateKey.value
)
function focusValue() {
  if (newKey.value.trim()) {
    valueInputRef.value?.focus()
  }
}
// 添加真实偏好
async function addPreference() {
  if (!canAdd.value) return

  const key = newKey.value.trim()
  const val = newValue.value.trim()

  saving.value = true
  errorMsg.value = ''

  try {
    if (!isComponentCurrent()) return
    await preferenceApi.put(ownerUserId, key, val)
    if (!isComponentCurrent()) return
    await loadPreferences()
    if (!isComponentCurrent()) return

    emit('add-preference', key, val)

    newKey.value = ''
    newValue.value = ''

    await nextTick()
    if (!isComponentCurrent()) return
    valueInputRef.value?.focus()
  } catch (error) {
    errorMsg.value = error instanceof Error
      ? error.message
      : '保存偏好失败'
  } finally {
    saving.value = false
  }
}

// 删除真实偏好
async function removePreference(key: string) {
  if (saving.value) return

  saving.value = true
  errorMsg.value = ''

  try {
    if (!isComponentCurrent()) return
    await preferenceApi.remove(ownerUserId, key)
    if (!isComponentCurrent()) return
    await loadPreferences()
    if (!isComponentCurrent()) return
    emit('remove-preference', key)
  } catch (error) {
    errorMsg.value = error instanceof Error
      ? error.message
      : '删除偏好失败'
  } finally {
    saving.value = false
  }
}
// 编辑偏好
const editingKey = ref<string | null>(null)
const editingValue = ref('')
function startEdit(p: Preference) {
  if (saving.value) return
  editingKey.value = p.key
  editingValue.value = p.value
}
function cancelEdit() {
  editingKey.value = null
  editingValue.value = ''
}
// 保存修改到真实后端
async function saveEdit(key: string) {
  const val = editingValue.value.trim()
  if (
    !val ||
    val.length > 200 ||
    saving.value
  ) return
  saving.value = true
  errorMsg.value = ''
  try {
    if (!isComponentCurrent()) return
    await preferenceApi.put(ownerUserId, key, val)
    if (!isComponentCurrent()) return
    await loadPreferences()
    if (!isComponentCurrent()) return
    cancelEdit()
    emit('add-preference', key, val)
  } catch (error) {
    errorMsg.value = error instanceof Error
      ? error.message
      : '修改偏好失败'
  } finally {
    saving.value = false
  }
}
async function loadMemorySettings() {
  try {
    if (!isComponentCurrent()) return
    const result = await preferenceApi.memorySettings(
      ownerUserId
    )
    if (!isComponentCurrent()) return
    autoInfer.value = Boolean(result.inference_enabled)
  } catch (error) {
    // 旧后端可能没有这个接口；不阻断偏好列表。
    errorMsg.value = error instanceof Error
      ? error.message
      : '读取记忆设置失败'
  }
}

onMounted(() => {
  void loadPreferences()
  void loadMemorySettings()
})
</script>

<style scoped>
.memory-panel {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding: 22px;
  background: #ffffff;
  border-radius: 12px;
  border: 1px solid #e5e7eb;
  width: 100%;
  max-width: 560px;
}

.panel-header {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.header-title {
  display: flex;
  align-items: center;
  gap: 8px;
}

.title-icon {
  color: #2563eb;
}

.title-text {
  font-size: 16px;
  font-weight: 600;
  color: #111827;
}

.header-sub {
  font-size: 12px;
  color: #6b7280;
  margin: 0;
}

/* ---- infer toggle ---- */
.infer-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 14px;
  background: #f9fafb;
  border: 1px solid #e5e7eb;
  border-radius: 10px;
}

.infer-info {
  display: flex;
  align-items: center;
  gap: 10px;
}

.infer-icon {
  color: #2563eb;
  flex-shrink: 0;
}

.infer-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.infer-label {
  font-size: 13px;
  font-weight: 600;
  color: #111827;
}

.infer-desc {
  font-size: 11px;
  color: #6b7280;
}

.toggle-switch {
  width: 42px;
  height: 24px;
  border-radius: 999px;
  border: none;
  background: #d1d5db;
  cursor: pointer;
  position: relative;
  transition: background 0.25s;
  flex-shrink: 0;
  padding: 0;
}
.toggle-switch.on {
  background: #2563eb;
}

.toggle-knob {
  position: absolute;
  top: 3px;
  left: 3px;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: #fff;
  transition: transform 0.25s cubic-bezier(0.22, 1, 0.36, 1);
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.2);
}
.toggle-switch.on .toggle-knob {
  transform: translateX(18px);
}

/* ---- add section ---- */
.add-section {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.add-row {
  display: flex;
  gap: 8px;
}

.add-input {
  font-size: 13px;
  padding: 8px 12px;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  outline: none;
  color: #111827;
  background: #fff;
  transition: border-color 0.2s;
  flex: 1;
  min-width: 0;
}
.add-input:focus {
  border-color: #2563eb;
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.1);
}

.key-input {
  flex: 0 0 38%;
}

.add-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 13px;
  font-weight: 500;
  color: #fff;
  background: #2563eb;
  border: none;
  border-radius: 8px;
  padding: 0 16px;
  cursor: pointer;
  transition: background 0.2s;
  white-space: nowrap;
  flex-shrink: 0;
}
.add-btn:hover:not(:disabled) {
  background: #1d4ed8;
}
.add-btn:disabled {
  background: #bfdbfe;
  cursor: not-allowed;
}

.hint-error {
  font-size: 11px;
  color: #dc2626;
  margin: 0;
  padding-left: 4px;
}

/* ---- preference list ---- */
.pref-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.list-header {
  display: flex;
  align-items: center;
}

.list-title {
  font-size: 12px;
  font-weight: 600;
  color: #6b7280;
  text-transform: uppercase;
  letter-spacing: 0.04em;
}

.list-body {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.pref-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 12px;
  background: #f9fafb;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  transition: border-color 0.15s, background 0.15s;
}
.pref-item:hover {
  border-color: #dbeafe;
  background: #eff6ff;
}

.pref-key {
  display: flex;
  align-items: center;
  gap: 5px;
  flex: 0 0 30%;
  min-width: 0;
}

.key-icon {
  color: #2563eb;
  flex-shrink: 0;
}

.key-text {
  font-size: 13px;
  font-weight: 600;
  color: #1f2937;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  font-family: 'SFMono-Regular', Menlo, Consolas, monospace;
}

.pref-value {
  flex: 1;
  min-width: 0;
}

.value-text {
  font-size: 13px;
  color: #4b5563;
  display: block;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.remove-btn {
  border: none;
  background: transparent;
  cursor: pointer;
  padding: 5px;
  border-radius: 5px;
  color: #9ca3af;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  transition: background 0.15s, color 0.15s;
}
.remove-btn:hover {
  background: #fee2e2;
  color: #dc2626;
}

.empty-block {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 32px 20px;
  color: #9ca3af;
  font-size: 13px;
  text-align: center;
}

/* ---- transitions ---- */
.pref-list-enter-active,
.pref-list-leave-active {
  transition: all 0.25s ease;
}
.pref-list-enter-from {
  opacity: 0;
  transform: translateX(-12px);
}
.pref-list-leave-to {
  opacity: 0;
  transform: translateX(12px);
}
.pref-list-move {
  transition: transform 0.25s ease;
}

/* ---- edit preference ---- */

.edit-btn {
  border: none;
  background: transparent;
  color: #6b7280;
  cursor: pointer;
  padding: 5px;
  border-radius: 5px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.edit-btn:hover {
  background: #dbeafe;
  color: #2563eb;
}

.edit-btn:focus-visible {
  outline: 2px solid #2563eb;
  outline-offset: 2px;
}

.pref-item.editing {
  align-items: stretch;
  background: #eff6ff;
  border-color: #bfdbfe;
}

.edit-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
  width: 100%;
}

.edit-label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
  color: #1f2937;
}

.edit-input {
  width: 100%;
  box-sizing: border-box;
  padding: 9px 12px;
  font-size: 13px;
  color: #111827;
  background: #ffffff;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  outline: none;
}

.edit-input:focus {
  border-color: #2563eb;
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.1);
}

.edit-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.cancel-btn,
.save-btn {
  padding: 7px 14px;
  border-radius: 7px;
  font-size: 12px;
  cursor: pointer;
}

.cancel-btn {
  background: #ffffff;
  border: 1px solid #d1d5db;
  color: #374151;
}

.save-btn {
  background: #2563eb;
  border: 1px solid #2563eb;
  color: white;
}

.save-btn:disabled {
  background: #bfdbfe;
  border-color: #bfdbfe;
  cursor: not-allowed;
}

.save-btn:not(:disabled):hover {
  background: #1d4ed8;
}

/* ---- preference source ---- */
.source-badge {
  flex-shrink: 0;
  padding: 3px 6px;
  border-radius: 5px;
  font-size: 10px;
  font-weight: 500;
  white-space: nowrap;
}

.source-user {
  background: #e0f2fe;
  color: #0369a1;
}

.source-ai {
  background: #f3e8ff;
  color: #7e22ce;
}

/* ---- memory status ---- */
.memory-info-section,
.privacy-section {
  padding: 14px;
  border: 1px solid #e5e7eb;
  border-radius: 10px;
  background: #f9fafb;
}

.memory-info-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.memory-info-heading,
.privacy-heading {
  font-size: 13px;
  font-weight: 600;
  color: #1f2937;
}

.memory-info-heading {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.memory-status {
  font-size: 11px;
  padding: 3px 8px;
  border-radius: 999px;
  color: #92400e;
  background: #fef3c7;
}

.memory-info-text,
.privacy-section p {
  margin: 0;
  font-size: 12px;
  line-height: 1.7;
  color: #6b7280;
}

.memory-status-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-size: 12px;
  color: #4b5563;
}

.status-ready {
  color: #047857;
}

.status-pending {
  color: #92400e;
}

.privacy-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
</style>
