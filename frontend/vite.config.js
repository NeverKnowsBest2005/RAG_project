import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// Vite 配置：Vue3 单页应用
export default defineConfig({
  plugins: [vue()],

  // 产物用相对路径，方便把 dist 放到任意子目录/任意静态服务器下访问。
  // 注意：即使用了相对路径，也不能双击 dist/index.html 直接打开 ——
  // 浏览器禁止 file:// 下加载 ES module（CORS 限制），页面会是空白。
  // 想看构建产物请用静态服务器：cd dist && python -m http.server 8080
  base: './',

  server: {
    host: '0.0.0.0',
    port: 5173,
    strictPort: false,
  },
})
