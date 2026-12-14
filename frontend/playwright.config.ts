import { defineConfig, devices } from '@playwright/test'

/**
 * The real app and the real backend with an empty database of their own (`fieldops_e2e`).
 * People sign in locally, so nothing contacts Clerk. Needs `docker compose up -d`.
 */
const API_PORT = 8020
const WEB_PORT = 5193

export default defineConfig({
  testDir: './e2e',
  forbidOnly: Boolean(process.env.CI),
  // The tests share one database and one demo organization.
  workers: 1,
  // One test follows a complaint from the report to the end.
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['github'], ['html', { open: 'never' }]] : 'list',
  use: { baseURL: `http://localhost:${WEB_PORT}`, trace: 'retain-on-failure' },
  projects: [
    { name: 'phone', use: { ...devices['Pixel 7'] } },
    { name: 'desktop', use: { ...devices['Desktop Chrome'] } },
  ],
  webServer: [
    {
      command: `uv run python -m devtools.try_it --fresh --port ${API_PORT}`,
      cwd: '../backend',
      url: `http://127.0.0.1:${API_PORT}/health/live`,
      timeout: 120_000,
    },
    {
      command: 'npm run dev:local',
      env: { LOCAL_API_PORT: String(API_PORT), LOCAL_WEB_PORT: String(WEB_PORT) },
      url: `http://localhost:${WEB_PORT}`,
    },
  ],
})
