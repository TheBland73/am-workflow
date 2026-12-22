import { mkdirSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { app, BrowserWindow, ipcMain, Menu } from 'electron';
import {
  DESKTOP_APP_INFO_CHANNEL,
  type DesktopAppInfo,
  type DesktopRuntimeMode,
} from '@shared/desktop-contract';
import { createDesktopAppInfo } from './app-info';
import {
  createNavigationPolicy,
  normalizeEntryUrl,
} from './navigation-policy';
import { installWindowSecurity } from './window-security';
import { buildWindowOptions } from './window-options';

let mainWindow: BrowserWindow | null = null;
let disposeWindowSecurity: (() => void) | null = null;
let ipcRegistered = false;

function runtimeMode(): DesktopRuntimeMode {
  return process.env.NODE_ENV_ELECTRON_VITE === 'development'
    ? 'development'
    : 'production';
}

function configureIsolatedUserData(): void {
  const override = process.env.SE_DESKTOP_USER_DATA_DIR;
  if (override === undefined || override.trim() === '') {
    return;
  }
  const userDataPath = resolve(override);
  mkdirSync(userDataPath, { recursive: true });
  app.setPath('userData', userDataPath);
}

function registerAppInfoHandler(): void {
  if (ipcRegistered) {
    return;
  }
  ipcMain.handle(DESKTOP_APP_INFO_CHANNEL, (event): DesktopAppInfo => {
    if (mainWindow === null || event.sender !== mainWindow.webContents) {
      throw new Error('Desktop app-info request came from an unexpected sender.');
    }
    return createDesktopAppInfo({
      name: app.getName(),
      version: app.getVersion(),
      platform: process.platform,
    });
  });
  ipcRegistered = true;
}

function disposeSecurity(): void {
  if (disposeWindowSecurity !== null) {
    disposeWindowSecurity();
    disposeWindowSecurity = null;
  }
}

function restoreMainWindow(): void {
  const window = mainWindow;
  if (window === null || window.isDestroyed()) {
    return;
  }
  if (window.isMinimized()) {
    window.restore();
  }
  if (!window.isVisible()) {
    window.show();
  }
  window.focus();
}

async function createMainWindow(): Promise<void> {
  const mode = runtimeMode();
  const entryUrl = normalizeEntryUrl(
    mode,
    mode === 'development'
      ? process.env.ELECTRON_RENDERER_URL
      : join(__dirname, '../renderer/index.html'),
  );
  const policy = createNavigationPolicy(mode, entryUrl);
  const preloadPath = join(__dirname, '../preload/index.js');
  const window = new BrowserWindow(buildWindowOptions(preloadPath, mode === 'development'));
  mainWindow = window;
  disposeWindowSecurity = installWindowSecurity(window.webContents, policy);

  window.once('ready-to-show', () => {
    if (!window.isDestroyed()) {
      window.show();
    }
  });
  window.on('closed', () => {
    disposeSecurity();
    if (mainWindow === window) {
      mainWindow = null;
    }
  });

  try {
    await window.loadURL(policy.entryUrl);
  } catch (error) {
    if (!window.isDestroyed()) {
      window.destroy();
    }
    disposeSecurity();
    if (mainWindow === window) {
      mainWindow = null;
    }
    throw error;
  }
}

async function startApplication(): Promise<void> {
  await app.whenReady();
  Menu.setApplicationMenu(null);
  registerAppInfoHandler();
  await createMainWindow();
}

configureIsolatedUserData();
const hasSingleInstanceLock = app.requestSingleInstanceLock();

if (!hasSingleInstanceLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    restoreMainWindow();
  });
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      void createMainWindow().catch((error: unknown) => {
        console.error('SE desktop failed to recreate its main window.', error);
        app.exit(1);
      });
    }
  });
  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') {
      app.quit();
    }
  });
  app.on('will-quit', () => {
    disposeSecurity();
    if (ipcRegistered) {
      ipcMain.removeHandler(DESKTOP_APP_INFO_CHANNEL);
      ipcRegistered = false;
    }
  });
  void startApplication().catch((error: unknown) => {
    console.error('SE desktop failed to start.', error);
    app.exit(1);
  });
}
