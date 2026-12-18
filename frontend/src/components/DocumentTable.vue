<script setup>
import { ref, watch } from 'vue'

// 接收母组件传递的文档列表
const props = defineProps({
  docs: {
    type: Array,
    default: () => []
  },

  canDelete: {
    type: Boolean,
    default: false
  },

  canReindex: {
    type: Boolean,
    default: false
  }
})

// 通知母组件执行删除、重建索引、重新上传失败文件
const emit = defineEmits([
  'delete-doc',
  'reindex-doc',
  'retry-doc'
])

// 文档状态配置
const STATUS_META = {
  queued: {
    label: '排队中',
    tone: 'queued'
  },
  parsing: {
    label: '解析中',
    tone: 'parsing'
  },
  chunking: {
    label: '分块中',
    tone: 'parsing'
  },
  embedding: {
    label: '向量化',
    tone: 'parsing'
  },
  indexing: {
    label: '索引中',
    tone: 'parsing'
  },
  ready: {
    label: '已完成',
    tone: 'ready'
  },
  failed: {
    label: '失败',
    tone: 'failed'
  },
  deleted: {
  label: '已删除',
  tone: 'queued'
  },
  processing: {
  label: '处理中',
  tone: 'parsing'
  },
}

// 删除确认弹窗
const confirmVisible = ref(false)
const pendingId = ref(null)

function askDelete(id) {
  if (!props.canDelete) return

  pendingId.value = id
  confirmVisible.value = true
}

function cancelDelete() {
  confirmVisible.value = false
  pendingId.value = null
}

watch(
  () => props.canDelete,
  allowed => {
    if (!allowed) {
      cancelDelete()
    }
  }
)

function confirmDelete() {
  if (!props.canDelete) {
    cancelDelete()
    return
  }
  if (pendingId.value === null) return
  emit('delete-doc', pendingId.value)
  cancelDelete()
}

// 重建索引
function reindex(id) {
  if (!props.canReindex) return
  emit('reindex-doc', id)
}

// 重新上传（针对上传失败的文件）
function retryDoc(id) {
  if (!props.canReindex) return
  emit('retry-doc', id)
}

// 获取待删除文档名称
function pendingName() {
  const doc = props.docs.find(
    d => d.id === pendingId.value
  )

  return doc ? doc.name : ''
}

</script>

<template>
  <div class="doc-table">

    <div class="doc-table-wrap">
      <table>
        <thead>
          <tr>
            <th>文档名称</th>
            <th class="col-type">文件类型</th>
            <th class="col-status">处理状态</th>
            <th class="col-progress">进度</th>
            <th>错误信息</th>
            <th class="col-actions">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="doc in docs" :key="doc.id">
            <td class="col-name" :title="doc.name">{{ doc.name }}</td>
            <td class="col-type">{{ doc.type }}</td>
            <td class="col-status">
              <span class="status-tag" :class="(STATUS_META[doc.status] || STATUS_META.failed).tone">
                {{ (STATUS_META[doc.status] || STATUS_META.failed).label }}
              </span>
            </td>
            <td class="col-progress">
              <div class="progress-bar">
                <div
                  class="progress-fill"
                  :class="(STATUS_META[doc.status] || STATUS_META.failed).tone"
                  :style="{ width: doc.progress + '%' }"
                ></div>
              </div>
              <span class="progress-num">{{ doc.progress }}%</span>
            </td>
            <td class="col-error">
              <span v-if="doc.error" :title="doc.error">{{ doc.error }}</span>
              <span v-else class="muted">—</span>
            </td>

<td class="col-actions">
  <button
    v-if="canReindex && doc.status === 'failed'"
    type="button"
    class="row-btn"
    @click="retryDoc(doc.id)"
  >
    重试
  </button>

  <button
    v-if="canReindex && doc.status === 'ready'"
    type="button"
    class="row-btn"
    @click="reindex(doc.id)"
  >
    重建索引
  </button>

  <button
    v-if="canDelete"
    type="button"
    class="row-btn danger"
    @click="askDelete(doc.id)"
  >
    删除
  </button>

  <span
    v-if="!canDelete && !canReindex"
    class="muted"
  >
    只读
  </span>
