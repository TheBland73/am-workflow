/** Allow-listed diagnostics export builder. Nothing is uploaded; sanitization happens before delivery. */
import {
  DIAGNOSTICS_MAX_ERRORS,
  DIAGNOSTICS_SCHEMA_VERSION,
  isDiagnosticsBundle,
  type DiagnosticErrorEntry,
  type DiagnosticsAbout,
  type DiagnosticsBundle,
} from '../../shared/diagnostics-contract.ts';
import type { CapabilityItem, EnvironmentCheck, EnvironmentSnapshot } from '../../shared/environment-contract.ts';

export interface ErrorLog {
  record(scope: string, error: unknown): void;
  entries(): readonly DiagnosticErrorEntry[];
}

function messageOf(error: unknown): string {
  if (error instanceof Error) return error.message;
  return typeof error === 'string' ? error : '未知错误';
}

export function createErrorLog(options: { limit?: number; now?: () => number } = {}): ErrorLog {
  const limit = options.limit ?? DIAGNOSTICS_MAX_ERRORS;
  const now = options.now ?? Date.now;
  const entries: DiagnosticErrorEntry[] = [];
  return {
    record(scope: string, error: unknown): void {
      const entry: DiagnosticErrorEntry = {
        at: new Date(now()).toISOString(),
        scope: scope.slice(0, 60),
        message: messageOf(error).slice(0, 800),
      };
      entries.push(entry);
      if (entries.length > limit) entries.splice(0, entries.length - limit);
    },
    entries: () => entries.slice(),
  };
}

export interface SanitizeContext {
  readonly homeDir?: string;
}

