import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end smoke tests. They need a running backend and frontend:
 *   backend:  uvicorn app.main:create_app --factory --port 8900   (from backend/)
 *   frontend: npm run dev                                          (proxies /api to 8900)
 * or a single backend that serves the built frontend (set E2E_BASE_URL to it).
 * E2E_BROWSER_CHANNEL=msedge (or chrome) uses an installed browser instead of a downloaded one.
 */
const channel = process.env.E2E_BROWSER_CHANNEL;

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  retries: 0,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://127.0.0.1:5173",
    trace: "off",
    ...(channel ? { channel } : {}),
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 }, ...(channel ? { channel } : {}) } },
    { name: "mobile", use: { ...devices["Pixel 7"], ...(channel ? { channel } : {}) } },
  ],
});
