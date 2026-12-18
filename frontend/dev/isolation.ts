import { createApp } from 'vue'

import IsolationPreview from './IsolationPreview.vue'

if (import.meta.env.DEV) {
  createApp(IsolationPreview).mount('#app')
}