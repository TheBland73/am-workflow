import { describe, expect, it } from 'vitest';
import { createDesktopAppInfo } from '../src/main/app-info';
import { buildWindowOptions } from '../src/main/window-options';

describe('desktop window configuration', () => {
  it('keeps a native frame and enables every Electron isolation baseline', () => {
    const options = buildWindowOptions('/app/out/preload/index.js', false);
    expect(options).toMatchObject({
      width: 1200,
      height: 800,
      show: false,
      frame: true,
      titleBarStyle: 'default',
      autoHideMenuBar: true,
      backgroundColor: '#f4f1ea',
    });
    expect(options.webPreferences).toMatchObject({
      preload: '/app/out/preload/index.js',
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
      devTools: false,
    });
  });

  it('opens developer tools only in development', () => {
    const development = buildWindowOptions('/preload.js', true);
    expect(development.webPreferences?.devTools).toBe(true);
  });

  it('returns frozen, mapped application information', () => {
    const info = createDesktopAppInfo({
      name: 'SE',
      version: '0.1.0',
      platform: 'win32',
    });
    expect(info).toEqual({
      name: 'SE',
      version: '0.1.0',
      platform: 'win32',
      shellStatus: 'ready',
    });
    expect(Object.isFrozen(info)).toBe(true);
    expect(
      createDesktopAppInfo({ name: 'SE', version: '1', platform: 'freebsd' }).platform,
    ).toBe('other');
  });
});
