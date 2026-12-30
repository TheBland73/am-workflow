import { defineConfig } from "vite";
import type { Plugin } from "vite";

/** Publish the standalone review page at `/` without touching the product's root HTML entry. */
function serveStandalonePreviewAtRoot(): Plugin {
  return {
    name: "se-shell-preview-index",
    apply: "build",
    enforce: "post",
    generateBundle(_options, bundle) {
      const entry = bundle["preview-shell.html"];
      if (!entry || entry.type !== "asset") return;
      delete bundle["preview-shell.html"];
      entry.fileName = "index.html";
      bundle["index.html"] = entry;
    },
  };
}

/** Dev-only review build for the application shell. Production inputs stay untouched. */
export default defineConfig({
  esbuild: { jsx: "automatic" },
  plugins: [serveStandalonePreviewAtRoot()],
  build: {
    outDir: ".shell-preview-build",
    emptyOutDir: true,
    rollupOptions: { input: "preview-shell.html" },
  },
  preview: {
    host: "127.0.0.1",
    port: 5188,
    strictPort: true,
  },
});
