import { mkdirSync } from 'node:fs';
import { writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { app, BrowserWindow, dialog, ipcMain, Menu } from 'electron';
import {
  DESKTOP_APP_INFO_CHANNEL,
  DESKTOP_PICK_FOLDER_CHANNEL,
  DESKTOP_SAVE_DIAGNOSTICS_CHANNEL,
  DESKTOP_TITLEBAR_THEME_CHANNEL,
  type DesktopAppInfo,
  type DesktopRuntimeMode,
  type DesktopSaveDiagnosticsResult,
  type TitleBarThemePayload,
} from '@shared/desktop-contract';
import { isDiagnosticsBundle } from '@shared/diagnostics-contract';
import {
  createAppService,
  type AppServiceAddress,
  type AppServiceInstance,
} from '../../../ui/server/app-service.ts';
import { createDesktopAppInfo } from './app-info';
import {
  createNodeSeRuntimeAdapter,
  createRunSupervisor,
  type RunSupervisor,
} from '../../../ui/server/run-supervisor.ts';
import {
  createControlledNavigationPolicy,
} from './navigation-policy';
import { installWindowSecurity } from './window-security';
import { buildWindowOptions } from './window-options';
import { resolveWindowIconPath } from './window-icon';
import { resolveDesktopRuntimePaths } from './runtime-paths';

// Remote/headless Windows launchers can disallow Chromium child sandboxes.
// Keep the default hardened launch, with an explicit software-rendering path
// for those constrained sessions.
if (process.env.SE_DESKTOP_SOFTWARE_RENDERING === '1') {
  app.disableHardwareAcceleration();
  app.commandLine.appendSwitch('no-sandbox');
}

let mainWindow: BrowserWindow | null = null;
let disposeWindowSecurity: (() => void) | null = null;
let ipcRegistered = false;
let appService: AppServiceInstance | null = null;
let appServiceAddress: AppServiceAddress | null = null;
let startingService: Promise<AppServiceAddress> | null = null;
let serviceEpoch = 0;
let windowCreation: Promise<void> | null = null;
let runSupervisor: RunSupervisor | null = null;
let quitInProgress = false;
let quitReady = false;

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

function isTitleBarThemePayload(payload: unknown): payload is TitleBarThemePayload {
  if (typeof payload !== 'object' || payload === null || Array.isArray(payload)) return false;
  const record = payload as Record<string, unknown>;
  const isColor = (value: unknown): boolean => typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value);
  return Object.keys(record).length === 2 && isColor(record.color) && isColor(record.symbolColor);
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
      title: '选择项目目录或运行记录目录',
      properties: ['openDirectory'],
    });
    const picked = result.canceled ? undefined : result.filePaths[0];
    return picked === undefined || picked.trim() === '' ? null : resolve(picked);
  });
  ipcMain.handle(DESKTOP_TITLEBAR_THEME_CHANNEL, (event, payload: unknown): void => {
    const window = mainWindow;
    if (window === null || window.isDestroyed()) {
      return;
    }
    if (event.sender !== window.webContents) {
      throw new Error('Desktop titlebar-theme request came from an unexpected sender.');
    }
    if (!isTitleBarThemePayload(payload)) {
      throw new Error('Desktop titlebar-theme request carried an invalid palette.');
    }
    window.setTitleBarOverlay({ color: payload.color, symbolColor: payload.symbolColor });
  });
  ipcMain.handle(DESKTOP_SAVE_DIAGNOSTICS_CHANNEL, async (event, payload: unknown): Promise<DesktopSaveDiagnosticsResult> => {
    const window = mainWindow;
    if (window === null || window.isDestroyed() || event.sender !== window.webContents) {
      throw new Error('Desktop diagnostics-save request came from an unexpected sender.');
    }
    if (!isDiagnosticsBundle(payload)) {
      return { status: 'failed', reason: '诊断包不符合允许的格式或超过大小上限。' };
    }
    const stamp = new Date().toISOString().replace(/[-:]/g, '').slice(0, 15);
    try {
      const choice = await dialog.showSaveDialog(window, {
        title: '导出脱敏诊断包',
        defaultPath: join(app.getPath('documents'), `SE-diagnostics-${stamp}.json`),
        filters: [{ name: 'JSON', extensions: ['json'] }],
        properties: ['createDirectory', 'showOverwriteConfirmation'],
      });
      if (choice.canceled || typeof choice.filePath !== 'string' || choice.filePath.trim() === '') {
        return { status: 'canceled' };
      }
      const target = resolve(choice.filePath);
      await writeFile(target, `${JSON.stringify(payload, null, 2)}\n`, { encoding: 'utf8' });
      return { status: 'saved', path: target };
    } catch {
      return { status: 'failed', reason: '无法写入所选位置，请检查写入权限或更换保存位置。' };
    }
  });
  ipcRegistered = true;
}

