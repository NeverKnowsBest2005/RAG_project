<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import DocumentUpload from '../components/DocumentUpload.vue'
import DocumentTable from '../components/DocumentTable.vue'
import { documentApi } from '../api/services'
import {
  PERMISSIONS,
  hasPermission
} from '../auth/permissions'

const docs = ref([])
const loading = ref(false)
const errorMsg = ref('')
const busyIds = new Set()

// ========== 知识库角色权限 ==========

const canReadDocuments = computed(() =>
  hasPermission(PERMISSIONS.KB_READ)
)

const canUploadDocuments = computed(() =>
  hasPermission(PERMISSIONS.DOCUMENT_UPLOAD)
)

const canDeleteDocuments = computed(() =>
  hasPermission(PERMISSIONS.DOCUMENT_DELETE)
)

const canReindexDocuments = computed(() =>
  hasPermission(PERMISSIONS.DOCUMENT_REINDEX)
)

// 搜索、筛选与分页
const keyword = ref('')
const statusFilter = ref('')
const page = ref(1)
const pageSize = ref(10)
const total = ref(0)

const totalPages = computed(() =>
  Math.max(1, Math.ceil(total.value / pageSize.value))
)

let mounted = true
let requestSeq = 0
let refreshTimer = null

function formatError(error) {
  if (!error) return ''
  if (typeof error === 'string') return error

  return [error.code, error.message]
    .filter(Boolean)
    .join('：')
}

function toTableDoc(record) {
  const name = record.doc_name || ''
  const ext = name.split('.').pop()?.toUpperCase() || ''

  // 已完成、失败等终态优先使用文档状态
  const terminal = ['ready', 'failed', 'deleted']
    .includes(record.status)

  const status = terminal
    ? record.status
    : record.job?.stage || record.status || 'queued'

  return {
    id: record.doc_id,
    name,
    type: ext || '未知',
    status,
    progress: record.job?.progress ?? 0,
    error: formatError(record.error || record.job?.error)
  }
}

async function loadDocuments(silent = false) {
  if (!mounted) return

  if (!canReadDocuments.value) {
    requestSeq++
    docs.value = []
    total.value = 0
    loading.value = false
    errorMsg.value = '当前角色没有知识库查看权限'
    return
  }

  const seq = ++requestSeq

  if (!silent) {
    loading.value = true
    errorMsg.value = ''
  }

  try {
    const result = await documentApi.list({
      q: keyword.value.trim() || undefined,
      status: statusFilter.value || undefined,
      limit: pageSize.value,
      offset: (page.value - 1) * pageSize.value
    })

    // 防止旧请求覆盖新搜索或新分页结果
    if (!mounted || seq !== requestSeq) return

    total.value = result.total

    // 删除最后一页的最后一条文档时自动回退
    if (page.value > totalPages.value) {
      page.value = totalPages.value
      return await loadDocuments(silent)
    }

    docs.value = result.items.map(toTableDoc)
    errorMsg.value = ''

  } catch (error) {
    if (!mounted || seq !== requestSeq) return

    errorMsg.value =
      error instanceof Error ? error.message : '读取文档列表失败'
  } finally {
    if (mounted && seq === requestSeq) {
      loading.value = false
    }
  }
}

function applyFilters() {
  page.value = 1
  void loadDocuments()
}

function changePage(nextPage) {
  if (nextPage < 1 || nextPage > totalPages.value) return

  page.value = nextPage
  void loadDocuments()
}

function handleUploadDone() {
  void loadDocuments()
}

async function handleDeleteDoc(id) {
  if (!mounted) return

  if (!canDeleteDocuments.value) {
    errorMsg.value = '当前角色没有删除文档的权限'
    return
  }

  if (busyIds.has(id)) return
  busyIds.add(id)

  try {
    await documentApi.remove(id)
    await loadDocuments()
  } catch (error) {
    errorMsg.value =
      error instanceof Error ? error.message : '删除文档失败'
  } finally {
    busyIds.delete(id)
  }
}

async function handleReindexDoc(id) {
  if (!mounted) return

  if (!canReindexDocuments.value) {
    errorMsg.value = '当前角色没有重新索引的权限'
    return
  }

  if (busyIds.has(id)) return
  busyIds.add(id)

  try {
    await documentApi.reindex(id)
    await loadDocuments()
  } catch (error) {
    errorMsg.value =
      error instanceof Error ? error.message : '重建索引失败'
  } finally {
    busyIds.delete(id)
  }
}

function handleRetryDoc(id) {
  void handleReindexDoc(id)
}

// 持续刷新当前文档列表中的任务摘要
async function pollDocuments() {
  if (!mounted) return

  if (
    !loading.value &&
    busyIds.size === 0 &&
    !document.hidden
  ) {
    await loadDocuments(true)
  }

  if (mounted) {
    refreshTimer = setTimeout(pollDocuments, 5000)
  }
}

onMounted(() => {
  void loadDocuments()
  refreshTimer = setTimeout(pollDocuments, 5000)
})

