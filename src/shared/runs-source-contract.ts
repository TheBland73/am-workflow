/**
 * Shared contract for choosing where the local workspace reads run records.
 * This preference is independent from run data and from project settings.
 */

export const RUNS_SOURCE_RECENT_LIMIT = 6 as const;
export const RUNS_SOURCE_MAX_PATH_LENGTH = 4096 as const;

export interface RunsSourceSnapshot {
  readonly currentPath: string;
  readonly defaultPath: string;
  readonly isDefault: boolean;
  readonly recentPaths: readonly string[];
  readonly notice: string | null;
}

export type RunsSourceChange =
  | { readonly reset: true }
  | { readonly path: string };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isSourcePath(value: unknown): value is string {
  return typeof value === "string"
    && value.trim().length > 0
    && value.length <= RUNS_SOURCE_MAX_PATH_LENGTH
    && !value.includes("\0");
}

export function isRunsSourceSnapshot(value: unknown): value is RunsSourceSnapshot {
  if (!isRecord(value)) return false;
  return isSourcePath(value.currentPath)
    && isSourcePath(value.defaultPath)
    && typeof value.isDefault === "boolean"
    && Array.isArray(value.recentPaths)
    && value.recentPaths.length <= RUNS_SOURCE_RECENT_LIMIT
    && value.recentPaths.every(isSourcePath)
    && (value.notice === null || typeof value.notice === "string");
}

/** Strict body parser shared by the HTTP boundary and its tests. */
export function parseRunsSourceChange(value: unknown): RunsSourceChange | null {
  if (!isRecord(value)) return null;
  if (value.reset === true && !("path" in value)) return { reset: true };
  if ("reset" in value || !isSourcePath(value.path)) return null;
  return { path: value.path.trim() };
}
