<template>
  <aside class="session-sidebar">
    <!-- Header -->
    <header class="sidebar-header">
      <div class="header-brand">
        <MessageSquare class="brand-icon" :size="18" />
        <span class="brand-text">会话列表</span>
      </div>
      <button class="new-btn" :disabled="busy" @click="emit('create-session')">
        <Plus :size="16" />
        <span>新建</span>
      </button>
    </header>

    <!-- Session list -->
    <div class="session-list">
      <div
        v-for="s in sessions"
        :key="s.id"
        class="session-item"
        :class="{ active: s.id === currentId }"
        @click="!busy && editingId !== s.id && emit('switch-session', s.id)"
      >
        <!-- Normal display -->
        <template v-if="editingId !== s.id">
          <MessageSquare class="item-icon" :size="15" />
          <span class="item-name" :title="s.name">{{ s.name }}</span>
          <div class="item-actions" @click.stop>
            <button class="icon-btn" aria-label="重命名" :disabled="busy" @click="startRename(s)">
              <Pencil :size="14" />
            </button>
            <button class="icon-btn danger" aria-label="删除" :disabled="busy" @click="askDelete(s)">
              <Trash2 :size="14" />
            </button>
          </div>
        </template>

        <!-- Inline rename -->
        <template v-else>
          <input
            ref="renameInputRef"
            v-model="renameValue"
            class="rename-input"
            @click.stop
            @keyup.enter="commitRename(s.id)"
            @keyup.esc="cancelRename"
            @blur="commitRename(s.id)"
          />
        </template>
      </div>

      <!-- Empty -->
      <div v-if="sessions.length === 0" class="empty-block">
        <Inbox :size="28" />
        <p>暂无会话，点击右上角新建</p>
      </div>
    </div>

    <!-- Delete confirm modal -->
    <Teleport to="body">
      <Transition name="modal-fade">
        <div v-if="confirmVisible" class="modal-overlay" @click.self="cancelDelete">
          <Transition name="modal-pop" appear>
            <div v-if="confirmVisible" class="modal-card">
              <div class="modal-icon-wrap">
                <AlertTriangle class="modal-icon" :size="22" />
              </div>
              <h3 class="modal-title">确认删除会话？</h3>
              <p class="modal-desc">
                将删除会话「<strong>{{ pendingDelete?.name }}</strong>」，此操作不可撤销。
              </p>
              <div class="modal-actions">
                <button class="btn ghost" @click="cancelDelete">取消</button>
                <button class="btn danger" @click="confirmDelete">删除</button>
              </div>
            </div>
          </Transition>
        </div>
      </Transition>
    </Teleport>
  </aside>
</template>

<script setup>
import { ref, nextTick } from 'vue'
import {
  MessageSquare,
  Plus,
  Pencil,
  Trash2,
  Inbox,
  AlertTriangle,
} from 'lucide-vue-next'

const props = defineProps({
  sessions: { type: Array, required: true },
  currentId: { type: String, default: '' },
  busy: { type: Boolean, default: false },
})

const emit = defineEmits([
  'switch-session', 'create-session', 'rename-session', 'delete-session'
])

// ---- rename ----
const editingId = ref(null)
const renameValue = ref('')
const renameInputRef = ref(null)

function startRename(s) {
  editingId.value = s.id
  renameValue.value = s.name
  nextTick(() => {
  const input = Array.isArray(renameInputRef.value)
    ? renameInputRef.value[0]
    : renameInputRef.value
  if (input instanceof HTMLInputElement) {
    input.focus()
    input.select()
  }
  })
}

function commitRename(id) {
  if (editingId.value !== id) return
  const name = renameValue.value.trim()
  const target = props.sessions.find((x) => x.id === id)
  editingId.value = null
  if (name && target && target.name !== name) {
    emit('rename-session', id, name)
  }
}

function cancelRename() {
  editingId.value = null
}

// ---- delete confirm ----
const confirmVisible = ref(false)
const pendingDelete = ref(null)

function askDelete(s) {
  pendingDelete.value = s
  confirmVisible.value = true
}

function cancelDelete() {
  confirmVisible.value = false
  pendingDelete.value = null
}

function confirmDelete() {
  if (!pendingDelete.value) return
  const id = pendingDelete.value.id
  emit('delete-session', id)
  confirmVisible.value = false
  pendingDelete.value = null
}
</script>

