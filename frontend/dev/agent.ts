import { createApp } from 'vue'
import AgentPreview from './AgentPreview.vue'

if (import.meta.env.DEV) {
  createApp(AgentPreview).mount('#app')
}