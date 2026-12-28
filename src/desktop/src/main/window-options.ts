import type { BrowserWindowConstructorOptions } from 'electron';
import { TITLEBAR_OVERLAY_COLORS } from '@shared/desktop-contract';

export function buildWindowOptions(
  preloadPath: string,
  isDevelopment: boolean,
  iconPath: string,
): BrowserWindowConstructorOptions {
  return {
    width: 1200,
    height: 800,
    minWidth: 880,
    minHeight: 600,
    show: false,
    title: 'SE',
    icon: iconPath,
    frame: true,
    titleBarStyle: 'hidden',
    titleBarOverlay: {
      ...TITLEBAR_OVERLAY_COLORS.light,
      height: 40,
    },
    transparent: false,
    autoHideMenuBar: true,
    backgroundColor: '#f5f5f7',
    webPreferences: {
      preload: preloadPath,
      contextIsolation: true,
      sandbox: true,
      nodeIntegration: false,
      nodeIntegrationInWorker: false,
      nodeIntegrationInSubFrames: false,
      webSecurity: true,
      allowRunningInsecureContent: false,
      webviewTag: false,
      experimentalFeatures: false,
      navigateOnDragDrop: false,
      spellcheck: false,
      devTools: isDevelopment,
    },
  };
}
