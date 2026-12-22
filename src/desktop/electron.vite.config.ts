import { resolve } from 'node:path';
import { defineConfig } from 'electron-vite';
import type { Plugin } from 'vite';
import {
  buildContentSecurityPolicy,
  type DesktopRuntimeMode,
} from '../shared/desktop-contract';

const sharedAlias = {
  '@shared': resolve(__dirname, '../shared'),
};

function contentSecurityPolicyPlugin(mode: DesktopRuntimeMode): Plugin {
  return {
    name: 'se-desktop-content-security-policy',
    transformIndexHtml: {
      order: 'pre',
      handler(html) {
        const marker = '__SE_DESKTOP_CSP__';
        if (!html.includes(marker)) {
          throw new Error('Desktop renderer HTML is missing the CSP placeholder.');
        }
        return html.replace(marker, buildContentSecurityPolicy(mode));
      },
    },
  };
}

export default defineConfig(({ command }) => {
  const mode: DesktopRuntimeMode =
    command === 'serve' ? 'development' : 'production';
  return {
    main: {
      resolve: { alias: sharedAlias },
      build: {
        outDir: resolve(__dirname, 'out/main'),
        emptyOutDir: true,
      },
    },
    preload: {
      resolve: { alias: sharedAlias },
      build: {
        outDir: resolve(__dirname, 'out/preload'),
        emptyOutDir: true,
      },
    },
    renderer: {
      root: resolve(__dirname, 'src/renderer'),
      resolve: { alias: sharedAlias },
      server: {
        host: '127.0.0.1',
        port: 5173,
        strictPort: true,
      },
      plugins: [contentSecurityPolicyPlugin(mode)],
      build: {
        outDir: resolve(__dirname, 'out/renderer'),
        emptyOutDir: true,
      },
    },
  };
});
