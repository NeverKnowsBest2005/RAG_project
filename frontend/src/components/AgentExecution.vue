
<script setup lang="ts">
import { ref, computed } from 'vue'

import {
  Activity,
  Zap,
  Wrench,
  ChevronDown,
  ChevronUp,
  LoaderCircle,
  CheckCircle2,
  AlertCircle,
  Ban,
  Clock3
} from 'lucide-vue-next'

import SkillBadge from './SkillBadge.vue'

import type {
  SkillExecutionRecord,
  AgentToolRecord
} from '../agent/types'

const props = withDefaults(
  defineProps<{
    skills?: SkillExecutionRecord[]
    tools?: AgentToolRecord[]
    showSkills?: boolean
    showTools?: boolean
    defaultExpanded?: boolean
  }>(),
  {
    skills: () => [],
    tools: () => [],
    showSkills: true,
    showTools: true,
    defaultExpanded: true
  }
)

const expanded = ref(props.defaultExpanded)

const visibleSkills = computed(() =>
  props.showSkills ? props.skills : []
)

const visibleTools = computed(() =>
  props.showTools ? props.tools : []
)

const total = computed(() =>
  visibleSkills.value.length +
  visibleTools.value.length
)

const runningCount = computed(() =>
  visibleSkills.value.filter(
    item =>
      item.status === 'loading' ||
      item.status === 'running'
  ).length +
  visibleTools.value.filter(
    item => item.status === 'running'
  ).length
)

const failedCount = computed(() =>
  visibleSkills.value.filter(
    item => item.status === 'failed'
  ).length +
  visibleTools.value.filter(
    item => item.status === 'failed'
  ).length
)

const summary = computed(() => {
  const parts = [`${total.value} 条记录`]

  if (runningCount.value) {
    parts.push(`${runningCount.value} 项处理中`)
  }

  if (failedCount.value) {
    parts.push(`${failedCount.value} 项失败`)
  }

  return parts.join(' · ')
})

const toolStatusConfig = {
  running: {
    label: '执行中',
    icon: LoaderCircle
  },
  success: {
    label: '成功',
    icon: CheckCircle2
  },
  failed: {
    label: '失败',
    icon: AlertCircle
  },
  cancelled: {
    label: '已取消',
    icon: Ban
  },
  unknown: {
    label: '结果未确认',
    icon: AlertCircle
  }
}

function validMetric(value?: number): boolean {
  return (
    typeof value === 'number' &&
    Number.isFinite(value) &&
    value >= 0
  )
}
</script>

<template>
  <section
    v-if="total > 0"
    class="execution-panel"
  >
    <button
      type="button"
      class="execution-header"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      <div class="header-icon">
        <Activity :size="18" />
      </div>

      <div class="header-copy">
        <strong>Agent 执行过程</strong>
        <span>{{ summary }}</span>
      </div>

      <ChevronUp
        v-if="expanded"
        :size="17"
      />

      <ChevronDown
        v-else
        :size="17"
      />
    </button>

    <div
      v-if="expanded"
      class="execution-content"
    >
      <section
        v-if="visibleSkills.length"
        class="execution-section"
      >
        <h4>
          <Zap :size="15" class="skill-icon" />
          SKILL 技能执行
        </h4>

        <div
          v-for="skill in visibleSkills"
          :key="skill.executionId"
          class="skill-row"
        >
          <SkillBadge
            :name="skill.skillName"
            :status="skill.status"
            :description="skill.message"
          />

          <p v-if="skill.message">
            {{ skill.message }}
          </p>

          <span
            v-if="validMetric(skill.latencyMs)"
            class="metric"
          >
            <Clock3 :size="12" />
            {{ skill.latencyMs }} ms
          </span>
        </div>
      </section>

      <section
        v-if="visibleTools.length"
        class="execution-section"
      >
        <h4>
          <Wrench :size="15" />
          工具调用记录
        </h4>

        <div class="tool-list">
          <div
            v-for="tool in visibleTools"
            :key="tool.callId"
            class="tool-row"
          >
            <div
              class="tool-icon"
              :class="`tool-${tool.status}`"
            >
              <component
                :is="toolStatusConfig[tool.status].icon"
                :size="17"
                :class="{
                  spinning: tool.status === 'running'
                }"
              />
            </div>

            <div class="tool-content">
              <div class="tool-heading">
                <code>{{ tool.tool }}</code>

                <span
                  class="tool-label"
                  :class="`tool-${tool.status}`"
                >
                  {{ toolStatusConfig[tool.status].label }}
                </span>
              </div>

              <div class="tool-metrics">
                <span v-if="validMetric(tool.hitCount)">
                  命中 {{ tool.hitCount }} 条
                </span>

                <span v-if="validMetric(tool.latencyMs)">
                  <Clock3 :size="12" />
                  {{ tool.latencyMs }} ms
                </span>
              </div>

              <p v-if="tool.message">
                {{ tool.message }}
              </p>
            </div>
          </div>
        </div>
      </section>
    </div>
  </section>
</template>

<style scoped>
.execution-panel {
  margin: 10px 0;
  overflow: hidden;
  border: 1px solid #e2e8f0;
  border-radius: 11px;
  background: #f8fafc;
  color: #334155;
}

.execution-header {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 12px;
  border: none;
  background: transparent;
  color: inherit;
  text-align: left;
  cursor: pointer;
  font: inherit;
}

.execution-header:hover {
  background: #f1f5f9;
}

.execution-header:focus-visible {
  outline: 2px solid #2563eb;
  outline-offset: -2px;
}

.header-icon {
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  border-radius: 9px;
  color: #2563eb;
  background: #dbeafe;
  flex-shrink: 0;
}

.header-copy {
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex: 1;
  min-width: 0;
}

.header-copy strong {
  font-size: 13px;
}

.header-copy span {
  font-size: 11px;
  color: #64748b;
}

.execution-content {
  padding: 12px;
  border-top: 1px solid #e2e8f0;
}

.execution-section + .execution-section {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px solid #e2e8f0;
}

.execution-section h4 {
  display: flex;
  align-items: center;
  gap: 7px;
  margin: 0 0 12px;
  font-size: 12px;
  font-weight: 650;
}

.skill-icon {
  color: #d97706;
}

.skill-row {
  margin-bottom: 10px;
}

.skill-row p,
.tool-content p {
  margin: 6px 0;
  font-size: 12px;
  color: #64748b;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.metric {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 6px;
  font-size: 11px;
  color: #64748b;
}

.tool-list {
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.tool-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #ffffff;
}

.tool-icon {
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  border-radius: 8px;
  background: #f1f5f9;
  flex-shrink: 0;
}

.tool-content {
  flex: 1;
  min-width: 0;
}

.tool-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.tool-heading code {
  color: #334155;
  font-size: 12px;
  overflow-wrap: anywhere;
}

.tool-label {
  font-size: 11px;
  font-weight: 600;
}

.tool-running {
  color: #2563eb;
}

.tool-success {
  color: #15803d;
}

.tool-failed {
  color: #b91c1c;
}

.tool-cancelled {
  color: #64748b;
}

.tool-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 6px;
  color: #64748b;
  font-size: 11px;
}

.tool-metrics span {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.spinning {
  animation: execution-spin 1s linear infinite;
}

@keyframes execution-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .spinning {
    animation: none;
  }
}

.tool-unknown {
  color: #b45309;
}
</style>