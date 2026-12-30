import { isRunId } from "../../../../shared/app-contract.ts";
import type { RunDataError } from "./types.ts";

/** The published run files, mirrored without any Node/filesystem dependency. */
export const RUN_DATA_TOP_FILES: ReadonlySet<string> = Object.freeze(new Set([
  "state.json",
  "graph.json",
  "events.jsonl",
  "layout.json",
  "manifest.json",
  "usage.json",
  "usage.jsonl",
]));

export const RUN_DATA_DIRECTORIES: readonly string[] = Object.freeze([
  "artifacts",
  "logs",
  "quarantine",
  "control/rejected",
  "targets",
  "evaluations",
  "acceptances",
]);

export function isValidRunId(value: unknown): value is string {
  return isRunId(value);
}

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  const prototype = Object.getPrototypeOf(value);
  return prototype === Object.prototype || prototype === null;
}

/**
 * Client-side mirror of the published run data whitelist. It rejects hidden
 * segments, traversal, alternate separators and anything outside the contract
 * before a request can be formed.
 */
export function isAllowedRunDataPath(value: unknown): value is string {
  if (typeof value !== "string" || value.length === 0 || value.length > 1024) return false;
  if (value.includes("\\") || value.includes("\0")) return false;
  const segments = value.split("/");
  if (segments.some((segment) => segment.length === 0 || segment.startsWith("."))) return false;
  if (RUN_DATA_TOP_FILES.has(value)) return true;
  return RUN_DATA_DIRECTORIES.some((directory) => value === directory || value.startsWith(`${directory}/`));
}

export function stripRunDataBom(text: string): string {
  return text.charCodeAt(0) === 0xfeff ? text.slice(1) : text;
}

export type ParseRunJsonResult =
  | { readonly ok: true; readonly value: unknown }
  | { readonly ok: false; readonly error: RunDataError };

export function parseRunJson(text: string): ParseRunJsonResult {
  try {
    return { ok: true, value: JSON.parse(stripRunDataBom(text)) as unknown };
  } catch (error) {
    return {
      ok: false,
      error: { kind: "malformed", message: error instanceof Error ? error.message : String(error) },
    };
  }
}

export { isPlainRecord };
