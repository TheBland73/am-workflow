import { defineConfig } from "@playwright/test";

/* 前端 e2e：真浏览器跑真实应用（Vite dev server），后端接口由用例内的固定夹具拦截。
   不下载浏览器，默认复用系统 Chrome（CI 的 ubuntu-latest 自带），
   需要换浏览器时设 `PW_CHANNEL=chromium|msedge`。 */
const PORT = Number(process.env.AM_E2E_PORT || 5199);

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["github"]] : "list",
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    channel: process.env.PW_CHANNEL || "chrome",
    viewport: { width: 1440, height: 900 },
    trace: "retain-on-failure",
  },
  webServer: {
    command: `npm run dev -- --port ${PORT} --strictPort`,
    url: `http://127.0.0.1:${PORT}`,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
