
<script setup lang="ts">
import { ref, reactive, computed, onBeforeUnmount } from 'vue'
import { documentApi } from '../api/services'
import { ApiError } from '../api/client'

type UploadStatus = 'uploading' | 'failed' | 'accepted'

interface UploadJob {
  id: string
  docId?: string
  file: File
  fileName: string
  fileSize: number
  status: UploadStatus
  progress: number
  error: string
  busy: boolean
}

const emit = defineEmits(['upload-done'])

const ACCEPTED_EXT = ['pdf', 'docx', 'md', 'txt', 'html']
const MAX_SIZE = 20 * 1024 * 1024

const STATUS_META = {
  uploading: { label: '上传中', tone: 'active' },
  failed: { label: '失败', tone: 'fail' },
  accepted: { label: '已接收', tone: 'ok' }
}

const isDragging = ref(false)
const errorMsg = ref('')
const successMsg = ref('')
const jobs = ref<UploadJob[]>([])
const fileInput = ref<HTMLInputElement | null>(null)

const visibleJobs = computed(() =>
  jobs.value.filter(job => !job.docId)
)

let nextId = 0
let mounted = true

// 保存每个上传任务的取消控制器
const uploadControllers =
  new Map<string, AbortController>()

function getExt(name: string): string {
  return name.split('.').pop()?.toLowerCase() || ''
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`

  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`
  }

  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

function validate(file: File): string {
  if (!ACCEPTED_EXT.includes(getExt(file.name))) {
    return '不支持的文件格式'
  }

  if (file.size === 0) {
    return '不能上传空文件'
  }

  if (file.size > MAX_SIZE) {
    return '文件超过 20MB 限制'
  }

  return ''
}

async function uploadJob(job: UploadJob) {
  if (!mounted || job.busy) return

  const controller = new AbortController()

  uploadControllers.set(
    job.id,
    controller
  )

  job.busy = true
  job.status = 'uploading'
  job.progress = 0
  job.error = ''

  try {
    const result = await documentApi.upload(
      job.file,
      undefined,

      percent => {
        if (
          mounted &&
          !controller.signal.aborted
        ) {
          job.progress = percent
        }
      },

      controller.signal
    )

    if (
      !mounted ||
      controller.signal.aborted
    ) {
      return
    }

    const record = result.document

    job.docId = record.doc_id
    job.status = 'accepted'
    job.progress = 100

    if (result.deduped) {
      successMsg.value =
        `${job.fileName}：文件已存在，未重复创建文档`
    } else {
      successMsg.value =
        `${job.fileName}：上传成功，已提交处理任务`
    }

    emit('upload-done', record)

    jobs.value = jobs.value.filter(
      j => j.id !== job.id
    )

  } catch (error) {
    if (
      !mounted ||
      controller.signal.aborted
    ) {
      return
    }

    job.status = 'failed'

    job.error = error instanceof ApiError
      ? `[${error.code}] ${error.message}`
      : error instanceof Error
        ? error.message
        : '文件上传失败'

    errorMsg.value =
      `${job.fileName}：${job.error}`

  } finally {
    if (
      uploadControllers.get(job.id) ===
      controller
    ) {
      uploadControllers.delete(job.id)
    }

    job.busy = false
  }
}

function addJob(file: File) {
  const error = validate(file)

  if (error) {
    errorMsg.value = `${file.name}：${error}`
    return
  }

  errorMsg.value = ''
  successMsg.value = ''

  const job = reactive<UploadJob>({
    id: `local_${++nextId}`,
    file,
    fileName: file.name,
    fileSize: file.size,
    status: 'uploading',
    progress: 0,
    error: '',
    busy: false
  })

  jobs.value.unshift(job)
  void uploadJob(job)
}

function retryJob(id: string) {
  const job = jobs.value.find(j => j.id === id)

  if (job && !job.busy) {
    errorMsg.value = ''
    successMsg.value = ''
    void uploadJob(job)
  }
}

function remove(job: UploadJob) {
  if (job.busy) return
  jobs.value = jobs.value.filter(j => j.id !== job.id)
}

function onFileChange(event: Event) {
  const target = event.target as HTMLInputElement

  Array.from(target.files || []).forEach(addJob)
  target.value = ''
}

function onDrop(event: DragEvent) {
  isDragging.value = false
  Array.from(event.dataTransfer?.files || []).forEach(addJob)
}

function triggerPick() {
  fileInput.value?.click()
}

onBeforeUnmount(() => {
  mounted = false

  // 取消所有仍在进行的上传
  for (
    const controller
    of uploadControllers.values()
  ) {
    controller.abort()
  }

  uploadControllers.clear()

  // 释放本地文件对象及任务状态
  jobs.value = []
})
</script>

<template>
  <div class="doc-upload">
    <div
      class="drop-zone"
      :class="{ active: isDragging }"
      @dragover.prevent="isDragging = true"
      @dragleave.prevent="isDragging = false"
      @drop.prevent="onDrop"
      @click="triggerPick"
    >
      <input
        ref="fileInput"
        type="file"
        multiple
        hidden
        :accept="ACCEPTED_EXT.map((e) => '.' + e).join(',')"
        @change="onFileChange"
      />
      <div class="drop-icon">↑</div>
      <p class="drop-title">点击选择文件，或拖拽到此处上传</p>
      <p class="drop-hint">
        支持 PDF、DOCX、MD、TXT、HTML，单个文件不超过 20MB
      </p>
    </div>
    
