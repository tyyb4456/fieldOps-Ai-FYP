import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// https://vite.dev/config/
export default defineConfig({
  devtools: {
    // Remove this `apply` property to enable devtools for build as well
    apply: 'serve',
  },
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      '@': path.resolve(import.meta.dirname, './src'),
    },
  },
  server: {
    port: 5173,
    // Dev proxy: the browser calls /api on the Vite origin, Vite forwards to FastAPI.
    proxy: Object.fromEntries(
      ['/api', '/health'].map((prefix) => [
        prefix,
        {
          target: process.env.VITE_DEV_API_PROXY_TARGET ?? 'http://localhost:8000',
          changeOrigin: true,
        },
      ]),
    ),
  },
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    css: false,
    // More than one wait inside a test (src/test/setup.ts), also on a busy machine.
    testTimeout: 20_000,
    include: ['src/**/*.{test,spec}.{ts,tsx}'],
  },
})
