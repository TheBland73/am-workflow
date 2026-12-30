import { resolve } from 'node:path';

export interface DesktopRuntimePaths {
  readonly runsDir: string;
  readonly assetsDir: string;
}

/** Resolve resources from the built main entry (`src/desktop/out/main`). */
export function resolveDesktopRuntimePaths(appDir: string, runsOverride: string | undefined): DesktopRuntimePaths {
  const hasOverride = runsOverride !== undefined && runsOverride.trim() !== '';
  return Object.freeze({
    runsDir: hasOverride ? resolve(runsOverride) : resolve(appDir, '../../../../runs'),
    assetsDir: resolve(appDir, '../../../ui/dist'),
  });
}
