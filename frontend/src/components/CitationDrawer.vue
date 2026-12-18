<template>
  <Teleport to="body">
    <Transition name="citation-fade">
      <div v-if="visible" class="citation-overlay" @click.self="handleClose">
        <Transition name="citation-slide" appear>
          <aside v-if="visible" class="citation-drawer" role="dialog" aria-modal="true">
            <!-- Header -->
            <header class="drawer-header">
              <div class="header-title">
                <FileText class="title-icon" :size="18" />
                <span class="title-text" :title="doc_name">{{ doc_name || '引用来源' }}</span>
              </div>
              <button class="close-btn" aria-label="关闭" @click="handleClose">
                <X :size="18" />
              </button>
            </header>

<div
  v-if="canOpenOriginal"
  class="original-file-actions"
>
  <button
    v-if="!originalFileUrl"
    type="button"
    class="original-file-link"
    :disabled="fileLoading"
    @click="loadOriginalFile"
  >
    {{ fileLoading
      ? '正在获取 PDF 原文…'
      : '获取 PDF 原文'
    }}
  </button>

  <a
    v-else
    :href="pdfPreviewUrl"
    target="_blank"
    rel="noopener noreferrer"
    class="original-file-link"
  >
    {{ page_no > 0
      ? `查看 PDF 原文 · 第 ${page_no} 页`
      : '查看原始文件'
    }}
  </a>

  <p
    v-if="fileError"
    class="original-file-error"
    role="alert"
  >
    {{ fileError }}
  </p>
</div>

            <!-- Body -->
            <div class="drawer-body">
            <section v-if="snippet" class="snippet-section">
              <h4 class="section-title">引用片段</h4>
              <blockquote class="snippet-block">
                {{ snippet }}
              </blockquote>
            </section>
              <!-- Loading -->
              <div v-if="loading" class="state-block">
                <Loader2 class="spin-icon" :size="24" />
                <p>正在加载原文内容…</p>
              </div>

              <!-- Deleted -->
              <div v-else-if="deleted" class="state-block deleted-block">
                <FileX class="deleted-icon" :size="28" />
                <p class="deleted-text">该文档已被删除，无法查看原文</p>
              </div>

              <!-- Error -->
              <div v-else-if="error" class="state-block">
                <AlertCircle :size="24" />
                <p>{{ error }}</p>
              </div>

              <!-- Content -->
              <div v-else class="content-wrap">
                <!-- Meta info -->
                <div class="meta-bar">
                  <span v-if="isPdfMode" class="meta-tag">
                    <FileText :size="14" /> PDF · 第 {{ page_no }} 页
                  </span>
                  <span v-else class="meta-tag">
                    <AlignLeft :size="14" /> 文本 · 第 {{ start_line }}-{{ end_line }} 行
                  </span>
                </div>

                <!-- Context lines -->
                <section class="context-section">
                  <h4 class="section-title">原文上下文</h4>

                  <!-- PDF mode: page preview -->

                  <!-- Text mode: highlighted line range -->
                  <div v-if="!isPdfMode" class="line-list">
                    <div
                      v-for="line in contextLines"
                      :key="line.no"
                      class="line-row"
                      :class="{
                        'line-highlight':
                        start_line > 0 &&
                        line.no >= start_line &&
                        line.no <= Math.max(start_line, end_line)
                      }"
                    >
                      <span class="line-no">{{ line.no }}</span>
                      <span class="line-text">{{ line.text }}</span>
                    </div>
                  </div>
                </section>
              </div>
            </div>
          </aside>
        </Transition>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup lang="ts">
import {
  ref,
  computed,
  watch,
  onBeforeUnmount
} from 'vue'
import {
  PERMISSIONS,
  hasPermission
} from '../auth/permissions'
import { authSessionStore } from '../auth/session'
import {
  FileText,
  FileX,
  X,
  Loader2,
  AlertCircle,
  AlignLeft,
} from 'lucide-vue-next'
import { documentApi } from '../api/services'

interface Props {
  visible: boolean
  doc_id: string | number
  doc_name?: string
  page_no?: number
  start_line?: number
  end_line?: number
  snippet?: string
}

const props = withDefaults(defineProps<Props>(), {
  doc_name: '',
  page_no: 0,
  start_line: 0,
  end_line: 0,
  snippet: '',
})

const emit = defineEmits<{
  (e: 'update:visible', val: boolean): void
  (e: 'close'): void
}>()

