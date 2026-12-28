import { resolve } from 'node:path';

/**
 * Resolve the branded window icon for both source launches (dev/start) and packaged builds.
 * Source builds resolve from the built main entry (src/desktop/out/main) so the icon also
 * works when the main bundle is hosted outside the desktop package (for example smoke harness).
 * In packaged builds electron-builder copies resources/icon.* beside app.asar via extraResources.
 */
export function resolveWindowIconPath(
  mainDir: string,
  resourcesPath: string,
  isPackaged: boolean,
  platform: NodeJS.Platform = process.platform,
): string {
  const fileName = platform === 'win32' ? 'icon.ico' : 'icon.png';
  return isPackaged
    ? resolve(resourcesPath, fileName)
    : resolve(mainDir, '../../resources', fileName);
}
