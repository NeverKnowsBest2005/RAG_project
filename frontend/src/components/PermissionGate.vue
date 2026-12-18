
<script setup lang="ts">
import { computed } from 'vue'

import {
  permissionManager
} from '../auth/permissions'

import type {
  Permission,
  PermissionManager
} from '../auth/permissions'

const props = defineProps<{
  permission: Permission
  manager?: PermissionManager
}>()

const allowed = computed(() => {
  const manager =
    props.manager || permissionManager

  return manager.hasPermission(
    props.permission
  )
})
</script>

<template>
  <slot v-if="allowed" />

  <slot
    v-else
    name="fallback"
  />
</template>