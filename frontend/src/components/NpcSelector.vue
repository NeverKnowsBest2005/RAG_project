
<script setup lang="ts">
import { computed } from 'vue'

import {
  Bot,
  Headset,
  BookOpen,
  ClipboardList,
  CheckCircle2,
  Circle,
  Zap,
  LockKeyhole
} from 'lucide-vue-next'

import type {
  NpcDefinition,
  NpcIcon
} from '../agent/types'

const props = withDefaults(
  defineProps<{
    npcs: NpcDefinition[]
    modelValue: string
    disabled?: boolean
    showSkills?: boolean
  }>(),
  {
    disabled: false,
    showSkills: true
  }
)

const emit = defineEmits<{
  'update:modelValue': [npcId: string]
}>()

const icons = {
  bot: Bot,
  headset: Headset,
  book: BookOpen,
  ticket: ClipboardList
}

function getIcon(icon: NpcIcon) {
  return icons[icon] || Bot
}

const selectedNpc = computed(() =>
  props.npcs.find(
    npc => npc.id === props.modelValue && npc.enabled
  ) || null
)

function selectNpc(npc: NpcDefinition) {
  if (props.disabled || !npc.enabled) return

  if (npc.id === props.modelValue) return

  emit('update:modelValue', npc.id)
}
</script>

<template>
  <section class="npc-panel">

    <header class="panel-header">
      <div class="header-icon">
        <Bot :size="22" />
      </div>

      <div class="header-copy">
        <h3>NPC 智能助手</h3>
        <p>选择适合当前任务的智能角色</p>
      </div>

      <span class="npc-count">
        {{ npcs.length }} 个角色
      </span>
    </header>

    <div v-if="disabled" class="lock-notice">
      <LockKeyhole :size="14" />
      当前角色选择已锁定
    </div>

    <div v-if="!npcs.length" class="empty-state">
      <Bot :size="28" />
      <p>暂无可用 NPC 角色</p>
    </div>

    <div
      v-else
      class="npc-grid"
      role="group"
      aria-label="选择 NPC 角色"
    >
      <button
        v-for="npc in npcs"
        :key="npc.id"
        type="button"
        class="npc-card"
        :class="{
          selected: modelValue === npc.id && npc.enabled,
          unavailable: !npc.enabled
        }"
        :disabled="disabled || !npc.enabled"
        :aria-pressed="modelValue === npc.id && npc.enabled"
        @click="selectNpc(npc)"
      >
        <div class="card-top">
          <div
            class="npc-icon"
            :class="`icon-${npc.icon}`"
          >
            <component
              :is="getIcon(npc.icon)"
              :size="21"
            />
          </div>

          <CheckCircle2
            v-if="modelValue === npc.id && npc.enabled"
            :size="18"
            class="selected-icon"
          />

          <Circle
            v-else
            :size="18"
            class="unselected-icon"
          />
        </div>

        <strong>{{ npc.name }}</strong>

        <span class="npc-title">
          {{ npc.title }}
        </span>

        <span
          v-if="!npc.enabled"
          class="unavailable-label"
        >
          暂不可用
        </span>
      </button>
    </div>

    <div v-if="selectedNpc" class="npc-profile">
      <div
        class="profile-icon"
        :class="`icon-${selectedNpc.icon}`"
      >
        <component
          :is="getIcon(selectedNpc.icon)"
          :size="26"
        />
      </div>

      <div class="profile-content">
        <div class="profile-heading">
          <strong>{{ selectedNpc.name }}</strong>

          <span class="active-label">
            当前选择
          </span>
        </div>

        <p>{{ selectedNpc.description }}</p>

        <div
          v-if="showSkills && selectedNpc.skills.length"
          class="skill-list"
        >
          <span
            v-for="skill in selectedNpc.skills"
            :key="skill.id"
            class="skill-tag"
            :title="skill.description"
          >
            <Zap :size="12" />
            {{ skill.name }}
          </span>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.npc-panel {
  padding: 18px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 14px;
  color: #1e293b;
}

.panel-header {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}

.header-icon {
  display: grid;
  place-items: center;
  width: 42px;
  height: 42px;
  border-radius: 12px;
  background: #eff6ff;
  color: #2563eb;
  flex-shrink: 0;
}

.header-copy {
  flex: 1;
  min-width: 0;
}

.header-copy h3 {
  margin: 0 0 4px;
  font-size: 15px;
  font-weight: 650;
}

.header-copy p {
  margin: 0;
  font-size: 12px;
  color: #64748b;
}

.npc-count {
  color: #64748b;
  font-size: 12px;
  white-space: nowrap;
}

.npc-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.npc-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  padding: 12px;
  text-align: left;
  font: inherit;
  color: inherit;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  cursor: pointer;
  transition:
    background 0.18s,
    border-color 0.18s,
    box-shadow 0.18s;
}

.npc-card:not(:disabled):hover {
  border-color: #93c5fd;
  background: #f8faff;
}

.npc-card:focus-visible {
  outline: 2px solid #2563eb;
  outline-offset: 3px;
}

.npc-card.selected {
  border-color: #2563eb;
  background: #eff6ff;
  box-shadow: inset 0 0 0 1px #2563eb;
}

.npc-card:disabled {
  cursor: not-allowed;
}

.npc-card.unavailable {
  opacity: 0.55;
}

.card-top {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.npc-icon,
.profile-icon {
  display: grid;
  place-items: center;
  border-radius: 10px;
  flex-shrink: 0;
}

.npc-icon {
  width: 38px;
  height: 38px;
}

.profile-icon {
  width: 48px;
  height: 48px;
}

.icon-bot {
  color: #2563eb;
  background: #dbeafe;
}

.icon-headset {
  color: #0f766e;
  background: #ccfbf1;
}

.icon-book {
  color: #7c3aed;
  background: #ede9fe;
}

.icon-ticket {
  color: #b45309;
  background: #fef3c7;
}

.selected-icon {
  color: #2563eb;
}

.unselected-icon {
  color: #cbd5e1;
}

.npc-card strong {
  font-size: 13px;
  font-weight: 650;
}

.npc-title {
  color: #64748b;
  font-size: 11px;
  line-height: 1.5;
}

.unavailable-label {
  color: #b45309;
  font-size: 11px;
}

.npc-profile {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  margin-top: 16px;
  padding: 14px;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  border-radius: 10px;
}

.profile-content {
  flex: 1;
  min-width: 0;
}

.profile-heading {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.profile-heading strong {
  font-size: 14px;
}

.active-label {
  padding: 3px 7px;
  border-radius: 5px;
  background: #dbeafe;
  color: #1d4ed8;
  font-size: 10px;
}

.profile-content p {
  margin: 7px 0;
  font-size: 12px;
  line-height: 1.7;
  color: #64748b;
}

.skill-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}

.skill-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 8px;
  border: 1px solid #dbeafe;
  border-radius: 6px;
  color: #2563eb;
  background: #ffffff;
  font-size: 11px;
}

.skill-tag svg {
  color: #d97706;
}

.lock-notice {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 12px;
  color: #92400e;
  font-size: 12px;
}

.empty-state {
  padding: 24px;
  text-align: center;
  color: #94a3b8;
}

.empty-state p {
  font-size: 13px;
}

@media (max-width: 850px) {
  .npc-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 400px) {
  .npc-grid {
    grid-template-columns: 1fr;
  }

  .npc-count {
    display: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  .npc-card {
    transition: none;
  }
}
</style>