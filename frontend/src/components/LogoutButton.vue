
<script setup lang="ts">
import { ref, onBeforeUnmount } from 'vue'
import { LogOut, ShieldCheck, X } from 'lucide-vue-next'

const emit = defineEmits<{
  logout: []
}>()

const dialog = ref<HTMLDialogElement | null>(null)

function openConfirm() {
  dialog.value?.showModal()
}

function closeConfirm() {
  dialog.value?.close()
}

function confirmLogout() {
  closeConfirm()
  emit('logout')
}

onBeforeUnmount(closeConfirm)
</script>

<template>
  <button
    type="button"
    class="logout-button"
    @click="openConfirm"
  >
    <LogOut :size="16" />
    <span>退出登录</span>
  </button>

  <Teleport to="body">
    <dialog
      ref="dialog"
      class="logout-dialog"
      aria-labelledby="logout-title"
    >
      <div class="dialog-header">
        <div class="dialog-icon">
          <ShieldCheck :size="24" />
        </div>

        <button
          type="button"
          class="close-button"
          aria-label="关闭"
          @click="closeConfirm"
        >
          <X :size="20" />
        </button>
      </div>

      <h2 id="logout-title">
        确认退出登录？
      </h2>

      <p class="dialog-description">
        退出后将返回登录页面。
        已保存到服务器的历史会话和文档不会被删除。
      </p>

      <div class="dialog-actions">
        <button
          type="button"
          class="cancel-button"
          autofocus
          @click="closeConfirm"
        >
          取消
        </button>

        <button
          type="button"
          class="confirm-button"
          @click="confirmLogout"
        >
          确认退出
        </button>
      </div>
    </dialog>
  </Teleport>
</template>

<style scoped>
.logout-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  padding: 8px 13px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #ffffff;
  color: #64748b;
  font-size: 13px;
  white-space: nowrap;
  cursor: pointer;
  transition: all 0.2s ease;
}

.logout-button:hover {
  border-color: #fecaca;
  background: #fef2f2;
  color: #dc2626;
}

.logout-dialog {
  box-sizing: border-box;
  width: min(420px, calc(100vw - 32px));
  padding: 26px;
  border: 1px solid #e2e8f0;
  border-radius: 18px;
  background: #ffffff;
  color: #1e293b;
  box-shadow: 0 20px 60px #0f172a26;
}

.logout-dialog::backdrop {
  background: #0f172a66;
  backdrop-filter: blur(3px);
}

.dialog-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
}

.dialog-icon {
  display: grid;
  place-items: center;
  width: 48px;
  height: 48px;
  border-radius: 13px;
  background: #eff6ff;
  color: #2563eb;
}

.close-button {
  padding: 5px;
  border: none;
  background: transparent;
  color: #94a3b8;
  cursor: pointer;
}

.logout-dialog h2 {
  margin: 20px 0 10px;
  font-size: 20px;
}

.dialog-description {
  margin: 0;
  color: #64748b;
  font-size: 14px;
  line-height: 1.8;
}

.dialog-actions {
  display: flex;
  justify-content: flex-end;
  gap: 12px;
  margin-top: 26px;
}

.cancel-button,
.confirm-button {
  padding: 10px 20px;
  border-radius: 8px;
  font-size: 14px;
  cursor: pointer;
}

.cancel-button {
  border: 1px solid #e2e8f0;
  background: #ffffff;
  color: #475569;
}

.confirm-button {
  border: 1px solid #dc2626;
  background: #dc2626;
  color: #ffffff;
}

.confirm-button:hover {
  background: #b91c1c;
}

button:focus-visible {
  outline: 2px solid #2563eb;
  outline-offset: 3px;
}

@media (prefers-reduced-motion: reduce) {
  .logout-button {
    transition: none;
  }
}
</style>