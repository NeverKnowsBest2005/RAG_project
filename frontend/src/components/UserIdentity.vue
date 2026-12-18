
<script setup lang="ts">
import { computed } from 'vue'

import {
  UserRound,
  ShieldCheck,
  FlaskConical
} from 'lucide-vue-next'

import type { AuthUser } from '../auth/types'

import { getRoleLabel } from '../auth/permissions'

const props = withDefaults(
  defineProps<{
    user?: AuthUser | null
    demoMode?: boolean
    demoUserId?: string
  }>(),
  {
    user: null,
    demoMode: false,
    demoUserId: 'u_demo'
  }
)

const displayName = computed(() => {
  if (props.demoMode) {
    return '演示用户'
  }

  return (
    props.user?.displayName ||
    props.user?.username ||
    '未登录'
  )
})

const username = computed(() => {
  if (props.demoMode) {
    return props.demoUserId
  }

  return props.user?.username || ''
})

const roles = computed(() => {
  if (props.demoMode) return []

  return [...new Set(props.user?.roles || [])]
})

const isAdmin = computed(() =>
  roles.value.includes('admin')
)

function roleClass(role: string) {
  switch (role) {
    case 'admin':
      return 'role-admin'

    case 'kb_admin':
      return 'role-kb-admin'

    case 'editor':
      return 'role-editor'

    case 'employee':
      return 'role-employee'

    case 'user':
      return 'role-user'

    default:
      return 'role-unknown'
  }
}
</script>

<template>
  <div class="user-identity">
    <div
      class="user-avatar"
      :class="{ 'avatar-admin': isAdmin }"
    >
      <FlaskConical
        v-if="demoMode"
        :size="19"
      />

      <ShieldCheck
        v-else-if="isAdmin"
        :size="19"
      />

      <UserRound
        v-else
        :size="19"
      />
    </div>

    <div class="user-info">
      <span class="display-name">
        {{ displayName }}
      </span>

      <span
        v-if="username"
        class="username"
      >
        {{ username }}
      </span>
    </div>

    <div class="role-list">
      <span
        v-if="demoMode"
        class="role-badge role-demo"
      >
        演示模式
      </span>

      <template v-else>
        <span
          v-for="role in roles"
          :key="role"
          class="role-badge"
          :class="roleClass(role)"
        >
          {{ getRoleLabel(role) }}
        </span>

        <span
          v-if="roles.length === 0"
          class="role-badge role-unknown"
        >
          无角色
        </span>
      </template>
    </div>
  </div>
</template>

<style scoped>
.user-identity {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  background: #ffffff;
  min-width: 0;
}

.user-avatar {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  flex-shrink: 0;
  border-radius: 50%;
  color: #2563eb;
  background: #eff6ff;
}

.avatar-admin {
  color: #7c3aed;
  background: #f3e8ff;
}

.user-info {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.display-name {
  font-size: 13px;
  font-weight: 600;
  color: #1e293b;
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.username {
  font-size: 11px;
  color: #64748b;
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.role-list {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  max-width: 180px;
}

.role-badge {
  display: inline-flex;
  align-items: center;
  padding: 4px 8px;
  border-radius: 6px;
  font-size: 11px;
  font-weight: 500;
  white-space: nowrap;
}

.role-admin {
  color: #7c3aed;
  background: #f3e8ff;
}

.role-kb-admin {
  color: #b45309;
  background: #fef3c7;
}

.role-editor {
  color: #1d4ed8;
  background: #dbeafe;
}

.role-employee {
  color: #334155;
  background: #e2e8f0;
}

.role-user {
  color: #0f766e;
  background: #ccfbf1;
}

.role-demo,
.role-unknown {
  color: #64748b;
  background: #f1f5f9;
}

@media (max-width: 600px) {
  .user-identity {
    padding: 5px 8px;
    gap: 6px;
  }

  .username {
    display: none;
  }

  .user-avatar {
    width: 30px;
    height: 30px;
  }

  .display-name {
    max-width: 80px;
  }
}
</style>