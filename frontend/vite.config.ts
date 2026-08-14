import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      // 可选兜底：把 /api 前缀代理到 Python 服务并去掉 /api，
      // 前端可用相对路径 /api/state；也可继续用绝对 VITE_API_BASE（env 方式）。
      '/api': {
        target: 'http://localhost:8080',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
})
