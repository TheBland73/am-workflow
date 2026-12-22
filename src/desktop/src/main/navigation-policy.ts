import { fileURLToPath, pathToFileURL } from 'node:url';
import { resolve } from 'node:path';
import {
  DESKTOP_DEV_SERVER_URL,
  type DesktopRuntimeMode,
} from '@shared/desktop-contract';

export interface NavigationPolicy {
  readonly mode: DesktopRuntimeMode;
  readonly entryUrl: string;
  readonly entryFilePath: string | null;
}

function parseUrl(raw: string): URL | null {
  try {
    return new URL(raw);
  } catch {
    return null;
  }
}

export function normalizeEntryUrl(
  mode: DesktopRuntimeMode,
  rawEntry: string | undefined,
): string {
  if (mode === 'development') {
    const candidate = rawEntry === undefined ? null : parseUrl(rawEntry);
    if (candidate === null || candidate.href !== DESKTOP_DEV_SERVER_URL) {
      throw new Error(
        `Development renderer entry must be exactly ${DESKTOP_DEV_SERVER_URL}.`,
      );
    }
    return DESKTOP_DEV_SERVER_URL;
  }
  if (rawEntry === undefined || rawEntry.trim() === '') {
    throw new Error('Production renderer entry file is required.');
  }
  return pathToFileURL(resolve(rawEntry)).href;
}

export function createNavigationPolicy(
  mode: DesktopRuntimeMode,
  entryUrl: string,
): NavigationPolicy {
  const entry = parseUrl(entryUrl);
  if (entry === null) {
    throw new Error('Renderer entry URL is invalid.');
  }
  if (mode === 'development') {
    if (entry.href !== DESKTOP_DEV_SERVER_URL) {
      throw new Error(
        `Development renderer entry must be exactly ${DESKTOP_DEV_SERVER_URL}.`,
      );
    }
    return Object.freeze({
      mode,
      entryUrl: entry.href,
      entryFilePath: null,
    });
  }
  if (
    entry.protocol !== 'file:' ||
    entry.hostname !== '' ||
    entry.search !== '' ||
    entry.hash !== ''
  ) {
    throw new Error('Production renderer entry must be a plain local file URL.');
  }
  let entryFilePath: string;
  try {
    entryFilePath = fileURLToPath(entry);
  } catch {
    throw new Error('Production renderer entry file URL is invalid.');
  }
  return Object.freeze({
    mode,
    entryUrl: entry.href,
    entryFilePath: resolve(entryFilePath),
  });
}

function comparePath(filePath: string): string {
  const absolute = resolve(filePath);
  return process.platform === 'win32' ? absolute.toLowerCase() : absolute;
}

export function isAllowedNavigation(
  policy: NavigationPolicy,
  rawUrl: string,
): boolean {
  const candidate = parseUrl(rawUrl);
  if (candidate === null) {
    return false;
  }
  if (policy.mode === 'development') {
    return (
      candidate.protocol === 'http:' &&
      candidate.username === '' &&
      candidate.password === '' &&
      candidate.href === policy.entryUrl
    );
  }
  if (
    policy.entryFilePath === null ||
    candidate.protocol !== 'file:' ||
    candidate.hostname !== '' ||
    candidate.search !== '' ||
    candidate.hash !== ''
  ) {
    return false;
  }
  try {
    return comparePath(fileURLToPath(candidate)) === comparePath(policy.entryFilePath);
  } catch {
    return false;
  }
}
