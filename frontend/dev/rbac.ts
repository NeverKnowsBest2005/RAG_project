import { createApp } from 'vue'

import RbacPreview from './RbacPreview.vue'

if (import.meta.env.DEV) {
  createApp(RbacPreview).mount('#app')
}