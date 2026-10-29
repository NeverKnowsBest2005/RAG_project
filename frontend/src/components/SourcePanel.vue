<script setup>
import { ref } from 'vue'

// 引用来源面板。
// 字段名严格跟随 docs/接口规范.md §4.3 的 citation.refs：
//   ref_id / chunk_id / doc_name / chunk_index / score / source_path / start_line / text
// 注意是 snake_case，不是 docName / snippet。
defineProps({
  sources: {
    type: Array,
    default: () => [],
  },
  loading: {
    type: Boolean,
    default: false,
  },
})

const expanded = ref(true)
const toggle = () => {
  expanded.value = !expanded.value
}

/** 引用原文可能很长，列表里只显示前 160 字，点「展开全文」看完整内容。 */
const MAX_PREVIEW = 160
const opened = ref({})
const isOpen = (key) => Boolean(opened.value[key])
const toggleItem = (key) => {
  opened.value = { ...opened.value, [key]: !opened.value[key] }
}
const preview = (text) => {
  const value = String(text ?? '')
  return value.length > MAX_PREVIEW ? `${value.slice(0, MAX_PREVIEW)}…` : value
}

/** 文档名去掉扩展名，好看一点；原名保留在 title 提示里。 */
const docTitle = (name) => String(name ?? '').replace(/\.(md|txt|pdf|docx?)$/i, '')
</script>

<template>
  <div class="source-panel">
    <button class="source-header" type="button" @click="toggle">
      <span class="source-title">
        <span class="source-icon">📎</span>
        引用来源（{{ sources.length }}）
        <span v-if="loading" class="source-loading">检索中</span>
      </span>
      <span class="arrow" :class="{ 'arrow-open': expanded }">▾</span>
    </button>

    <transition name="expand">
      <div v-show="expanded" class="source-list">
        <div v-for="(src, i) in sources" :key="src.chunk_id || i" class="source-item">
          <div class="source-doc">
            <span class="doc-index">{{ src.ref_id ?? i + 1 }}</span>
            <span class="doc-name" :title="src.doc_name">{{ docTitle(src.doc_name) }}</span>
            <span v-if="typeof src.score === 'number'" class="doc-score">
              相关度 {{ (src.score * 100).toFixed(0) }}%
            </span>
          </div>

          <div class="source-snippet">{{ isOpen(src.chunk_id || i) ? src.text : preview(src.text) }}</div>

          <div class="source-meta">
            <button
              v-if="String(src.text ?? '').length > MAX_PREVIEW"
              class="link-btn"
              type="button"
              @click="toggleItem(src.chunk_id || i)"
            >
              {{ isOpen(src.chunk_id || i) ? '收起' : '展开全文' }}
            </button>
            <span v-if="src.start_line" class="meta-line">
              {{ src.doc_name }} 第 {{ src.start_line }} 行起
            </span>
          </div>
        </div>
      </div>
    </transition>
  </div>
</template>

<style scoped>
.source-panel {
  width: 100%;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  background: #fafbfc;
  overflow: hidden;
}

.source-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  padding: 8px 12px;
  background: transparent;
  border: none;
  cursor: pointer;
  font-size: 13px;
  color: var(--color-text-secondary);
  transition: background 0.2s;
}
.source-header:hover {
  background: #edf2f7;
}
.source-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-weight: 500;
}
.source-icon {
  font-size: 14px;
}
.source-loading {
  font-size: 11px;
  color: var(--color-primary);
  background: rgba(66, 133, 244, 0.1);
  border-radius: 3px;
  padding: 1px 5px;
}
.arrow {
  transition: transform 0.25s;
  font-size: 12px;
  color: var(--color-text-muted);
}
.arrow-open {
  transform: rotate(180deg);
}

.source-list {
  padding: 0 12px 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.source-item {
  padding: 8px 10px;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
}
.source-doc {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 4px;
}
.doc-index {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 4px;
  background: var(--color-primary);
  color: #fff;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 600;
  flex-shrink: 0;
}
.doc-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--color-primary-dark);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.doc-score {
  margin-left: auto;
  flex-shrink: 0;
  font-size: 11px;
  color: var(--color-text-muted);
}
.source-snippet {
  font-size: 12px;
  color: var(--color-text-secondary);
  line-height: 1.6;
  border-left: 2px solid var(--color-border);
  padding-left: 8px;
  white-space: pre-wrap;
  word-break: break-word;
}
.source-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 4px;
  padding-left: 10px;
}
.meta-line {
  font-size: 11px;
  color: var(--color-text-muted);
}
.link-btn {
  border: none;
  background: none;
  padding: 0;
  font-size: 11px;
  color: var(--color-primary);
  cursor: pointer;
}
.link-btn:hover {
  text-decoration: underline;
}

/* 展开/折叠过渡 */
.expand-enter-active,
.expand-leave-active {
  transition: all 0.25s ease;
  max-height: 800px;
  overflow: hidden;
}
.expand-enter-from,
.expand-leave-to {
  opacity: 0;
  max-height: 0;
  padding-top: 0;
  padding-bottom: 0;
}
</style>