const loading = ref(false)
const deleted = ref(false)
const error = ref('')
const contextText = ref('')
const contextLines = ref<{ no: number; text: string }[]>([])

const isPdfMode = computed(() =>
  props.page_no > 0 ||
  /\.pdf$/i.test(props.doc_name)
)

const canOpenOriginal = computed(() =>
  Boolean(props.doc_id) &&
  isPdfMode.value &&
  hasPermission(
    PERMISSIONS.DOCUMENT_DOWNLOAD
  )
)

const fileLoading = ref(false)
const fileError = ref('')
const originalFileUrl = ref('')

let fileController: AbortController | null = null

function clearOriginalFile() {
  fileController?.abort()
  fileController = null

  if (originalFileUrl.value) {
    URL.revokeObjectURL(
      originalFileUrl.value
    )
  }

  originalFileUrl.value = ''
  fileLoading.value = false
  fileError.value = ''
}

async function loadOriginalFile() {
  if (
    !props.visible ||
    !canOpenOriginal.value ||
    fileLoading.value
  ) {
    return
  }

  clearOriginalFile()

  const controller = new AbortController()

  fileController = controller
  fileLoading.value = true

  try {
    const blob = await documentApi.fetchFile(
      String(props.doc_id),
      controller.signal
    )

    if (
      controller.signal.aborted ||
      fileController !== controller ||
      !props.visible ||
      !canOpenOriginal.value
    ) {
      return
    }

    originalFileUrl.value =
      URL.createObjectURL(blob)

  } catch (e: unknown) {
    if (
      controller.signal.aborted ||
      fileController !== controller
    ) {
      return
    }

    fileError.value = e instanceof Error
      ? e.message
      : '原始文件加载失败'

  } finally {
    if (fileController === controller) {
      fileLoading.value = false
      fileController = null
    }
  }
}

const pdfPreviewUrl = computed(() => {
  if (!originalFileUrl.value) return ''

  return props.page_no > 0
    ? `${originalFileUrl.value}#page=${props.page_no}`
    : originalFileUrl.value
})

function handleClose() {
  emit('update:visible', false)
  emit('close')
}


let contextRequestSeq = 0

async function fetchContext() {
  const seq = ++contextRequestSeq

  loading.value = true
  deleted.value = false
  error.value = ''
  contextText.value = ''
  contextLines.value = []

  try {
    if (!props.doc_id) {
      error.value =
        '该引用没有关联文档 ID，暂时无法定位原文'
      return
    }

    if (isPdfMode.value) {
      error.value = canOpenOriginal.value
        ? '请通过上方按钮获取并查看 PDF 原始文件'
        : '当前角色没有查看 PDF 原始文件的权限'
      return
    }

    const result = await documentApi.content(
      String(props.doc_id),
      props.start_line > 0
        ? { around_line: props.start_line }
        : {}
    )

    // 用户已经切换引用时，不显示旧请求的结果
    if (seq !== contextRequestSeq) return

    contextText.value = result.text || ''

    const firstLine = result.start_line ?? 1

    contextLines.value = contextText.value
      .split('\n')
      .map((text, index) => ({
        no: firstLine + index,
        text
      }))

    if (!contextText.value) {
      error.value = '后端没有返回可显示的原文内容'
    }

  } catch (e: unknown) {
    if (seq !== contextRequestSeq) return

    const status = (
      e && typeof e === 'object' && 'status' in e
        ? e.status
        : undefined
    )

    if (status === 404) {
      deleted.value = true
    } else {
      error.value = e instanceof Error
        ? e.message
        : '加载原文失败'
    }
  } finally {
    if (seq === contextRequestSeq) {
      loading.value = false
    }
  }
}

watch(
  () => [
    props.visible,
    props.doc_id,
    props.doc_name,
    props.page_no,
    props.start_line,
    props.end_line,
    props.snippet
  ],
  () => {
    clearOriginalFile()
    if (props.visible) {
      void fetchContext()
    } else {
      contextRequestSeq++
    }
  },
  { immediate: true }
)

watch(
  [
    authSessionStore.session,
    canOpenOriginal
  ],
  () => {
    clearOriginalFile()
  },
  { flush: 'sync' }
)

onBeforeUnmount(() => {
  contextRequestSeq++

  clearOriginalFile()
})
</script>

<style scoped>
.citation-overlay {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.45);
  display: flex;
  justify-content: flex-end;
  z-index: 9999;
}

