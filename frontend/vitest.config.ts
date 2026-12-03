import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

/* 前端单测的独立配置：不读 `vite.config.ts`（那份带 dev 代理与构建产物设置，
   与测试无关），只保留 JSX 转换和两个构建期注入常量——组件里读了它们，
   不 define 会在 import 时就报错。 */
export default defineConfig({
  plugins: [react()],
  define: {
    __APP_VERSION__: JSON.stringify("0.0.0-test"),
    __APP_BUILT_AT__: JSON.stringify("2026-01-01T00:00:00.000Z"),
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.spec.{ts,tsx}"],
    css: false,
    restoreMocks: true,
    coverage: {
      provider: "v8",
      include: ["src/**/*.{ts,tsx}"],
      /* 显式写 exclude 会覆盖 vitest 的默认值，所以 spec 自己与 d.ts 要一并列上，
         否则测试文件按「被执行过」计入覆盖率，数字虚高。 */
      exclude: ["src/api/types/**", "src/test/**", "**/*.spec.{ts,tsx}", "**/*.d.ts"],
      reporter: ["text", "html"],
      reportsDirectory: "./coverage",
      /* 首跑（90 例）实测：lines 13.62 / functions 22.37。
         逐个删 spec 复测，最差会把数字拖到 lines 13.59 / functions 22.14
         （`src/test/mocks.spec.tsx` 除外：它测的 `src/test/` 本身在 exclude 里，
         删它对覆盖率不可见）。所以阈值不取「首跑 − 2」——那会放过删测
         （13.62 − 2 = 11.62 < 13.59）——而是贴着实测值定地板：任何一处删测都越线。 */
      thresholds: { lines: 13.6, functions: 22.2 },
    },
  },
});
