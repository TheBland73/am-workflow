import { describe, expect, it } from 'vitest';
import {
  DESKTOP_APP_INFO_CHANNEL,
  DESKTOP_PICK_FOLDER_CHANNEL,
  DESKTOP_TITLEBAR_THEME_CHANNEL,
  TITLEBAR_OVERLAY_COLORS,
  buildContentSecurityPolicy,
  toDesktopPlatform,
  type DesktopAppInfo,
} from '@shared/desktop-contract';
import { createDesktopBridge } from '../src/preload/bridge';

const sampleInfo: DesktopAppInfo = {
  name: 'SE',
  version: '0.1.0',
  platform: 'win32',
  shellStatus: 'ready',
};

describe('preload bridge', () => {
  it('exposes only a frozen read-only app-info operation and copies results', async () => {
    let calls = 0;
    const bridge = createDesktopBridge({
      invokeAppInfo: async () => {
        calls += 1;
        return sampleInfo;
      },
      invokePickFolder: async () => null,
    });
    expect(Object.isFrozen(bridge)).toBe(true);
    expect(Object.keys(bridge)).toEqual(['getAppInfo', 'pickFolder', 'setTitleBarTheme']);
    const first = await bridge.getAppInfo();
    const second = await bridge.getAppInfo();
    expect(first).toEqual(sampleInfo);
    expect(Object.isFrozen(first)).toBe(true);
    expect(first).not.toBe(second);
    expect(calls).toBe(2);
    expect('ipcRenderer' in bridge).toBe(false);
  });

  it('propagates a transport failure without returning stale data', async () => {
    const bridge = createDesktopBridge({
      invokeAppInfo: async () => {
        throw new Error('isolated');
      },
      invokePickFolder: async () => { throw new Error('isolated'); },
    });
    await expect(bridge.getAppInfo()).rejects.toThrow('isolated');
  });

  it('offers only a no-argument folder picker and forwards only a string or null', async () => {
    let received: unknown[] | null = null;
    const bridge = createDesktopBridge({
      invokeAppInfo: async () => sampleInfo,
      invokePickFolder: async (...args: unknown[]) => { received = args; return 'C:\\work\\demo'; },
    });
    expect(await bridge.pickFolder()).toBe('C:\\work\\demo');
    expect(received).toEqual([]);
    const invalid = createDesktopBridge({ invokeAppInfo: async () => sampleInfo, invokePickFolder: async () => ({ path: 'C:\\secret' }) });
    expect(await invalid.pickFolder()).toBeNull();
    const cancelled = createDesktopBridge({ invokeAppInfo: async () => sampleInfo, invokePickFolder: async () => undefined });
    expect(await cancelled.pickFolder()).toBeNull();
  });

  it('forwards titlebar palettes and stays a no-op without a native transport', async () => {
    const received: unknown[] = [];
    const bridge = createDesktopBridge({
      invokeAppInfo: async () => sampleInfo,
      invokePickFolder: async () => null,
      invokeSetTitleBarTheme: async (payload) => { received.push(payload); },
    });
    const dark = { color: '#10151c', symbolColor: '#eff3f8' };
    await expect(bridge.setTitleBarTheme(dark)).resolves.toBeUndefined();
    expect(received).toEqual([dark]);

    const web = createDesktopBridge({ invokeAppInfo: async () => sampleInfo, invokePickFolder: async () => null });
    await expect(web.setTitleBarTheme(dark)).resolves.toBeUndefined();
  });
});

describe('shared desktop contract', () => {
  it('uses one fixed IPC channel and maps unknown platforms safely', () => {
    expect(DESKTOP_APP_INFO_CHANNEL).toBe('se-desktop:app-info');
    expect(DESKTOP_PICK_FOLDER_CHANNEL).toBe('se-desktop:pick-folder');
    expect(toDesktopPlatform('win32')).toBe('win32');
    expect(toDesktopPlatform('darwin')).toBe('darwin');
    expect(toDesktopPlatform('linux')).toBe('linux');
    expect(toDesktopPlatform('aix')).toBe('other');
  });

  it('registers one titlebar channel with matching light and dark palettes', () => {
    expect(DESKTOP_TITLEBAR_THEME_CHANNEL).toBe('desktop:titlebar-theme');
    expect(TITLEBAR_OVERLAY_COLORS).toEqual({
      light: { color: '#f3f1eb', symbolColor: '#1f1c16' },
      dark: { color: '#10151c', symbolColor: '#eff3f8' },
    });
    expect(TITLEBAR_OVERLAY_COLORS.dark.color).not.toBe(TITLEBAR_OVERLAY_COLORS.light.color);
    expect(TITLEBAR_OVERLAY_COLORS.dark.symbolColor).not.toBe(TITLEBAR_OVERLAY_COLORS.light.symbolColor);
  });

  it('locks production CSP to self assets and no network access', () => {
    const policy = buildContentSecurityPolicy('production');
    expect(policy).toContain("default-src 'none'");
    expect(policy).toContain("script-src 'self'");
    expect(policy).toContain("style-src 'self'");
    expect(policy).toContain("connect-src 'none'");
    expect(policy).toContain("object-src 'none'");
    expect(policy).toContain("frame-src 'none'");
    expect(policy).toContain("base-uri 'none'");
    expect(policy).toContain("form-action 'none'");
    expect(policy).not.toMatch(/unsafe-inline|unsafe-eval|https?:|\*/);
  });

  it('permits only the loopback HMR websocket in development CSP', () => {
    const policy = buildContentSecurityPolicy('development');
    expect(policy).toContain("connect-src 'self' ws://127.0.0.1:5173");
    expect(policy).not.toMatch(/unsafe-inline|unsafe-eval|wss:|\*/);
  });
});
