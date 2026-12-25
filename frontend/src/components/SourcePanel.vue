<script setup>
import { ref } from 'vue'

// 引用来源折叠/展开面板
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

const emit = defineEmits(['open-citation'])

function openCitation(source) {
  emit('open-citation', source)
}

const expanded = ref(false)
const toggle = () => {
  expanded.value = !expanded.value
}
</script>

<template>
  <div class="source-panel">
    <!-- 折叠头部 -->
    <button class="source-header" :aria-expanded="expanded" @click="toggle" type="button">
      <span class="source-title">
        <span class="source-icon">📎</span>
        引用来源（{{ sources.length }}）
      </span>
      <span class="arrow" :class="{ 'arrow-open': expanded }">▾</span>
    </button>

    <!-- 展开内容 -->
    <transition name="expand">
      <div v-show="expanded" class="source-list">
        <button
          v-for="(src, i) in sources"
          :key="i"
          type="button"
          class="source-item"
          :disabled="loading"
          @click="openCitation(src)"
        >
          <div class="source-doc">
            <span class="doc-index">{{ i + 1 }}</span>
            <span class="doc-name">
              {{ src.docName || src.doc_name || '未知来源' }}
            </span>
          </div>
        </button>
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
  display: block;
  width: 100%;
  padding: 8px 10px;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);

  text-align: left;
  font: inherit;
  cursor: pointer;
  transition: all 0.2s ease;
}

.source-item:hover:not(:disabled) {
  border-color: var(--color-primary);
  background: #f0f7ff;
}

.source-item:focus-visible {
  outline: 2px solid var(--color-primary);
  outline-offset: 2px;
}

.source-item:disabled {
  cursor: not-allowed;
  opacity: 0.6;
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
}
.doc-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--color-primary-dark);
}
.source-snippet {
  font-size: 12px;
  color: var(--color-text-secondary);
  line-height: 1.6;
  border-left: 2px solid var(--color-border);
  padding-left: 8px;
}

/* 展开/折叠过渡 */
.expand-enter-active,
.expand-leave-active {
  transition: all 0.25s ease;
  max-height: 500px;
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