</td>
          </tr>
          <tr v-if="docs.length === 0">
            <td colspan="6" class="empty">暂无匹配文档</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div
      v-if="confirmVisible && canDelete"
      class="modal-mask"
      @click.self="cancelDelete"
    >
      <div class="modal">
        <p class="modal-title">确认删除</p>
        <p class="modal-text">
          确定要删除文档「<strong>{{ pendingName() }}</strong>」吗？此操作不可撤销。
        </p>
        <div class="modal-actions">
          <button type="button" class="modal-btn ghost" @click="cancelDelete">取消</button>
          <button type="button" class="modal-btn danger" @click="confirmDelete">删除</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.doc-table {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.doc-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.doc-search {
  width: 240px;
  padding: 8px 12px;
  font-size: 14px;
  border: 1px solid #d1d5db;
  border-radius: 8px;
  outline: none;
  transition: border-color 0.18s ease;
}

.doc-search:focus {
  border-color: #2563eb;
}

.doc-count {
  font-size: 13px;
  color: #6b7280;
}

.doc-table-wrap {
  background: #ffffff;
  border: 1px solid #e5e7eb;
  border-radius: 10px;
  overflow: hidden;
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: 14px;
}

thead {
  background: #f9fafb;
}

th {
  padding: 12px 16px;
  text-align: left;
  font-weight: 600;
  color: #4b5563;
  border-bottom: 1px solid #e5e7eb;
  white-space: nowrap;
}

td {
  padding: 12px 16px;
  color: #1f2937;
  border-bottom: 1px solid #f3f4f6;
  vertical-align: middle;
}

tbody tr:last-child td {
  border-bottom: none;
}

tbody tr:hover {
  background: #fafbfc;
}

.col-name {
  font-weight: 500;
  color: #111827;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 240px;
}

.col-type,
.col-status,
.col-progress {
  white-space: nowrap;
}

.col-error {
  color: #b91c1c;
  font-size: 13px;
  max-width: 240px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.muted {
  color: #9ca3af;
}

.col-actions {
  white-space: nowrap;
  text-align: right;
}

.row-btn {
  padding: 4px 10px;
  margin-left: 6px;
  font-size: 13px;
  color: #2563eb;
  background: transparent;
  border: 1px solid #bfdbfe;
  border-radius: 6px;
  cursor: pointer;
  transition: all 0.18s ease;
}

.row-btn:hover {
  background: #eff6ff;
}

.row-btn.danger {
  color: #dc2626;
  border-color: #fecaca;
}

.row-btn.danger:hover {
  background: #fef2f2;
}

.status-tag {
  display: inline-block;
  padding: 2px 10px;
  font-size: 12px;
  border-radius: 999px;
}

.status-tag.queued {
  color: #4b5563;
  background: #f3f4f6;
}

.status-tag.parsing {
  color: #1d4ed8;
  background: #eff6ff;
}

.status-tag.ready {
  color: #047857;
  background: #ecfdf5;
}

.status-tag.failed {
  color: #b91c1c;
  background: #fef2f2;
}

.progress-bar {
  display: inline-block;
  width: 90px;
  height: 6px;
  background: #f3f4f6;
  border-radius: 999px;
  overflow: hidden;
  vertical-align: middle;
}

.progress-fill {
  height: 100%;
  border-radius: 999px;
  transition: width 0.2s ease;
}

.progress-fill.queued {
  background: #9ca3af;
}

.progress-fill.parsing {
  background: #2563eb;
}

.progress-fill.ready {
  background: #10b981;
}

.progress-fill.failed {
  background: #ef4444;
}

.progress-num {
  margin-left: 8px;
  font-size: 12px;
  color: #6b7280;
}

.empty {
  text-align: center;
  color: #9ca3af;
  padding: 28px 0;
}

.modal-mask {
  position: fixed;
  inset: 0;
  z-index: 50;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(15, 23, 42, 0.45);
}

.modal {
  width: 360px;
  max-width: calc(100vw - 32px);
  background: #ffffff;
  border-radius: 10px;
  padding: 20px 22px;
  box-shadow: 0 10px 30px rgba(0, 0, 0, 0.18);
}

.modal-title {
  margin: 0 0 8px;
  font-size: 16px;
  font-weight: 600;
  color: #111827;
}

.modal-text {
  margin: 0 0 18px;
  font-size: 14px;
  line-height: 1.5;
  color: #4b5563;
}

.modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}

.modal-btn {
  padding: 7px 16px;
  font-size: 14px;
  border-radius: 8px;
  cursor: pointer;
  transition: all 0.18s ease;
}

.modal-btn.ghost {
  color: #4b5563;
  background: #f3f4f6;
  border: 1px solid transparent;
}

.modal-btn.ghost:hover {
  background: #e5e7eb;
}

.modal-btn.danger {
  color: #ffffff;
  background: #dc2626;
  border: 1px solid #dc2626;
}

.modal-btn.danger:hover {
  background: #b91c1c;
}
</style>
