import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { resolveDesktopRuntimePaths } from '../src/main/runtime-paths';

describe('desktop runtime resource paths', () => {
  const appDir = resolve('fixture-repo', 'src', 'desktop', 'out', 'main');

  it('resolves the repository runs root and built UI without an override', () => {
    expect(resolveDesktopRuntimePaths(appDir, undefined)).toEqual({
      runsDir: resolve('fixture-repo', 'runs'),
      assetsDir: resolve('fixture-repo', 'src', 'ui', 'dist'),
    });
    expect(resolveDesktopRuntimePaths(appDir, '   ')).toEqual(resolveDesktopRuntimePaths(appDir, undefined));
  });

  it('uses an explicit absolute runs directory when supplied', () => {
    const override = resolve('isolated-runs');
    expect(resolveDesktopRuntimePaths(appDir, override).runsDir).toBe(override);
    expect(Object.isFrozen(resolveDesktopRuntimePaths(appDir, override))).toBe(true);
  });
});
