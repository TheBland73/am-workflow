import { mkdirSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { app, BrowserWindow, dialog, ipcMain, Menu } from 'electron';
import {
  DESKTOP_APP_INFO_CHANNEL,
  DESKTOP_PICK_FOLDER_CHANNEL,
  type DesktopAppInfo,
  type DesktopRuntimeMode,
} from '@shared/desktop-contract';
import {
  createAppService,
  type AppServiceAddress,
  type AppServiceInstance,
} from '../../../ui/server/app-service.ts';
import { createDesktopAppInfo } from './app-info';
import {
  createControlledNavigationPolicy,
} from './navigation-policy';
import { installWindowSecurity } from './window-security';
import { buildWindowOptions } from './window-options';
import { resolveDesktopRuntimePaths } from './runtime-paths';

let mainWindow: BrowserWindow | null = null;
let disposeWindowSecurity: (() => void) | null = null;
let ipcRegistered = false;
let appService: AppServiceInstance | null = null;
let appServiceAddress: AppServiceAddress | null = null;
let startingService: Promise<AppServiceAddress> | null = null;
let serviceEpoch = 0;
let windowCreation: Promise<void> | null = null;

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
  ipcMain.handle(DESKTOP_PICK_FOLDER_CHANNEL, async (event): Promise<string | null> => {
    const window = mainWindow;
    if (window === null || window.isDestroyed() || event.sender !== window.webContents) {
      throw new Error('Desktop folder-picker request came from an unexpected sender.');
    }
    // The renderer supplies no arguments; only the native dialog chooses paths.
    const result = await dialog.showOpenDialog(window, {
      title: '选择项目文件夹',
      properties: ['openDirectory'],
    });
    const picked = result.canceled ? undefined : result.filePaths[0];
    return picked === undefined || picked.trim() === '' ? null : resolve(picked);
  });
  ipcRegistered = true;
}

function ensureAppService(): Promise<AppServiceAddress> {
  if (appService !== null && appServiceAddress !== null) return Promise.resolve(appServiceAddress);
  if (startingService !== null) return startingService;
  const { runsDir, assetsDir } = resolveDesktopRuntimePaths(__dirname, process.env.SE_DESKTOP_RUNS_DIR);
  const instance = createAppService({
    appInfo: {
      name: app.getName(),
      version: app.getVersion(),
      platform: process.platform === 'win32' || process.platform === 'darwin' || process.platform === 'linux' ? process.platform : 'other',
    },
    runsDir,
    assetsDir,
    secureCookies: runtimeMode() === 'production',
  });
  const epoch = serviceEpoch;
  let attempt: Promise<AppServiceAddress> | undefined;
  const operation = (async (): Promise<AppServiceAddress> => {
    try {
      const started = await instance.start();
      if (epoch !== serviceEpoch) throw new Error('App service startup was superseded by shutdown.');
      appService = instance;
      appServiceAddress = started;
      return started;
    } catch (error) {
      await instance.close().catch(() => undefined);
      throw error;
    } finally {
      if (startingService === attempt) startingService = null;
    }
  })();
  attempt = operation;
  startingService = attempt;
  return attempt;
}

async function stopAppService(): Promise<void> {
  serviceEpoch += 1;
  const pending = startingService;
  startingService = null;
  const current = appService;
  appService = null;
  appServiceAddress = null;
  if (current !== null) await current.close();
  if (pending !== null) await pending.catch(() => undefined);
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
  const serviceAddress = await ensureAppService();
  const policy = createControlledNavigationPolicy(serviceAddress.origin);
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
    // macOS may recreate a window later; a fresh service issues a fresh ticket.
    if (BrowserWindow.getAllWindows().length === 0) void stopAppService().catch(() => undefined);
  });

  try {
    await window.loadURL(serviceAddress.bootstrapUrl);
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
  await ensureMainWindow();
}

function ensureMainWindow(): Promise<void> {
  if (mainWindow !== null && !mainWindow.isDestroyed()) return Promise.resolve();
  if (windowCreation !== null) return windowCreation;
  const attempt = createMainWindow();
  windowCreation = attempt;
  void attempt.then(
    () => { if (windowCreation === attempt) windowCreation = null; },
    () => { if (windowCreation === attempt) windowCreation = null; },
  );
  return attempt;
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
      void ensureMainWindow().catch((error: unknown) => {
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
  app.on('before-quit', (event) => {
    if (appService !== null || startingService !== null) {
      event.preventDefault();
      void stopAppService().finally(() => app.quit());
    }
  });
  app.on('will-quit', () => {
    disposeSecurity();
    if (ipcRegistered) {
      ipcMain.removeHandler(DESKTOP_APP_INFO_CHANNEL);
      ipcMain.removeHandler(DESKTOP_PICK_FOLDER_CHANNEL);
      ipcRegistered = false;
    }
  });
  void startApplication().catch((error: unknown) => {
    console.error('SE desktop failed to start.', error);
    app.exit(1);
  });
}
