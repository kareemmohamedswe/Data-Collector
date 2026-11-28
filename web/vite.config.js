import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// The UI on :3000; the API (FastAPI, server/app.py) on :3001 behind /api.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 3000,
    strictPort: true,
    proxy: { '/api': 'http://127.0.0.1:3001' },
  },
})
