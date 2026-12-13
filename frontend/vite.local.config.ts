import path from 'node:path'
import { defineConfig, mergeConfig } from 'vite'
import app from './vite.config.ts'

/**
 * `npm run dev:local`: the app with demo people to choose from, instead of Clerk (ADR 0007).
 * It needs `uv run python -m devtools.try_it` in backend/. The real app never loads this.
 */
export default defineConfig(({ command }) => {
  if (command === 'build') throw new Error('The local sign-in must not be built.')

  const backend = { target: `http://127.0.0.1:${process.env.LOCAL_API_PORT ?? '8010'}` }
  return mergeConfig(app, {
    cacheDir: 'node_modules/.vite-local',
    // Its button would lie over the app, also in the tests.
    devtools: false,
    // Away from .env.local, which holds the settings for the real sign-in.
    envDir: './local-sign-in',
    define: { 'import.meta.env.VITE_CLERK_PUBLISHABLE_KEY': JSON.stringify('local') },
    resolve: {
      alias: [
        {
          find: /^@clerk\/react$/,
          replacement: path.resolve(import.meta.dirname, 'local-sign-in/clerk.tsx'),
        },
      ],
    },
    server: {
      port: Number(process.env.LOCAL_WEB_PORT ?? 5183),
      strictPort: true,
      proxy: {
        '/api': backend,
        '/health': backend,
        '/local-sign-in/people': backend,
        '/local-sign-in/token': backend,
      },
    },
  })
})