<p v-if="errorMsg" class="upload-error">
  {{ errorMsg }}
</p>
<p v-if="successMsg" class="upload-success" role="status">
  {{ successMsg }}
</p>

<ul v-if="visibleJobs.length" class="job-list">
  <li
    v-for="job in visibleJobs"
    :key="job.id"
    class="job-item"
  >
    <div class="job-head">
      <span class="job-name">{{ job.fileName }}</span>
      <span class="job-size">{{ formatSize(job.fileSize) }}</span>
      <span
        class="job-status"
        :class="STATUS_META[job.status]?.tone || 'pending'"
      >
        {{ STATUS_META[job.status]?.label || job.status }}
      </span>
    </div>

    <div class="job-progress">
      <div class="progress-bar">
        <div
          class="progress-fill"
          :class="STATUS_META[job.status]?.tone || 'pending'"
          :style="{ width: job.progress + '%' }"
        ></div>
      </div>
      <span class="progress-num">{{ job.progress }}%</span>
    </div>

    <div v-if="job.error" class="job-error">
      <span>{{ job.error }}</span>
    </div>

    <div class="job-done">
      <span v-if="job.docId">
        文档编号：{{ job.docId }}
      </span>
      <span v-else>等待服务器响应</span>

      <button
        v-if="job.status === 'failed' && !job.docId"
        class="job-btn"
        type="button"
        @click="retryJob(job.id)"
      >
        重新上传
      </button>

      <button
        class="job-btn ghost"
        type="button"
        @click="remove(job)"
        :disabled="job.busy"
      >
        移除显示
      </button>
    </div>
  </li>
</ul>
  </div>
</template>

<style scoped>
.doc-upload {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.drop-zone {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 28px 20px;
  background: #ffffff;
  border: 2px dashed #cbd5e1;
  border-radius: 10px;
  cursor: pointer;
  transition: all 0.18s ease;
}

.drop-zone:hover {
  border-color: #93c5fd;
  background: #f8fafc;
}

.drop-zone.active {
  border-color: #2563eb;
  background: #eff6ff;
}

.drop-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  border-radius: 50%;
  background: #eff6ff;
  color: #2563eb;
  font-size: 16px;
  font-weight: 700;
}

.drop-title {
  margin: 4px 0 0;
  font-size: 14px;
  font-weight: 600;
  color: #111827;
}

.drop-hint {
  margin: 0;
  font-size: 12px;
  color: #9ca3af;
}

.upload-error {
  margin: 0;
  padding: 8px 12px;
  font-size: 13px;
  color: #b91c1c;
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 8px;
}

.job-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.job-item {
  padding: 12px 14px;
  background: #ffffff;
  border: 1px solid #e5e7eb;
  border-radius: 10px;
}

.job-head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.job-name {
  flex: 1;
  font-size: 14px;
  font-weight: 500;
  color: #111827;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.job-size {
  font-size: 12px;
  color: #6b7280;
}

.job-status {
  padding: 2px 10px;
  font-size: 12px;
  border-radius: 999px;
  white-space: nowrap;
}

.job-status.pending {
  color: #b45309;
  background: #fffbeb;
}

.job-status.active {
  color: #1d4ed8;
  background: #eff6ff;
}

.job-status.ok {
  color: #047857;
  background: #ecfdf5;
}

.job-status.fail {
  color: #b91c1c;
  background: #fef2f2;
}

.job-progress {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 10px;
}

.progress-bar {
  flex: 1;
  height: 6px;
  background: #f3f4f6;
  border-radius: 999px;
  overflow: hidden;
}

.progress-fill {
  height: 100%;
  border-radius: 999px;
  transition: width 0.2s ease;
}

.progress-fill.pending {
  background: #f59e0b;
}

.progress-fill.active {
  background: #2563eb;
}

.progress-fill.ok {
  background: #10b981;
}

.progress-fill.fail {
  background: #ef4444;
}

.progress-num {
  width: 40px;
  text-align: right;
  font-size: 12px;
  color: #6b7280;
}

.job-error,
.job-done {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-top: 10px;
  font-size: 13px;
}

.job-error {
  color: #b91c1c;
}

.job-done {
  color: #047857;
}

.job-btn {
  padding: 4px 12px;
  font-size: 13px;
  color: #ffffff;
  background: #2563eb;
  border: none;
  border-radius: 6px;
  cursor: pointer;
  transition: background 0.18s ease;
}

.job-btn:hover {
  background: #1d4ed8;
}

.job-btn.ghost {
  color: #4b5563;
  background: transparent;
  border: 1px solid #d1d5db;
}

.job-btn.ghost:hover {
  background: #f3f4f6;
}

.upload-success {
  padding: 12px 16px;
  margin: 0;
  color: #047857;
  background: #ecfdf5;
  border: 1px solid #a7f3d0;
  border-radius: 8px;
  font-size: 14px;
}
</style>
