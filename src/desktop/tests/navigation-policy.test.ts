import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { describe, expect, it } from 'vitest';
import { DESKTOP_DEV_SERVER_URL } from '@shared/desktop-contract';
import {
  createNavigationPolicy,
  createControlledNavigationPolicy,
  isAllowedNavigation,
  normalizeEntryUrl,
} from '../src/main/navigation-policy';

describe('desktop renderer entry policy', () => {
  it('accepts only the fixed loopback Vite origin in development', () => {
    expect(normalizeEntryUrl('development', DESKTOP_DEV_SERVER_URL)).toBe(
      DESKTOP_DEV_SERVER_URL,
    );
    expect(normalizeEntryUrl('development', 'http://127.0.0.1:5173')).toBe(
      DESKTOP_DEV_SERVER_URL,
    );
    for (const value of [
      undefined,
      '',
      'http://localhost:5173/',
      'http://127.0.0.1:5174/',
      'https://127.0.0.1:5173/',
      'http://user@127.0.0.1:5173/',
      'http://127.0.0.1:5173/other',
      'http://127.0.0.1:5173/?remote=1',
    ]) {
      expect(() => normalizeEntryUrl('development', value)).toThrow();
    }
  });

  it('allows only the exact development document and no query or hash variants', () => {
    const policy = createNavigationPolicy('development', DESKTOP_DEV_SERVER_URL);
    expect(isAllowedNavigation(policy, 'http://127.0.0.1:5173/')).toBe(true);
    for (const value of [
      'http://localhost:5173/',
      'http://127.0.0.1:5174/',
      'https://127.0.0.1:5173/',
      'http://127.0.0.1:5173/#/settings',
      'http://127.0.0.1:5173/?x=1',
      'http://127.0.0.1:5173/index.html',
      'http://user:pass@127.0.0.1:5173/',
      'file:///C:/Windows/System32/drivers/etc/hosts',
      'javascript:alert(1)',
      'not a url',
    ]) {
      expect(isAllowedNavigation(policy, value)).toBe(false);
    }
  });

  it('builds a plain file-URL policy for the built renderer only', () => {
    const indexFile = resolve('out/renderer/index.html');
    const entryUrl = normalizeEntryUrl('production', indexFile);
    expect(entryUrl).toBe(pathToFileURL(indexFile).href);
    expect(() => normalizeEntryUrl('production', undefined)).toThrow();
    expect(() => normalizeEntryUrl('production', 'https://example.test/')).not.toThrow();

    const policy = createNavigationPolicy('production', entryUrl);
    expect(policy.entryFilePath).toBe(indexFile);
    expect(isAllowedNavigation(policy, entryUrl)).toBe(true);
    const differentlyCased =
      process.platform === 'win32' ? entryUrl.toLowerCase() : entryUrl;
    expect(isAllowedNavigation(policy, differentlyCased)).toBe(true);
    for (const value of [
      `${entryUrl}?query=1`,
      `${entryUrl}#/settings`,
      `${entryUrl}.backup`,
      pathToFileURL(resolve('out/renderer/other.html')).href,
      'file://server/share/index.html',
      'http://127.0.0.1:5173/',
      'data:text/html,<h1>remote</h1>',
    ]) {
      expect(isAllowedNavigation(policy, value)).toBe(false);
    }
  });

  it('rejects non-file production documents and malformed entries', () => {
    for (const value of [
      'https://example.test/',
      'file://server/share/index.html',
      'file:///tmp/index.html?x=1',
      'file:///tmp/index.html#x',
      'not a url',
    ]) {
      expect(() => createNavigationPolicy('production', value)).toThrow();
    }
  });
});

describe('controlled app-service navigation policy', () => {
  it('accepts only the exact random loopback origin, its ticket bootstrap and read-only workbench entries', () => {
    const policy = createControlledNavigationPolicy('http://127.0.0.1:43123');
    expect(policy.controlledOrigin).toBe('http://127.0.0.1:43123');
    expect(policy.entryUrl).toBe('http://127.0.0.1:43123/');
    expect(isAllowedNavigation(policy, 'http://127.0.0.1:43123/')).toBe(true);
    expect(isAllowedNavigation(policy, 'http://127.0.0.1:43123/bootstrap?ticket=abc_DEF-123')).toBe(true);
    // Desktop start/switch-run use location.assign to these SPA entries (ticket-18 E2E defect fix).
    for (const path of ['/start', '/runs/run-1', '/runs/20261223T101010-abcd.e2e_1', '/run/run-1']) {
      expect(isAllowedNavigation(policy, `http://127.0.0.1:43123${path}`), path).toBe(true);
    }
    for (const value of [
      'http://127.0.0.1:43124/', 'http://localhost:43123/', 'https://127.0.0.1:43123/',
      'http://user@127.0.0.1:43123/', 'http://127.0.0.1:43123/api/runs', 'http://127.0.0.1:43123/assets/app.js',
      'http://127.0.0.1:43123/?x=1', 'http://127.0.0.1:43123/#/settings', 'http://127.0.0.1:43123/bootstrap',
      'http://127.0.0.1:43123/bootstrap?ticket=', 'http://127.0.0.1:43123/bootstrap?ticket=a&ticket=b',
      'http://127.0.0.1:43123/bootstrap?ticket=a&redirect=https://evil.test', 'file:///C:/Windows/win.ini',
      'https://evil.test/', 'javascript:alert(1)', 'not a url',
      'http://127.0.0.1:43123/runs/', 'http://127.0.0.1:43123/runs/a/b', 'http://127.0.0.1:43123/runs/..%2fapi',
      'http://127.0.0.1:43123/runs/run-1?x=1', 'http://127.0.0.1:43123/runs/run-1#tab',
      'http://127.0.0.1:43123/start?x=1', 'http://127.0.0.1:43123/start#x', 'http://127.0.0.1:43123/RUNS/run-1',
      'http://127.0.0.1:43123//runs/run-1', 'http://127.0.0.1:43123/runs/-bad',
    ]) {
      expect(isAllowedNavigation(policy, value), value).toBe(false);
    }
  });

  it('rejects non-loopback, path-bearing, credentialed or malformed controlled origins', () => {
    for (const value of ['http://0.0.0.0:43123', 'http://localhost:43123', 'https://127.0.0.1:43123', 'http://127.0.0.1', 'http://127.0.0.1:43123/path', 'http://127.0.0.1:43123/?x=1', 'http://u:p@127.0.0.1:43123', 'file:///tmp/index.html', 'not a url']) {
      expect(() => createControlledNavigationPolicy(value)).toThrow();
    }
  });
});