.citation-drawer {
  width: 480px;
  max-width: 92vw;
  height: 100%;
  background: #ffffff;
  display: flex;
  flex-direction: column;
  box-shadow: -8px 0 30px rgba(0, 0, 0, 0.15);
}

.drawer-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px 20px;
  border-bottom: 1px solid #e5e7eb;
  flex-shrink: 0;
}

.header-title {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.title-icon {
  color: #2563eb;
  flex-shrink: 0;
}

.title-text {
  font-size: 15px;
  font-weight: 600;
  color: #111827;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.close-btn {
  border: none;
  background: transparent;
  cursor: pointer;
  padding: 6px;
  border-radius: 6px;
  color: #6b7280;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: background 0.2s, color 0.2s;
  flex-shrink: 0;
}
.close-btn:hover {
  background: #f3f4f6;
  color: #111827;
}

.drawer-body {
  flex: 1;
  overflow-y: auto;
  padding: 20px;
}

.state-block {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 60px 20px;
  color: #6b7280;
  text-align: center;
}

.spin-icon {
  animation: spin 1s linear infinite;
  color: #2563eb;
}

.deleted-block {
  color: #9ca3af;
}
.deleted-icon {
  color: #d1d5db;
}
.deleted-text {
  font-size: 15px;
  color: #4b5563;
}

.content-wrap {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.meta-bar {
  display: flex;
  gap: 8px;
}

.meta-tag {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: #2563eb;
  background: #eff6ff;
  padding: 4px 10px;
  border-radius: 999px;
}

.section-title {
  font-size: 13px;
  font-weight: 600;
  color: #374151;
  margin: 0 0 10px 0;
  text-transform: uppercase;
  letter-spacing: 0.04em;
}

.snippet-block {
  margin: 0;
  padding: 12px 14px;
  background: #f9fafb;
  border-left: 3px solid #2563eb;
  border-radius: 6px;
  font-size: 14px;
  line-height: 1.6;
  color: #1f2937;
  white-space: pre-wrap;
}

.pdf-preview {
  margin-top: 4px;
}

.page-frame {
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  overflow: hidden;
}

.page-stub {
  background: #f3f4f6;
  padding: 6px 12px;
  font-size: 12px;
  color: #6b7280;
  border-bottom: 1px solid #e5e7eb;
}

.page-text {
  margin: 0;
  padding: 14px;
  font-size: 14px;
  line-height: 1.7;
  color: #374151;
  white-space: pre-wrap;
}

.line-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-family: 'SFMono-Regular', Menlo, Consolas, monospace;
}

.line-row {
  display: flex;
  gap: 12px;
  padding: 4px 10px;
  border-radius: 4px;
  font-size: 13px;
  line-height: 1.6;
  transition: background 0.15s;
}
.line-row:hover {
  background: #f9fafb;
}

.line-highlight {
  background: #fef3c7;
  border-left: 3px solid #f59e0b;
  padding-left: 7px;
}
.line-highlight:hover {
  background: #fde68a;
}

.line-no {
  color: #9ca3af;
  min-width: 32px;
  text-align: right;
  user-select: none;
  flex-shrink: 0;
}

.line-text {
  color: #1f2937;
  white-space: pre-wrap;
}

/* Transitions */
.citation-fade-enter-active,
.citation-fade-leave-active {
  transition: opacity 0.25s ease;
}
.citation-fade-enter-from,
.citation-fade-leave-to {
  opacity: 0;
}

.citation-slide-enter-active,
.citation-slide-leave-active {
  transition: transform 0.28s cubic-bezier(0.22, 1, 0.36, 1);
}
.citation-slide-enter-from,
.citation-slide-leave-to {
  transform: translateX(100%);
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 640px) {
  .citation-drawer {
    width: 100vw;
  }
}

.original-file-link {
  display: block;
  padding: 10px 20px;
  color: #2563eb;
  font-size: 13px;
  text-decoration: underline;
  border-bottom: 1px solid #e5e7eb;
}

.original-file-actions {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
}

button.original-file-link {
  border: none;
  cursor: pointer;
  font-family: inherit;
}

button.original-file-link:disabled {
  opacity: 0.6;
  cursor: wait;
}

.original-file-error {
  margin: 6px 20px;
  color: #dc2626;
  font-size: 13px;
  line-height: 1.6;
}
</style>