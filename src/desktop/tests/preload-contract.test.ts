import { describe, expect, it } from 'vitest';
import {
  DESKTOP_APP_INFO_CHANNEL,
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
    });
    expect(Object.isFrozen(bridge)).toBe(true);
    expect(Object.keys(bridge)).toEqual(['getAppInfo']);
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
    });
    await expect(bridge.getAppInfo()).rejects.toThrow('isolated');
  });
});

describe('shared desktop contract', () => {
  it('uses one fixed IPC channel and maps unknown platforms safely', () => {
    expect(DESKTOP_APP_INFO_CHANNEL).toBe('se-desktop:app-info');
    expect(toDesktopPlatform('win32')).toBe('win32');
    expect(toDesktopPlatform('darwin')).toBe('darwin');
    expect(toDesktopPlatform('linux')).toBe('linux');
    expect(toDesktopPlatform('aix')).toBe('other');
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
