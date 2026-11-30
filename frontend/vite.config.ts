import { readFileSync } from "node:fs";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

/* 版本只在 package.json 里写一次，构建期注入。界面右下角的角标读它，
   这样「界面显示的版本」与「产物对应的版本」不会再各写一份。 */
const pkg = JSON.parse(readFileSync(new URL("./package.json", import.meta.url), "utf8")) as {
  version?: string;
};

export default defineConfig({
  plugins: [react()],
  define: {
    __APP_VERSION__: JSON.stringify(pkg.version ?? "0.0.0"),
    __APP_BUILT_AT__: JSON.stringify(new Date().toISOString()),
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    watch: {
      ignored: [
        "**/.tmp/**",
        "**/*.tmpdir/**",
        "**/.*.tmpdir/**",
        "**/node_modules/**",
        "**/dist/**",
      ],
    },
    proxy: {
      "/api": {
        target: process.env.AM_API_TARGET || "http://127.0.0.1:8099",
        changeOrigin: true,
      },
    },
  },
  build: { outDir: "dist" },
});
