import { createApp } from 'vue'
import AuthPreview from './AuthPreview.vue'

if (import.meta.env.DEV) {
  createApp(AuthPreview).mount('#app')
}