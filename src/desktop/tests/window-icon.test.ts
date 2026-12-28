import { existsSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { resolveWindowIconPath } from '../src/main/window-icon';

describe('desktop window icon path', () => {
  it('resolves the branded Windows icon from source resources for dev and start launches', () => {
    const desktopRoot = resolve(import.meta.dirname, '..');
    const mainDir = resolve(desktopRoot, 'out', 'main');
    const iconPath = resolveWindowIconPath(mainDir, 'C:/packaged/resources', false, 'win32');
    expect(iconPath).toBe(resolve(desktopRoot, 'resources', 'icon.ico'));
    expect(existsSync(iconPath)).toBe(true);
  });

  it('resolves the copied icon from process.resourcesPath in packaged builds', () => {
    expect(resolveWindowIconPath('C:/app/resources/app.asar/out/main', 'C:/app/resources', true, 'win32')).toBe(
      resolve('C:/app/resources', 'icon.ico'),
    );
    expect(resolveWindowIconPath('/app/resources/app.asar/out/main', '/app/resources', true, 'linux')).toBe(
      resolve('/app/resources', 'icon.png'),
    );
  });

  it('uses the png asset outside Windows', () => {
    expect(resolveWindowIconPath('/repo/src/desktop/out/main', '/unused', false, 'linux')).toBe(
      resolve('/repo/src/desktop', 'resources', 'icon.png'),
    );
  });
});
