/// <reference types="vite/client" />

import type { DesktopBridge } from '@shared/desktop-contract';

declare global {
  interface Window {
    readonly seDesktop?: DesktopBridge;
  }
}

export {};
