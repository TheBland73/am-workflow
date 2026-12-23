import { fileURLToPath, pathToFileURL } from 'node:url';
import { resolve } from 'node:path';
import {
  DESKTOP_DEV_SERVER_URL,
  type DesktopRuntimeMode,
} from '@shared/desktop-contract';
import { isRunId } from '@shared/app-contract';

export interface NavigationPolicy {
  readonly mode: DesktopRuntimeMode;
  readonly entryUrl: string;
  readonly entryFilePath: string | null;
  /** Non-null only for the V2-05 controlled loopback application service. */
  readonly controlledOrigin: string | null;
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
      controlledOrigin: null,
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
    controlledOrigin: null,
  });
}

/**
 * Navigation policy for the random-port controlled service. Only the root
 * document, the one-time bootstrap route and the controlled service's own
 * read-only workbench entries (`/start`, `/runs/:runId`, `/run/:runId`) on
 * that exact origin are allowed. API, asset and unknown paths stay blocked.
 */
export function createControlledNavigationPolicy(origin: string): NavigationPolicy {
  const parsed = parseUrl(origin);
  if (
    parsed === null ||
    parsed.protocol !== 'http:' ||
    parsed.hostname !== '127.0.0.1' ||
    parsed.port === '' ||
    parsed.username !== '' ||
    parsed.password !== '' ||
    parsed.pathname !== '/' ||
    parsed.search !== '' ||
    parsed.hash !== ''
  ) {
    throw new Error('Controlled renderer origin must be a plain loopback HTTP origin.');
  }
  const normalized = parsed.origin;
  return Object.freeze({
    mode: 'production',
    entryUrl: `${normalized}/`,
    entryFilePath: null,
    controlledOrigin: normalized,
  });
}

function comparePath(filePath: string): string {
  const absolute = resolve(filePath);
  return process.platform === 'win32' ? absolute.toLowerCase() : absolute;
}

/** Mirrors the app service's client-side entries; ids use the shared run-id contract. */
function isControlledWorkbenchEntry(candidate: URL): boolean {
  if (candidate.pathname === '/' || candidate.pathname === '/start') return true;
  const match = /^\/runs?\/([^/]+)\/?$/.exec(candidate.pathname);
  if (match === null) return false;
  try {
    return isRunId(decodeURIComponent(match[1] ?? ''));
  } catch {
    return false;
  }
}

export function isAllowedNavigation(
  policy: NavigationPolicy,
  rawUrl: string,
): boolean {
  const candidate = parseUrl(rawUrl);
  if (candidate === null) {
    return false;
  }
  if (policy.controlledOrigin !== null) {
    if (candidate.origin !== policy.controlledOrigin || candidate.username !== '' || candidate.password !== '') {
      return false;
    }
    if (candidate.search === '' && candidate.hash === '' && isControlledWorkbenchEntry(candidate)) {
      return true;
    }
    if (candidate.hash !== '') return false;
    const keys = [...candidate.searchParams.keys()];
    return (
      candidate.pathname === '/bootstrap' &&
      keys.length === 1 &&
      keys[0] === 'ticket' &&
      (candidate.searchParams.get('ticket') ?? '') !== ''
    );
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