function ensureAppService(): Promise<AppServiceAddress> {
  if (appService !== null && appServiceAddress !== null) return Promise.resolve(appServiceAddress);
  if (startingService !== null) return startingService;
  const { runsDir, assetsDir } = resolveDesktopRuntimePaths(__dirname, process.env.SE_DESKTOP_RUNS_DIR);
  // A packaged build carries its own CPython, src/se and roles under
  // resources/runtime. It never resolves a repository checkout or trusted
  // inherited PYTHONPATH/SE_PYTHON from the machine that launches it.
  const bundled = app.isPackaged
    ? {
        runtimeDir: resolve(process.resourcesPath, 'runtime'),
        pythonExecutable: resolve(process.resourcesPath, 'runtime', 'python', 'python.exe'),
        backendDir: resolve(process.resourcesPath, 'runtime', 'backend'),
      }
    : null;
  // In a packaged build the probes inspect the directory the operator launched
  // from (a project with se.toml), while Python/imports come from the bundled
  // environment below. Pointing config probes at resources/runtime made the
  // model-credential check indeterminate for every real project.
  const projectRoot = bundled !== null ? resolve(process.cwd()) : resolve(__dirname, '../../../..');
  // The environment page and project preflight must inspect the same bundled
  // interpreter that runs projects; inheriting the launcher PATH would make a
  // self-contained install report a missing runtime.
  const serviceEnvironment: NodeJS.ProcessEnv | undefined = bundled !== null
    ? {
        ...process.env,
        PYTHONPATH: bundled.backendDir,
        PYTHONNOUSERSITE: '1',
        PYTHONDONTWRITEBYTECODE: '1',
        SE_PYTHON: bundled.pythonExecutable,
      }
    : undefined;
  const epoch = serviceEpoch;
  let attempt: Promise<AppServiceAddress> | undefined;
  const operation = (async (): Promise<AppServiceAddress> => {
    let instance: AppServiceInstance | null = null;
    let supervisor: RunSupervisor | null = null;
    try {
      const adapter = await createNodeSeRuntimeAdapter(
        bundled !== null
          ? {
              cwd: bundled.runtimeDir,
              pythonExecutable: bundled.pythonExecutable,
              env: {
                PYTHONPATH: bundled.backendDir,
                PYTHONNOUSERSITE: '1',
                PYTHONDONTWRITEBYTECODE: '1',
                SE_PYTHON: '',
              },
            }
          : { cwd: resolve(process.cwd()) },
      );
      supervisor = await createRunSupervisor({
        adapter,
        userDataDir: app.getPath('userData'),
        // The published-runs override controls what the shell reads, not where
        // a newly supervised formal run writes: that belongs to its project.
        runsResolver: (projectPath) => join(resolve(projectPath), 'runs'),
      });
      if (epoch !== serviceEpoch) throw new Error('Supervisor startup was superseded by shutdown.');
      instance = createAppService({
        appInfo: {
          name: app.getName(),
          version: app.getVersion(),
          platform: process.platform === 'win32' || process.platform === 'darwin' || process.platform === 'linux' ? process.platform : 'other',
        },
        runsDir,
        assetsDir,
        secureCookies: runtimeMode() === 'production',
        projectRoot,
        environment: serviceEnvironment,
        supervisor,
        userDataDir: app.getPath('userData'),
        runtimeInfo: {
          electron: process.versions.electron ?? null,
          chromium: process.versions.chrome ?? null,
          node: process.versions.node,
          buildChannel: runtimeMode() === 'development' ? 'development' : 'production',
        },
      });
      const started = await instance.start();
      if (epoch !== serviceEpoch) throw new Error('App service startup was superseded by shutdown.');
      appService = instance;
      runSupervisor = supervisor;
      appServiceAddress = started;
      return started;
    } catch (error) {
      if (instance !== null) await instance.close().catch(() => undefined);
      if (supervisor !== null) await supervisor.shutdown().catch(() => undefined);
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
  const supervisor = runSupervisor;
  appService = null;
  runSupervisor = null;
  appServiceAddress = null;
  if (current !== null) await current.close();
  if (pending !== null) await pending.catch(() => undefined);
  if (supervisor !== null) await supervisor.shutdown().catch(() => undefined);
}

function activeSupervisions() {
  return runSupervisor?.snapshot().records.filter((record) => ['starting', 'alive', 'stopping'].includes(record.processState)) ?? [];
}

/** One shutdown path for the close dialog, second-instance quit, and explicit stop. */
async function stopAndQuit(): Promise<void> {
  if (quitInProgress) return;
  quitInProgress = true;
  try {
    const supervisor = runSupervisor;
    if (supervisor !== null) {
      for (const record of activeSupervisions()) {
        const result = await supervisor.stop(record.supervisionId, { force: false });
        if (!result.confirmed) {
          dialog.showErrorBox('未能确认运行已停止', '受监督进程仍在运行或无法确认退出，SE 将保持打开。请查看运行状态后重试。');
          quitInProgress = false;
          return;
        }
      }
      await supervisor.shutdown({ terminate: false });
    }
    await stopAppService();
    quitReady = true;
    app.quit();
  } catch {
    quitInProgress = false;
    dialog.showErrorBox('退出前清理失败', 'SE 未能完成运行清理，将保持打开。');
  }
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
  const iconPath = resolveWindowIconPath(__dirname, process.resourcesPath, app.isPackaged);
  const window = new BrowserWindow(buildWindowOptions(preloadPath, mode === 'development', iconPath));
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
  window.on('close', (event) => {
    if (quitReady || quitInProgress || activeSupervisions().length === 0) return;
    event.preventDefault();
    const choice = dialog.showMessageBoxSync(window, {
      type: 'question',
      title: '仍有运行正在进行',
      message: '关闭窗口前，请选择如何处理正在运行的任务。',
      detail: '最小化到后台后仍可继续运行；从任务栏或再次启动 SE 可恢复窗口。',
      buttons: ['最小化到后台', '停止运行并退出', '取消'],
      defaultId: 0,
      cancelId: 2,
      noLink: true,
    });
    if (choice === 0) {
      window.hide();
    } else if (choice === 1) {
      void stopAndQuit();
    }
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
    if (quitReady) return;
    event.preventDefault();
    void stopAndQuit();
  });
  app.on('will-quit', () => {
    disposeSecurity();
    if (ipcRegistered) {
      ipcMain.removeHandler(DESKTOP_APP_INFO_CHANNEL);
      ipcMain.removeHandler(DESKTOP_PICK_FOLDER_CHANNEL);
      ipcMain.removeHandler(DESKTOP_SAVE_DIAGNOSTICS_CHANNEL);
      ipcMain.removeHandler(DESKTOP_TITLEBAR_THEME_CHANNEL);
      ipcRegistered = false;
    }
  });
  void startApplication().catch((error: unknown) => {
    console.error('SE desktop failed to start.', error);
    app.exit(1);
  });
}