<style scoped>
.session-sidebar {
  width: 260px;
  height: 100%;
  background: #f9fafb;
  border-right: 1px solid #e5e7eb;
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
}

.sidebar-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px;
  border-bottom: 1px solid #e5e7eb;
  flex-shrink: 0;
}

.header-brand {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 14px;
  font-weight: 600;
  color: #111827;
}

.brand-icon {
  color: #2563eb;
}

.new-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  font-weight: 500;
  color: #2563eb;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  border-radius: 6px;
  padding: 5px 10px;
  cursor: pointer;
  transition: background 0.2s, border-color 0.2s;
}
.new-btn:hover {
  background: #dbeafe;
  border-color: #93c5fd;
}

.session-list {
  flex: 1;
  overflow-y: auto;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.session-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 10px;
  border-radius: 8px;
  cursor: pointer;
  transition: background 0.15s;
  position: relative;
}
.session-item:hover {
  background: #f3f4f6;
}
.session-item.active {
  background: #eff6ff;
}
.session-item.active .item-icon {
  color: #2563eb;
}
.session-item.active .item-name {
  color: #1d4ed8;
  font-weight: 600;
}

.item-icon {
  color: #9ca3af;
  flex-shrink: 0;
}

.item-name {
  flex: 1;
  font-size: 13px;
  color: #374151;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.item-actions {
  display: flex;
  gap: 2px;
  opacity: 0;
  transition: opacity 0.15s;
  flex-shrink: 0;
}
.session-item:hover .item-actions {
  opacity: 1;
}

.icon-btn {
  border: none;
  background: transparent;
  cursor: pointer;
  padding: 4px;
  border-radius: 5px;
  color: #9ca3af;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: background 0.15s, color 0.15s;
}
.icon-btn:hover {
  background: #e5e7eb;
  color: #374151;
}
.icon-btn.danger:hover {
  background: #fee2e2;
  color: #dc2626;
}

.rename-input {
  flex: 1;
  font-size: 13px;
  padding: 5px 8px;
  border: 1px solid #2563eb;
  border-radius: 5px;
  outline: none;
  background: #fff;
  color: #111827;
}

.empty-block {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 50px 20px;
  color: #9ca3af;
  font-size: 13px;
  text-align: center;
}

/* ---- modal ---- */
.modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.4);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 9999;
}

.modal-card {
  width: 360px;
  max-width: 90vw;
  background: #fff;
  border-radius: 12px;
  padding: 24px;
  text-align: center;
  box-shadow: 0 12px 40px rgba(0, 0, 0, 0.2);
}

.modal-icon-wrap {
  width: 44px;
  height: 44px;
  margin: 0 auto 14px;
  border-radius: 50%;
  background: #fef3c7;
  display: flex;
  align-items: center;
  justify-content: center;
}
.modal-icon {
  color: #d97706;
}

.modal-title {
  font-size: 16px;
  font-weight: 600;
  color: #111827;
  margin: 0 0 8px;
}

.modal-desc {
  font-size: 13px;
  color: #6b7280;
  line-height: 1.6;
  margin: 0 0 20px;
}
.modal-desc strong {
  color: #374151;
}

.modal-actions {
  display: flex;
  gap: 10px;
  justify-content: center;
}

.btn {
  font-size: 13px;
  font-weight: 500;
  padding: 8px 18px;
  border-radius: 7px;
  cursor: pointer;
  border: 1px solid transparent;
  transition: background 0.15s, border-color 0.15s;
}
.btn.ghost {
  color: #374151;
  background: #f3f4f6;
  border-color: #e5e7eb;
}
.btn.ghost:hover {
  background: #e5e7eb;
}
.btn.danger {
  color: #fff;
  background: #dc2626;
}
.btn.danger:hover {
  background: #b91c1c;
}

/* transitions */
.modal-fade-enter-active,
.modal-fade-leave-active {
  transition: opacity 0.2s ease;
}
.modal-fade-enter-from,
.modal-fade-leave-to {
  opacity: 0;
}

.modal-pop-enter-active,
.modal-pop-leave-active {
  transition: transform 0.22s cubic-bezier(0.22, 1, 0.36, 1), opacity 0.22s;
}
.modal-pop-enter-from,
.modal-pop-leave-to {
  transform: scale(0.92);
  opacity: 0;
}
</style>
