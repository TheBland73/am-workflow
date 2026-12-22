import type { RunDetail, RunSummary } from "../../../../shared/app-contract.ts";

/** Per-request controls understood by every RunDataPort implementation. */
export interface RunDataRequestOptions {
  readonly signal?: AbortSignal;
  readonly timeoutMs?: number;
}

export type RunDataErrorKind =
  | "missing"
  | "forbidden"
  | "network"
  | "timeout"
  | "aborted"
  | "http"
  | "invalid-response"
  | "malformed";

export interface RunDataError {
  readonly kind: RunDataErrorKind;
  readonly message: string;
  readonly status?: number;
  readonly code?: string;
}

export type RunDataResult<T> =
  | { readonly ok: true; readonly data: T }
  | { readonly ok: false; readonly error: RunDataError };

export interface DirectoryEntry {
  readonly name: string;
  readonly type: "file" | "dir";
}

export interface DirectoryListing {
  readonly path: string;
  readonly entries: readonly DirectoryEntry[];
}

export interface EventCursor {
  /** UTF-16 offset into events.jsonl, matching String.prototype.slice. */
  readonly offset: number;
}

export interface EventBatch {
  readonly text: string;
  readonly nextCursor: EventCursor;
  /** True when the cursor was unusable and text is a fresh full snapshot. */
  readonly reset: boolean;
}

export interface RunCapabilities {
  /** Server-owned flags. Missing or unknown flags are never enabled. */
  readonly flags: Readonly<Record<string, boolean>>;
}

export type { RunDetail, RunSummary };

/**
 * Platform-neutral read-only run data boundary. Modules and stores depend on
 * this interface, never on transport URLs, timers or window filesystem APIs.
 */
export interface RunDataPort {
  listRuns(options?: RunDataRequestOptions): Promise<RunDataResult<readonly RunSummary[]>>;
  getRun(runId: string, options?: RunDataRequestOptions): Promise<RunDataResult<RunDetail>>;
  getCapabilities(runId: string, options?: RunDataRequestOptions): Promise<RunDataResult<RunCapabilities>>;
  readText(runId: string, path: string, options?: RunDataRequestOptions): Promise<RunDataResult<string>>;
  readJson(runId: string, path: string, options?: RunDataRequestOptions): Promise<RunDataResult<unknown>>;
  listDirectory(runId: string, path: string, options?: RunDataRequestOptions): Promise<RunDataResult<DirectoryListing>>;
  readEvents(runId: string, cursor: EventCursor | null, options?: RunDataRequestOptions): Promise<RunDataResult<EventBatch>>;
}
