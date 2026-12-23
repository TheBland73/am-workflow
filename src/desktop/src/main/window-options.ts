import type { BrowserWindowConstructorOptions } from 'electron';

export function buildWindowOptions(
  preloadPath: string,
  isDevelopment: boolean,
): BrowserWindowConstructorOptions {
  return {
    width: 1200,
    height: 800,
    minWidth: 880,
    minHeight: 600,
    show: false,
    title: 'SE',
    frame: true,
    titleBarStyle: 'hidden',
    titleBarOverlay: {
      color: '#f3f1eb',
      symbolColor: '#1f1c16',
      height: 40,
    },
    transparent: false,
    autoHideMenuBar: true,
    backgroundColor: '#f4f1ea',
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
