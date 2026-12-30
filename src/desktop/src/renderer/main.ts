import type {
  DesktopAppInfo,
  DesktopPlatform,
} from '@shared/desktop-contract';

const platformNames: Record<DesktopPlatform, string> = {
  win32: 'Windows',
  darwin: 'macOS',
  linux: 'Linux',
  other: '其他平台',
};

function byId(id: string): HTMLElement {
  const element = document.getElementById(id);
  if (!(element instanceof HTMLElement)) {
    throw new Error(`Missing desktop UI element: ${id}`);
  }
  return element;
}

function setText(id: string, text: string): void {
  byId(id).textContent = text;
}

function renderReady(info: DesktopAppInfo): void {
  setText('app-name', info.name);
  setText('app-version', info.version);
  setText('app-platform', platformNames[info.platform]);
  setText('shell-status-text', '就绪');
  setText('shell-state-label', '桌面壳已就绪，等待下一步操作');
  const status = byId('shell-status');
  status.classList.remove('is-loading', 'is-error');
  status.classList.add('is-ready');
  document.documentElement.dataset.shellState = 'ready';
}

function renderError(error: unknown): void {
  const message = error instanceof Error ? error.message : '未知错误';
  setText('shell-status-text', '读取失败');
  setText('shell-state-label', '未能从本地预加载桥读取应用信息');
  const status = byId('shell-status');
  status.classList.remove('is-loading', 'is-ready');
  status.classList.add('is-error');
  document.documentElement.dataset.shellState = 'error';
  document.documentElement.dataset.shellError = message;
}

async function startRenderer(): Promise<void> {
  const bridge = window.seDesktop;
  if (bridge === undefined) {
    renderError(new Error('SE desktop preload bridge is unavailable.'));
    return;
  }
  try {
    renderReady(await bridge.getAppInfo());
  } catch (error) {
    renderError(error);
  }
}

void startRenderer();
