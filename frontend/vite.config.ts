import { fileURLToPath } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { loadEnv } from 'vite'
import { defineConfig } from 'vitest/config'

const envDir = fileURLToPath(new URL('../', import.meta.url))

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, envDir, 'JUDGE_DEV_')
  const proxy = {
    '/api': {
      target: env.JUDGE_DEV_API_TARGET || 'http://127.0.0.1:8000',
      changeOrigin: true,
      xfwd: true,
    },
  }

  return {
    envDir,
    plugins: [react(), tailwindcss()],
    server: {
      // Bind to loopback by default. Binding to a public interface would let
      // other machines reach the API through this proxy; the backend then
      // sees X-Forwarded-For (xfwd) and refuses non-local clients unless they
      // present the execution token.
      host: env.JUDGE_DEV_HOST || '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy,
    },
    preview: {
      host: env.JUDGE_DEV_HOST || '127.0.0.1',
      port: 4173,
      strictPort: true,
      proxy,
    },
    build: {
      // The Demo Mode fixtures chunk (~2.7 MB, ~300 kB gzipped) is loaded
      // only when Demo Mode is selected; every other chunk is far smaller.
      chunkSizeWarningLimit: 3000,
    },
    test: {
      environment: 'jsdom',
      setupFiles: ['./src/test/setup.ts'],
      include: ['src/**/*.test.{ts,tsx}'],
      restoreMocks: true,
    },
  }
})