/** Remove secrets and user-home prefixes from free text. Errs on the side of over-redaction. */
export function sanitizeText(value: string, context: SanitizeContext = {}): string {
  let text = value;
  const home = context.homeDir;
  if (home !== undefined && home.length > 2) {
    const escaped = home.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/\\\\/g, '[\\\\/]');
    text = text.replace(new RegExp(escaped, 'gi'), '<USER_HOME>');
  }
  text = text.replace(/[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s"'<>]+/gi, '<USER_HOME>');
  text = text.replace(/\/(?:home|Users)\/[^/\s"'<>]+/g, '<USER_HOME>');
  text = text.replace(/\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b/g, '[REDACTED_TOKEN]');
  text = text.replace(/\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{8,}\b/g, '[REDACTED_KEY]');
  text = text.replace(/\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}\b|\bgithub_pat_[A-Za-z0-9_]{16,}\b/g, '[REDACTED_TOKEN]');
  text = text.replace(/\bxox[baprs]-[A-Za-z0-9-]{10,}\b/g, '[REDACTED_TOKEN]');
  text = text.replace(/\bAKIA[0-9A-Z]{16}\b/g, '[REDACTED_KEY]');
  text = text.replace(/\b(Bearer)\s+[A-Za-z0-9._~+/=-]{8,}/gi, '$1 [REDACTED_TOKEN]');
  text = text.replace(/([a-z][a-z0-9+.-]*:\/\/)[^/\s:@]+:[^/\s@]+@/gi, '$1[REDACTED_CREDENTIALS]@');
  text = text.replace(/\b(api[_-]?key|token|secret|password|passwd|authorization|access[_-]?key)(\s*[:=]\s*)("[^"]*"|'[^']*'|[^\s,;]+)/gi, '$1$2[REDACTED]');
  text = text.replace(/("[^"]*(?:password|passwd|secret|token|api[_-]?key|authorization|access[_-]?key)[^"]*"\s*:\s*)("[^"]*"|[^\s,;}]+)/gi, '$1"[REDACTED]"');
  // Environment variables have arbitrary names; redact any shell-style or JSON-style assignment,
  // even when the name contains none of the well-known credential words above.
  text = text.replace(/\b([A-Z][A-Z0-9_]{2,})(\s*=\s*)("[^"]*"|'[^']*'|[^\s,;]+)/g, '$1$2[REDACTED_ENV]');
  text = text.replace(/("([A-Z][A-Z0-9_]{2,})"\s*:\s*)("[^"]*"|[^\s,;}]+)/g, '$1"[REDACTED_ENV]"');
  return text;
}

function sanitizeOptional(value: string | null, context: SanitizeContext, max = 500): string | null {
  if (value === null) return null;
  return sanitizeText(value, context).slice(0, max);
}

function sanitizeCheck(check: EnvironmentCheck, context: SanitizeContext): EnvironmentCheck {
  return {
    id: check.id,
    label: sanitizeText(check.label, context).slice(0, 80),
    group: check.group,
    required: check.required === true,
    status: check.status,
    summary: sanitizeText(check.summary, context).slice(0, 200),
    detail: sanitizeText(check.detail, context).slice(0, 480),
    version: sanitizeOptional(check.version, context, 160),
    location: sanitizeOptional(check.location, context, 320),
    hint: sanitizeOptional(check.hint, context, 300),
    checkedAt: sanitizeText(check.checkedAt, context).slice(0, 40),
  };
}

function sanitizeSnapshot(snapshot: EnvironmentSnapshot, context: SanitizeContext): EnvironmentSnapshot {
  return {
    state: snapshot.state,
    readiness: snapshot.readiness,
    checkedAt: sanitizeOptional(snapshot.checkedAt, context, 40),
    startedAt: sanitizeOptional(snapshot.startedAt, context, 40),
    durationMs: typeof snapshot.durationMs === 'number' && Number.isFinite(snapshot.durationMs) ? snapshot.durationMs : null,
    checks: snapshot.checks.slice(0, 32).map((check) => sanitizeCheck(check, context)),
  };
}

function sanitizeAbout(about: DiagnosticsAbout, context: SanitizeContext): DiagnosticsAbout {
  return {
    name: sanitizeText(about.name, context).slice(0, 80),
    version: sanitizeText(about.version, context).slice(0, 60),
    platform: sanitizeText(about.platform, context).slice(0, 40),
    buildChannel: sanitizeText(about.buildChannel, context).slice(0, 40),
    runtime: {
      electron: sanitizeOptional(about.runtime.electron, context, 40),
      chromium: sanitizeOptional(about.runtime.chromium, context, 40),
      node: sanitizeText(about.runtime.node, context).slice(0, 40),
    },
    dataDir: sanitizeOptional(about.dataDir, context, 300),
    logDir: sanitizeOptional(about.logDir, context, 300),
  };
}

export interface DiagnosticsSources {
  readonly about: () => DiagnosticsAbout;
  readonly environment: () => EnvironmentSnapshot;
  readonly capabilities: () => readonly CapabilityItem[];
  readonly errors: ErrorLog;
  readonly homeDir?: string;
  readonly now?: () => number;
}

export function createDiagnosticsExporter(sources: DiagnosticsSources): { exportBundle(): DiagnosticsBundle } {
  const now = sources.now ?? Date.now;
  return {
    exportBundle(): DiagnosticsBundle {
      const context: SanitizeContext = { homeDir: sources.homeDir };
      const about = sanitizeAbout(sources.about(), context);
      const environment = sanitizeSnapshot(sources.environment(), context);
      const capabilities = sources.capabilities().slice(0, 48).map((item) => ({
        id: sanitizeText(item.id, context).slice(0, 80),
        label: sanitizeText(item.label, context).slice(0, 120),
        active: item.active === true,
        detail: sanitizeText(item.detail, context).slice(0, 200),
      }));
      const recentErrors = sources.errors.entries().slice(-DIAGNOSTICS_MAX_ERRORS).map((entry) => ({
        at: sanitizeText(entry.at, context).slice(0, 40),
        scope: sanitizeText(entry.scope, context).slice(0, 60),
        message: sanitizeText(entry.message, context).slice(0, 500),
      }));
      const bundle: DiagnosticsBundle = {
        schemaVersion: DIAGNOSTICS_SCHEMA_VERSION,
        generatedAt: new Date(now()).toISOString(),
        about,
        environment,
        capabilities,
        recentErrors,
      };
      if (!isDiagnosticsBundle(bundle)) throw new Error('diagnostic bundle exceeded the allow-listed size limit');
      return bundle;
    },
  };
}
