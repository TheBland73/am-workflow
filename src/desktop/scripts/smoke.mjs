import { spawn } from 'node:child_process';
import {
  existsSync,
  mkdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';
import { _electron as electron } from 'playwright-core';
import {
  cleanInheritedEnvironment,
  electronExecutable,
  packageRoot,
  requiresNoSandbox,
} from './process-utils.mjs';

const artifactsDir = resolve(packageRoot, 'artifacts');
const reportPath = resolve(artifactsDir, 'smoke-report.json');
const lightScreenshotPath = resolve(artifactsDir, 'shell-light.png');
const darkScreenshotPath = resolve(artifactsDir, 'shell-dark.png');
const userDataDir = resolve(
  tmpdir(),
  `se-desktop-smoke-${process.pid}-${Date.now()}`,
);
const entryUrl = pathToFileURL(resolve(packageRoot, 'out/renderer/index.html')).href;
const packageJson = JSON.parse(
  readFileSync(resolve(packageRoot, 'package.json'), 'utf8'),
);
const sandboxArgs = requiresNoSandbox() ? ['--no-sandbox'] : [];

mkdirSync(artifactsDir, { recursive: true });
rmSync(lightScreenshotPath, { force: true });
rmSync(darkScreenshotPath, { force: true });

const checks = [];
const report = {
  status: 'running',
  startedAt: new Date().toISOString(),
  package: { name: packageJson.productName, version: packageJson.version },
  checks,
  screenshots: {},
  runtime: {},
  network: {},
};

function verify(name, condition, detail = null) {
  const passed = Boolean(condition);
  checks.push({ name, passed, detail });
  if (!passed) {
    throw new Error(
      `Desktop smoke check failed: ${name}${detail === null ? '' : ` | ${JSON.stringify(detail)}`}`,
    );
  }
}

function writeReport() {
  report.finishedAt = new Date().toISOString();
  writeFileSync(reportPath, `${JSON.stringify(report, null, 2)}\n`, 'utf8');
}

function waitForSecondInstance(env) {
  return new Promise((resolveExit, reject) => {
    const child = spawn(
      electronExecutable(),
      [
        // Playwright's own Electron launch uses this test-only escape hatch
        // when nested Chromium sandbox processes are unavailable on a host.
        ...sandboxArgs,
        packageRoot,
      ],
      {
      cwd: packageRoot,
      env,
      stdio: ['ignore', 'pipe', 'pipe'],
      },
    );
    let stdout = '';
    let stderr = '';
    child.stdout.on('data', (chunk) => {
      stdout += String(chunk);
    });
    child.stderr.on('data', (chunk) => {
      stderr += String(chunk);
    });
    const timer = setTimeout(() => {
      child.kill();
      reject(new Error('Second desktop instance did not exit within 12 seconds.'));
    }, 12_000);
    child.once('error', (error) => {
      clearTimeout(timer);
      reject(error);
    });
    child.once('exit', (code, signal) => {
      clearTimeout(timer);
      resolveExit({ code, signal, stdout, stderr });
    });
  });
}

function summarizePlatform(platform) {
  if (platform === 'win32') return 'Windows';
  if (platform === 'darwin') return 'macOS';
  if (platform === 'linux') return 'Linux';
  return '其他平台';
}

verify('production bundle exists', existsSync(resolve(packageRoot, 'out/main/index.js')));
verify('renderer bundle exists', existsSync(resolve(packageRoot, 'out/renderer/index.html')));

let electronApp = null;
const appLogs = { stdout: '', stderr: '' };
const networkRequests = [];

try {
  const env = cleanInheritedEnvironment({
    SE_DESKTOP_USER_DATA_DIR: userDataDir,
  });
  electronApp = await electron.launch({
    executablePath: electronExecutable(),
    // The product keeps webPreferences.sandbox enabled. Elevated Windows
    // sessions reject Chromium's child-process sandbox, so the launcher
    // supplies this host bridge only when the current token requires it.
    args: [...sandboxArgs, packageRoot],
    cwd: packageRoot,
    env,
    timeout: 30_000,
  });
  electronApp.process().stdout?.on('data', (chunk) => {
    appLogs.stdout += String(chunk);
  });
  electronApp.process().stderr?.on('data', (chunk) => {
    appLogs.stderr += String(chunk);
  });
  electronApp.context().on('request', (request) => {
    const record = {
      url: request.url(),
      method: request.method(),
      resourceType: request.resourceType(),
      failure: null,
      responseStatus: null,
    };
    networkRequests.push(record);
    request.on('response', (response) => {
      record.responseStatus = response.status();
    });
    request.on('requestfailed', () => {
      record.failure = request.failure()?.errorText ?? 'unknown';
    });
  });

  const page = await electronApp.firstWindow();
  page.setDefaultTimeout(15_000);
  await page.waitForLoadState('domcontentloaded');
  await page.waitForFunction(
    () => document.documentElement.dataset.shellState === 'ready',
  );
  await delay(700);

  const native = await electronApp.evaluate(
    ({ app, BrowserWindow, Menu, nativeTheme }) => {
      const windows = BrowserWindow.getAllWindows();
      const window = windows[0];
      if (window === undefined) {
        return {
          count: 0,
          appName: app.getName(),
          version: app.getVersion(),
          userData: app.getPath('userData'),
          menuIsNull: Menu.getApplicationMenu() === null,
          themeSource: nativeTheme.themeSource,
        };
      }
      const preferences = window.webContents.getLastWebPreferences();
      return {
        count: windows.length,
        appName: app.getName(),
        version: app.getVersion(),
        userData: app.getPath('userData'),
        menuIsNull: Menu.getApplicationMenu() === null,
        themeSource: nativeTheme.themeSource,
        platform: process.platform,
        electron: process.versions.electron,
        chrome: process.versions.chrome,
        visible: window.isVisible(),
        focused: window.isFocused(),
        destroyed: window.isDestroyed(),
        title: window.getTitle(),
        bounds: window.getBounds(),
        contentBounds: window.getContentBounds(),
        resizable: window.isResizable(),
        preferences: {
          contextIsolation: preferences.contextIsolation,
          sandbox: preferences.sandbox,
          nodeIntegration: preferences.nodeIntegration,
          nodeIntegrationInWorker: preferences.nodeIntegrationInWorker,
          nodeIntegrationInSubFrames: preferences.nodeIntegrationInSubFrames,
          webSecurity: preferences.webSecurity,
          allowRunningInsecureContent: preferences.allowRunningInsecureContent,
          webviewTag: preferences.webviewTag,
          experimentalFeatures: preferences.experimentalFeatures,
        },
      };
    },
  );
  report.runtime.native = native;

  verify('exactly one native window is created', native.count === 1, native.count);
  verify('native window is visible and alive', native.visible && !native.destroyed);
  verify('native menu is removed', native.menuIsNull);
  verify('native window is resizable', native.resizable);
  verify(
    'native frame surrounds the content bounds',
    native.bounds.height > native.contentBounds.height &&
      native.bounds.width > native.contentBounds.width,
    { bounds: native.bounds, contentBounds: native.contentBounds },
  );
  verify(
    'native window has a desktop-sized initial surface',
    native.bounds.width >= 1200 && native.bounds.height >= 800,
    native.bounds,
  );
  verify('app name comes from the desktop package', native.appName === 'SE', native.appName);
  verify(
    'app version comes from the desktop package',
    native.version === packageJson.version,
    native.version,
  );
  verify(
    'smoke uses isolated user data',
    resolve(native.userData).toLowerCase() === resolve(userDataDir).toLowerCase(),
    { actual: native.userData, expected: userDataDir },
  );
  verify(
    'all context isolation and sandbox preferences are locked down',
    native.preferences.contextIsolation === true &&
      native.preferences.sandbox === true &&
      native.preferences.nodeIntegration === false &&
      native.preferences.nodeIntegrationInWorker === false &&
      native.preferences.nodeIntegrationInSubFrames === false &&
      native.preferences.webSecurity === true &&
      native.preferences.allowRunningInsecureContent === false &&
      native.preferences.webviewTag === false &&
      native.preferences.experimentalFeatures === false,
    native.preferences,
  );
  verify(
    'production preload bundle exists before launch',
    existsSync(resolve(packageRoot, 'out/preload/index.js')),
  );
  const devToolsGuard = await electronApp.evaluate(
    async ({ BrowserWindow }) => {
      const window = BrowserWindow.getAllWindows()[0];
      if (window === undefined) {
        return null;
      }
      const before = window.webContents.isDevToolsOpened();
      window.webContents.openDevTools({ mode: 'detach' });
      await new Promise((resolveWait) => setTimeout(resolveWait, 350));
      const after = window.webContents.isDevToolsOpened();
      if (after) {
        window.webContents.closeDevTools();
      }
      return { before, after };
    },
  );
  report.runtime.devToolsGuard = devToolsGuard;
  verify(
    'DevTools stay closed in the production window',
    devToolsGuard !== null &&
      devToolsGuard.before === false &&
      devToolsGuard.after === false,
    devToolsGuard,
  );

  const renderer = await page.evaluate(async () => {
    const bridge = window.seDesktop;
    const info = bridge === undefined ? null : await bridge.getAppInfo();
    let infoMutationIsolated = null;
    if (bridge !== undefined && info !== null) {
      const originalName = info.name;
      try {
        info.name = 'renderer-mutation-probe';
      } catch {
        // A frozen response rejects the probe; that also isolates main state.
      }
      const fresh = await bridge.getAppInfo();
      infoMutationIsolated =
        fresh !== info && fresh.name === originalName && fresh.version === info.version;
      info.name = originalName;
    }
    const csp = document.querySelector(
      'meta[http-equiv="Content-Security-Policy"]',
    );
    const read = (id) => document.getElementById(id)?.textContent ?? null;
    return {
      url: window.location.href,
      title: document.title,
      readyState: document.readyState,
      shellState: document.documentElement.dataset.shellState ?? null,
      shellError: document.documentElement.dataset.shellError ?? null,
      text: {
        name: read('app-name'),
        version: read('app-version'),
        platform: read('app-platform'),
        status: read('shell-status-text'),
        stateLabel: read('shell-state-label'),
      },
      info,
      bridgeKeys: bridge === undefined ? [] : Object.keys(bridge),
      bridgeFrozen: bridge !== undefined && Object.isFrozen(bridge),
      infoFrozen: info !== null && Object.isFrozen(info),
      infoMutationIsolated,
      unsafeGlobals: {
        require: typeof window.require,
        process: typeof window.process,
        module: typeof window.module,
        ipcRenderer: typeof window.ipcRenderer,
        desktopInvoke: typeof bridge?.invoke,
        desktopSend: typeof bridge?.send,
      },
      csp: csp?.getAttribute('content') ?? null,
    };
  });
  report.runtime.renderer = renderer;

  verify('renderer loaded only the built file URL', renderer.url === entryUrl, {
    actual: renderer.url,
    expected: entryUrl,
  });
  verify('renderer document is fully loaded', renderer.readyState === 'complete');
  verify('renderer reports ready state', renderer.shellState === 'ready', renderer.shellError);
  verify('document title names SE desktop shell', renderer.title === 'SE · 桌面壳', renderer.title);
  verify('application name is rendered', renderer.text.name === native.appName, renderer.text.name);
  verify('application version is rendered', renderer.text.version === native.version, renderer.text.version);
  verify(
    'current platform is rendered',
    renderer.text.platform === summarizePlatform(native.platform),
    { rendered: renderer.text.platform, native: native.platform },
  );
  verify('shell ready status is rendered', renderer.text.status === '就绪', renderer.text.status);
  verify(
    'read-only app info crosses the preload bridge intact',
    JSON.stringify(renderer.info) ===
      JSON.stringify({
        name: native.appName,
        version: native.version,
        platform: native.platform,
        shellStatus: 'ready',
      }),
    renderer.info,
  );
  verify(
    'preload exposes only the typed getAppInfo method',
    JSON.stringify(renderer.bridgeKeys) === JSON.stringify(['getAppInfo']),
    renderer.bridgeKeys,
  );
  verify(
    'preload bridge is frozen and each app-info response is isolated from mutations',
    renderer.bridgeFrozen && renderer.infoMutationIsolated === true,
    {
      bridgeFrozen: renderer.bridgeFrozen,
      infoFrozen: renderer.infoFrozen,
      infoMutationIsolated: renderer.infoMutationIsolated,
    },
  );
  verify(
    'renderer has no Node.js or generic IPC globals',
    Object.values(renderer.unsafeGlobals).every((value) => value === 'undefined'),
    renderer.unsafeGlobals,
  );
  const csp = renderer.csp ?? '';
  verify(
    'production CSP contains strict no-network baseline',
    csp.includes("default-src 'none'") &&
      csp.includes("script-src 'self'") &&
      csp.includes("style-src 'self'") &&
      csp.includes("connect-src 'none'") &&
      csp.includes("object-src 'none'") &&
      csp.includes("frame-src 'none'") &&
      csp.includes("base-uri 'none'") &&
      csp.includes("form-action 'none'") &&
      !/unsafe-inline|unsafe-eval|https?:|wss?:|\*/.test(csp),
    csp,
  );

  const networkStart = networkRequests.length;
  const cspRuntime = await page.evaluate(async () => {
    const violations = [];
    const capture = (event) => {
      violations.push({
        effectiveDirective: event.effectiveDirective,
        violatedDirective: event.violatedDirective,
        blockedURI: event.blockedURI,
        disposition: event.disposition,
      });
    };
    document.addEventListener('securitypolicyviolation', capture);
    window.__seCspProbe = 'clear';

    const inline = document.createElement('script');
    inline.textContent = 'window.__seCspProbe = "inline-executed";';
    document.head.append(inline);
    inline.remove();

    const button = document.createElement('button');
    button.setAttribute('onclick', 'window.__seCspProbe = "handler-executed";');
    document.body.append(button);
    button.click();
    button.remove();

    let evalProbe;
    try {
      const value = Function('return 7 * 6')();
      evalProbe = { allowed: true, value };
    } catch (error) {
      evalProbe = {
        allowed: false,
        name: error instanceof Error ? error.name : 'unknown',
      };
    }

    const fetchProbe = await Promise.race([
      fetch('https://example.test/se-desktop-csp-fetch')
        .then((response) => ({ resolved: true, status: response.status }))
        .catch((error) => ({
          resolved: false,
          name: error instanceof Error ? error.name : 'unknown',
        })),
      new Promise((resolve) =>
        setTimeout(() => resolve({ resolved: true, timeout: true }), 2_000),
      ),
    ]);

    const imageProbe = await new Promise((resolve) => {
      const image = new Image();
      const timer = setTimeout(() => resolve('timeout'), 2_000);
      image.onload = () => {
        clearTimeout(timer);
        resolve('load');
      };
      image.onerror = () => {
        clearTimeout(timer);
        resolve('error');
      };
      image.src = 'https://example.test/se-desktop-csp-image.png';
      document.body.append(image);
      setTimeout(() => image.remove(), 100);
    });

    await new Promise((resolve) => setTimeout(resolve, 120));
    document.removeEventListener('securitypolicyviolation', capture);
    return {
      inlineMarker: window.__seCspProbe,
      evalProbe,
      fetchProbe,
      imageProbe,
      violations,
    };
  });
  await delay(150);
  const cspNetwork = networkRequests.slice(networkStart);
  report.runtime.csp = cspRuntime;
  cspRuntime.evalProbeNote =
    'CDP/Playwright evaluation carries a debugger CSP bypass; the enforced policy itself omits unsafe-eval.';
  report.network.cspProbe = cspNetwork;

  verify('inline script injection is blocked by CSP', cspRuntime.inlineMarker === 'clear', cspRuntime.inlineMarker);
  verify('inline event handler is blocked by CSP', cspRuntime.inlineMarker === 'clear', cspRuntime.inlineMarker);
  verify('arbitrary network fetch is blocked', cspRuntime.fetchProbe.resolved === false, cspRuntime.fetchProbe);
  verify('unapproved remote image load is blocked', cspRuntime.imageProbe === 'error', cspRuntime.imageProbe);
  verify(
    'CSP violations cover script, connect and image policies',
    cspRuntime.violations.some((item) =>
      item.effectiveDirective.startsWith('script-src'),
    ) &&
      cspRuntime.violations.some((item) => item.effectiveDirective === 'connect-src') &&
      cspRuntime.violations.some((item) => item.effectiveDirective === 'img-src'),
    cspRuntime.violations,
  );
  verify(
    'blocked CSP probes receive no network response',
    cspNetwork.every(
      (request) =>
        /^file:/i.test(request.url) || request.responseStatus === null,
    ),
    cspNetwork,
  );

  const navigationNetworkStart = networkRequests.length;
  await page
    .evaluate(() => {
      window.location.href = 'https://example.test/se-desktop-navigation-probe';
    })
    .catch(() => undefined);
  await delay(500);
  const openedWindow = await page.evaluate(() =>
    window.open('https://example.test/se-desktop-window-probe', '_blank'),
  );
  await delay(350);
  const afterNavigation = await electronApp.evaluate(({ BrowserWindow }) => {
    const windows = BrowserWindow.getAllWindows();
    return {
      count: windows.length,
      url: windows[0]?.webContents.getURL() ?? null,
    };
  });
  const navigationNetwork = networkRequests.slice(navigationNetworkStart);
  report.runtime.navigation = { afterNavigation, openedWindow };
  report.network.navigationProbe = navigationNetwork;

  verify('off-policy location navigation is denied', page.url() === entryUrl, page.url());
  verify('window.open is denied and opens no window', openedWindow === null && afterNavigation.count === 1, {
    openedWindow,
    count: afterNavigation.count,
  });
  verify(
    'blocked navigation probes receive no network response',
    navigationNetwork.every(
      (request) =>
        !/^https?:/i.test(request.url) || request.responseStatus === null,
    ),
    navigationNetwork,
  );
  verify(
    'original renderer remains ready after navigation attacks',
    (await page.evaluate(() => document.documentElement.dataset.shellState)) === 'ready',
  );

  const permissions = await page.evaluate(async () => {
    const permissionStates = {};
    for (const name of ['notifications', 'geolocation']) {
      try {
        permissionStates[name] = (await navigator.permissions.query({ name })).state;
      } catch (error) {
        permissionStates[name] = `error:${error instanceof Error ? error.name : 'unknown'}`;
      }
    }
    let notificationRequest = null;
    try {
      notificationRequest = await Notification.requestPermission();
    } catch (error) {
      notificationRequest = `error:${error instanceof Error ? error.name : 'unknown'}`;
    }
    return { permissionStates, notificationRequest };
  });
  report.runtime.permissions = permissions;
  verify(
    'browser permission checks and requests are denied',
    permissions.permissionStates.notifications === 'denied' &&
      permissions.permissionStates.geolocation === 'denied' &&
      permissions.notificationRequest === 'denied',
    permissions,
  );

  await page.emulateMedia({ colorScheme: 'light' });
  await page.waitForFunction(
    () => window.matchMedia('(prefers-color-scheme: light)').matches,
    undefined,
    { polling: 100 },
  );
  await delay(800);
  const lightTheme = await page.evaluate(() => {
    const card = document.querySelector('.status-card');
    return {
      scheme: window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light',
      cardBackground: card === null ? null : getComputedStyle(card).backgroundColor,
      cardRadius: card === null ? null : getComputedStyle(card).borderRadius,
      bodyColor: getComputedStyle(document.body).color,
    };
  });
  await page.screenshot({ path: lightScreenshotPath });

  await page.emulateMedia({ colorScheme: 'dark' });
  await page.waitForFunction(
    () => window.matchMedia('(prefers-color-scheme: dark)').matches,
    undefined,
    { polling: 100 },
  );
  await delay(550);
  const darkTheme = await page.evaluate(() => {
    const card = document.querySelector('.status-card');
    return {
      scheme: window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light',
      cardBackground: card === null ? null : getComputedStyle(card).backgroundColor,
      cardRadius: card === null ? null : getComputedStyle(card).borderRadius,
      bodyColor: getComputedStyle(document.body).color,
    };
  });
  await page.screenshot({ path: darkScreenshotPath });
  report.runtime.theme = { light: lightTheme, dark: darkTheme };
  report.screenshots = {
    light: lightScreenshotPath,
    dark: darkScreenshotPath,
  };

  verify(
    'renderer stylesheet is applied',
    lightTheme.cardRadius === '24px' && darkTheme.cardRadius === '24px',
    { lightTheme, darkTheme },
  );
  verify(
    'light and dark themes use distinct semantic surfaces',
    lightTheme.scheme === 'light' &&
      darkTheme.scheme === 'dark' &&
      lightTheme.cardBackground !== darkTheme.cardBackground &&
      lightTheme.bodyColor !== darkTheme.bodyColor,
    { lightTheme, darkTheme },
  );
  verify(
    'both real window screenshots were written',
    existsSync(lightScreenshotPath) && existsSync(darkScreenshotPath),
  );

  await electronApp.evaluate(({ BrowserWindow }) => {
    BrowserWindow.getAllWindows()[0]?.minimize();
  });
  await delay(450);
  const beforeSecond = await electronApp.evaluate(({ BrowserWindow }) => {
    const window = BrowserWindow.getAllWindows()[0];
    return {
      count: BrowserWindow.getAllWindows().length,
      minimized: window?.isMinimized() ?? false,
      visible: window?.isVisible() ?? false,
    };
  });
  verify('main window minimizes before second-instance probe', beforeSecond.minimized, beforeSecond);

  const second = await waitForSecondInstance(env);
  let restored = null;
  for (let attempt = 0; attempt < 40; attempt += 1) {
    restored = await electronApp.evaluate(({ BrowserWindow }) => {
      const windows = BrowserWindow.getAllWindows();
      const window = windows[0];
      return {
        count: windows.length,
        minimized: window?.isMinimized() ?? true,
        visible: window?.isVisible() ?? false,
        focused: window?.isFocused() ?? false,
      };
    });
    if (!restored.minimized && restored.visible && restored.focused) {
      break;
    }
    await delay(150);
  }
  report.runtime.singleInstance = { beforeSecond, second, restored };
  verify('second instance exits after failing to acquire the lock', second.code === 0, second);
  verify('second instance created no extra window', restored.count === 1, restored);
  verify('second instance restores the original window', !restored.minimized && restored.visible, restored);
  verify('second instance returns focus to the original window', restored.focused, restored);
  verify(
    'original renderer is unchanged after second-instance handoff',
    (await page.evaluate(() => document.documentElement.dataset.shellState)) === 'ready',
  );

  report.network.allObserved = networkRequests;
  report.logs = appLogs;
  report.status = 'passed';
  writeReport();
  process.stdout.write(
    `Desktop smoke passed: ${checks.length} checks, Electron ${native.electron}, screenshots ${lightScreenshotPath} and ${darkScreenshotPath}\n`,
  );
} catch (error) {
  report.status = 'failed';
  report.error = error instanceof Error ? `${error.name}: ${error.message}` : String(error);
  report.logs = appLogs;
  report.network.allObserved = networkRequests;
  writeReport();
  throw error;
} finally {
  if (electronApp !== null) {
    await electronApp.close().catch(() => undefined);
  }
  await delay(250);
  rmSync(userDataDir, { recursive: true, force: true });
}
