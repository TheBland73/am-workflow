import { defineConfig } from "vite";

/** Review-only build. The production `vite.config.ts` stays untouched. */
export default defineConfig({
  esbuild: { jsx: "automatic" },
  build: {
    outDir: ".preview-build",
    emptyOutDir: true,
    rollupOptions: { input: "preview.html" },
  },
  preview: {
    host: "127.0.0.1",
    port: 5187,
    strictPort: true,
  },
});