onBeforeUnmount(() => {
  mounted = false
  clearTimeout(refreshTimer)
})
</script>

<template>
  <div class="kb-view">
    <div class="kb-container">
      <div class="kb-page-header">
        <div>
          <h2 class="kb-title">知识库管理</h2>
          <p class="kb-subtitle">上传并管理用于智能问答的文档资料</p>
        </div>
      </div>

      <!-- 文件上传区域 -->
      <section
        v-if="canReadDocuments && canUploadDocuments"
        class="kb-upload-area"
      >
        <DocumentUpload
          @upload-done="handleUploadDone"
        />
      </section>

      <!-- 只读用户权限提示 -->
      <section
        v-else-if="canReadDocuments"
        class="kb-permission-notice"
      >
        <div class="permission-notice-title">
          知识库只读模式
        </div>

        <p>
          当前角色可以查看知识库文档，
          但没有上传文档的权限。
        </p>
      </section>
      
      <!-- 新文档列表 -->
<section
  v-if="canReadDocuments"
  class="kb-doc-list"
>
  <h3>文档列表</h3>

  <div class="kb-toolbar">
    <input
      v-model="keyword"
      type="text"
      placeholder="搜索文档名称"
      maxlength="100"
      @keyup.enter="applyFilters"
    />

    <button type="button" @click="applyFilters">
      搜索
    </button>

    <select v-model="statusFilter" @change="applyFilters">
      <option value="">全部状态</option>
      <option value="queued">排队中</option>
      <option value="processing">处理中</option>
      <option value="ready">已完成</option>
      <option value="failed">失败</option>
    </select>

    <button type="button" @click="loadDocuments()">
      刷新
    </button>
  </div>

  <p v-if="loading" style="color: #6b7280;">
    正在加载文档列表...
  </p>

  <p v-if="errorMsg" style="color: #dc2626;">
    {{ errorMsg }}
  </p>

  <DocumentTable
    :docs="docs"
    :can-delete="canDeleteDocuments"
    :can-reindex="canReindexDocuments"
    @delete-doc="handleDeleteDoc"
    @reindex-doc="handleReindexDoc"
    @retry-doc="handleRetryDoc"
  />

  <div class="kb-pagination">
    <span>共 {{ total }} 条文档</span>

    <select v-model.number="pageSize" @change="applyFilters">
      <option :value="10">每页 10 条</option>
      <option :value="20">每页 20 条</option>
      <option :value="50">每页 50 条</option>
    </select>

    <button
      type="button"
      :disabled="page <= 1 || loading"
      @click="changePage(page - 1)"
    >
      上一页
    </button>

    <span>{{ page }} / {{ totalPages }}</span>

    <button
      type="button"
      :disabled="page >= totalPages || loading"
      @click="changePage(page + 1)"
    >
      下一页
    </button>
  </div>
</section>
<section
  v-else
  class="kb-permission-notice"
>
  <div class="permission-notice-title">
    暂无访问权限
  </div>

  <p>当前角色没有知识库查看权限。</p>
</section>
    </div>
  </div>
</template>


<style scoped>
.kb-view {
  height: 100%;
  background: #f5f7fa;
  padding: 24px;
  overflow: auto;
}

.kb-container {
  max-width: 1100px;
  margin: 0 auto;
}

.kb-page-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  margin-bottom: 24px;
}

.kb-title {
  font-size: 22px;
  font-weight: 600;
  color: #111827;
  margin: 0 0 4px 0;
}

.kb-subtitle {
  font-size: 13px;
  color: #6b7280;
  margin: 0;
}

.kb-upload-area {
  margin-bottom: 24px;
}

.kb-doc-list {
  margin-top: 24px;
}

.kb-doc-list h3 {
  font-size: 17px;
  font-weight: 600;
  color: #111827;
  margin: 0 0 16px 0;
}

.kb-toolbar,
.kb-pagination {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin: 14px 0;
}

.kb-pagination {
  justify-content: flex-end;
  color: #6b7280;
  font-size: 13px;
}

.kb-toolbar input,
.kb-toolbar select,
.kb-pagination select,
.kb-toolbar button,
.kb-pagination button {
  padding: 8px 12px;
  border: 1px solid #d1d5db;
  border-radius: 7px;
  background: #fff;
  color: #374151;
  font-size: 13px;
}

.kb-toolbar input {
  min-width: 180px;
}

.kb-toolbar button,
.kb-pagination button {
  cursor: pointer;
}

.kb-toolbar button:hover,
.kb-pagination button:not(:disabled):hover {
  border-color: #2563eb;
  color: #2563eb;
}

.kb-pagination button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.kb-permission-notice {
  padding: 18px 22px;
  margin-bottom: 20px;
  border: 1px solid #bfdbfe;
  border-radius: 12px;
  background: #eff6ff;
  color: #1e40af;
}

.permission-notice-title {
  font-size: 15px;
  font-weight: 600;
  margin-bottom: 6px;
}

.kb-permission-notice p {
  margin: 0;
  color: #64748b;
  font-size: 13px;
  line-height: 1.7;
}
</style>