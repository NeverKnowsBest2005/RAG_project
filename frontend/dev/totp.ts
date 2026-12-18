import { createApp } from 'vue'
import TotpPreview from './TotpPreview.vue'

if (import.meta.env.DEV) {
  createApp(TotpPreview).mount('#app')
}