import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { describe, expect, it } from 'vitest';
import { DESKTOP_DEV_SERVER_URL } from '@shared/desktop-contract';
import {
  createNavigationPolicy,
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
