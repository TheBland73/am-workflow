import { describe, expect, it } from 'vitest';
import { createDesktopAppInfo } from '../src/main/app-info';
import { buildWindowOptions } from '../src/main/window-options';

describe('desktop window configuration', () => {
  it('hides the title bar behind a native overlay and keeps every Electron isolation baseline', () => {
    const options = buildWindowOptions('/app/out/preload/index.js', false, '/app/resources/icon.ico');
    expect(options).toMatchObject({
      width: 1200,
      height: 800,
      show: false,
      frame: true,
      icon: '/app/resources/icon.ico',
      titleBarStyle: 'hidden',
      autoHideMenuBar: true,
      backgroundColor: '#f5f5f7',
    });
    expect(options.titleBarOverlay).toEqual({
      color: '#f5f5f7',
      symbolColor: '#1d1d1f',
      height: 40,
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
    const development = buildWindowOptions('/preload.js', true, '/preload-icon.ico');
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
