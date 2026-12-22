import { ENVIRONMENT_CHECK_IDS } from './environment-contract.ts';
import type { EnvironmentSnapshot } from './environment-contract.ts';
import type { CapabilityItem } from './environment-contract.ts';

/** Allow-listed, already sanitized diagnostic bundle. Nothing else may leave the app. */
export const DIAGNOSTICS_SCHEMA_VERSION = 1 as const;
export const DIAGNOSTICS_MAX_BYTES = 256 * 1024;
export const DIAGNOSTICS_MAX_ERRORS = 20;

export interface DiagnosticErrorEntry {
  readonly at: string;
  readonly scope: string;
  readonly message: string;
}

export interface DiagnosticsRuntimeVersions {
  readonly electron: string | null;
  readonly chromium: string | null;
  readonly node: string;
}

export interface DiagnosticsAbout {
  readonly name: string;
  readonly version: string;
  readonly platform: string;
  readonly buildChannel: string;
  readonly runtime: DiagnosticsRuntimeVersions;
  readonly dataDir: string | null;
  readonly logDir: string | null;
}

export interface DiagnosticsBundle {
  readonly schemaVersion: typeof DIAGNOSTICS_SCHEMA_VERSION;
  readonly generatedAt: string;
  readonly about: DiagnosticsAbout;
  readonly environment: EnvironmentSnapshot;
  readonly capabilities: readonly CapabilityItem[];
  readonly recentErrors: readonly DiagnosticErrorEntry[];
}

export const DIAGNOSTICS_TOP_LEVEL_KEYS = ['schemaVersion', 'generatedAt', 'about', 'environment', 'capabilities', 'recentErrors'] as const;

const ABOUT_KEYS = ['name', 'version', 'platform', 'buildChannel', 'runtime', 'dataDir', 'logDir'] as const;
const RUNTIME_KEYS = ['electron', 'chromium', 'node'] as const;
const ENVIRONMENT_KEYS = ['state', 'readiness', 'checkedAt', 'startedAt', 'durationMs', 'checks'] as const;
const CHECK_KEYS = ['id', 'label', 'group', 'required', 'status', 'summary', 'detail', 'version', 'location', 'hint', 'checkedAt'] as const;
const CAPABILITY_KEYS = ['id', 'label', 'active', 'detail'] as const;
const ERROR_KEYS = ['at', 'scope', 'message'] as const;
const ENVIRONMENT_STATES = ['unchecked', 'checking', 'checked'] as const;
const READINESS_VALUES = ['unchecked', 'checking', 'ready', 'warning', 'blocked', 'unknown'] as const;
const CHECK_GROUPS = ['required', 'optional', 'credentials'] as const;
const CHECK_STATUSES = ['ready', 'warning', 'fail', 'unknown'] as const;
const MAX_CHECKS = 32;
const MAX_CAPABILITIES = 48;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function hasExactKeys(record: Record<string, unknown>, keys: readonly string[]): boolean {
  const own = Object.keys(record);
  return own.length === keys.length && keys.every((key) => Object.prototype.hasOwnProperty.call(record, key));
}

function isString(value: unknown): value is string {
  return typeof value === 'string';
}

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === 'string';
}

function isOneOf<T extends string>(value: unknown, allowed: readonly T[]): value is T {
  return typeof value === 'string' && (allowed as readonly string[]).includes(value);
}

function hasExactRecord(value: unknown, keys: readonly string[]): value is Record<string, unknown> {
  return isRecord(value) && hasExactKeys(value, keys);
}

function isEnvironmentCheck(value: unknown): boolean {
  if (!hasExactRecord(value, CHECK_KEYS)) return false;
  return isOneOf(value.id, ENVIRONMENT_CHECK_IDS)
    && isString(value.label)
    && isOneOf(value.group, CHECK_GROUPS)
    && typeof value.required === 'boolean'
    && isOneOf(value.status, CHECK_STATUSES)
    && isString(value.summary)
    && isString(value.detail)
    && isNullableString(value.version)
    && isNullableString(value.location)
    && isNullableString(value.hint)
    && isString(value.checkedAt);
}

function isCapabilityItem(value: unknown): boolean {
  return hasExactRecord(value, CAPABILITY_KEYS)
    && isString(value.id)
    && isString(value.label)
    && typeof value.active === 'boolean'
    && isString(value.detail);
}

function isErrorEntry(value: unknown): boolean {
  return hasExactRecord(value, ERROR_KEYS)
    && isString(value.at)
    && isString(value.scope)
    && isString(value.message);
}

function isRuntimeVersions(value: unknown): boolean {
  return hasExactRecord(value, RUNTIME_KEYS)
    && isNullableString(value.electron)
    && isNullableString(value.chromium)
    && isString(value.node);
}

function isAbout(value: unknown): boolean {
  if (!hasExactRecord(value, ABOUT_KEYS)) return false;
  return isString(value.name)
    && isString(value.version)
    && isString(value.platform)
    && isString(value.buildChannel)
    && isRuntimeVersions(value.runtime)
    && isNullableString(value.dataDir)
    && isNullableString(value.logDir);
}

function isEnvironment(value: unknown): boolean {
  if (!hasExactRecord(value, ENVIRONMENT_KEYS)) return false;
  if (!isOneOf(value.state, ENVIRONMENT_STATES) || !isOneOf(value.readiness, READINESS_VALUES)) return false;
  if (!isNullableString(value.checkedAt) || !isNullableString(value.startedAt)) return false;
  if (value.durationMs !== null && (typeof value.durationMs !== 'number' || !Number.isFinite(value.durationMs) || value.durationMs < 0)) return false;
  return Array.isArray(value.checks)
    && value.checks.length <= MAX_CHECKS
    && value.checks.every(isEnvironmentCheck);
}

/** Main-process guard used again at the IPC boundary before a native save. */
export function isDiagnosticsBundle(value: unknown): value is DiagnosticsBundle {
  if (!hasExactRecord(value, DIAGNOSTICS_TOP_LEVEL_KEYS)) return false;
  try {
    if (value.schemaVersion !== DIAGNOSTICS_SCHEMA_VERSION || typeof value.generatedAt !== 'string') return false;
    if (!isAbout(value.about) || !isEnvironment(value.environment)) return false;
    if (!Array.isArray(value.capabilities) || !Array.isArray(value.recentErrors)) return false;
    if (value.capabilities.length > MAX_CAPABILITIES || value.recentErrors.length > DIAGNOSTICS_MAX_ERRORS) return false;
    if (!value.capabilities.every(isCapabilityItem) || !value.recentErrors.every(isErrorEntry)) return false;
    return new TextEncoder().encode(JSON.stringify(value)).byteLength <= DIAGNOSTICS_MAX_BYTES;
  } catch {
    return false;
  }
}
