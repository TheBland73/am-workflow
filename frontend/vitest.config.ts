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
  },
});
