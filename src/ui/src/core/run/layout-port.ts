import { isValidRunId } from "./paths.ts";

export interface RunLayoutPosition {
  readonly x: number;
  readonly y: number;
}

export interface RunLayoutDocument {
  readonly viewport: { readonly x: number; readonly y: number; readonly zoom: number };
  readonly nodes: Readonly<Record<string, RunLayoutPosition>>;
}

export type RunLayoutErrorKind = "forbidden" | "not-found" | "sealed" | "invalid" | "network" | "timeout" | "aborted" | "http";

export interface RunLayoutError {
  readonly kind: RunLayoutErrorKind;
  readonly message: string;
  readonly status?: number;
  readonly code?: string;
}

export type RunLayoutSaveResult =
  | { readonly ok: true }
  | { readonly ok: false; readonly error: RunLayoutError };

export interface RunLayoutWriteOptions {
  readonly signal?: AbortSignal;
  readonly timeoutMs?: number;
}

/** Presentation layout is a separate write capability from the read-only data port. */
export interface RunLayoutWriter {
  saveLayout(runId: string, layout: RunLayoutDocument, options?: RunLayoutWriteOptions): Promise<RunLayoutSaveResult>;
}

export interface HttpRunLayoutPortOptions {
  readonly baseUrl: string;
  readonly fetchImpl?: typeof fetch;
  readonly timeoutMs?: number;
  readonly credentials?: RequestCredentials;
}

const fail = (error: RunLayoutError): RunLayoutSaveResult => ({ ok: false, error });

function envelope(value: unknown): { code: string; message: string } | null {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return null;
  const record = value as Record<string, unknown>;
  if (record.ok !== false || typeof record.error !== "object" || record.error === null) return null;
  const error = record.error as Record<string, unknown>;
  return typeof error.code === "string" && typeof error.message === "string" ? { code: error.code, message: error.message } : null;
}

/** HTTP adapter for PUT /api/runs/:id/layout; it never pretends a failed write succeeded. */
export class HttpRunLayoutPort implements RunLayoutWriter {
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;
  private readonly timeoutMs: number;
  private readonly credentials: RequestCredentials;

  constructor(options: HttpRunLayoutPortOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, "");
    this.fetchImpl = options.fetchImpl ?? globalThis.fetch.bind(globalThis);
    this.timeoutMs = options.timeoutMs ?? 8000;
    this.credentials = options.credentials ?? "same-origin";
  }

  async saveLayout(runId: string, layout: RunLayoutDocument, options?: RunLayoutWriteOptions): Promise<RunLayoutSaveResult> {
    if (!isValidRunId(runId)) return fail({ kind: "forbidden", message: "无效的 runId" });
    const caller = options?.signal;
    if (caller?.aborted) return fail({ kind: "aborted", message: "保存布局已取消" });
    let abortReason: "caller" | "timeout" | null = null;
    let rejectAbort: (reason: Error) => void = () => undefined;
    const aborted = new Promise<never>((_resolve, reject) => { rejectAbort = reject; });
    const controller = new AbortController();
    const abort = (reason: "caller" | "timeout"): void => {
      if (abortReason !== null) return;
      abortReason = reason;
      const error = new Error(reason === "timeout" ? "request timed out" : "request aborted");
      rejectAbort(error);
      controller.abort(error);
    };
    const onCallerAbort = (): void => abort("caller");
    caller?.addEventListener("abort", onCallerAbort, { once: true });
    const timer = globalThis.setTimeout(() => abort("timeout"), Math.max(0, options?.timeoutMs ?? this.timeoutMs));
    let response: Response;
    let text: string;
    try {
      const request = Promise.resolve().then(() => this.fetchImpl(
        `${this.baseUrl}/api/runs/${encodeURIComponent(runId)}/layout`,
        {
          method: "PUT",
          headers: { Accept: "application/json", "Content-Type": "application/json" },
          credentials: this.credentials,
          signal: controller.signal,
          body: JSON.stringify({ viewport: layout.viewport, nodes: layout.nodes }),
        },
      ));
      response = await Promise.race([request, aborted]);
      text = await Promise.race([response.text(), aborted]);
    } catch (error) {
      if (abortReason === "timeout") return fail({ kind: "timeout", message: "保存布局超时" });
      if (abortReason === "caller") return fail({ kind: "aborted", message: "保存布局已取消" });
      return fail({ kind: "network", message: error instanceof Error ? error.message : String(error) });
    } finally {
      globalThis.clearTimeout(timer);
      caller?.removeEventListener("abort", onCallerAbort);
    }
    let decoded: unknown;
    try { decoded = text.length > 0 ? JSON.parse(text) as unknown : undefined; } catch { decoded = undefined; }
    const apiError = envelope(decoded);
    if (response.ok) {
      if (apiError !== null) return fail({ kind: "http", status: response.status, code: apiError.code, message: apiError.message });
      return { ok: true };
    }
    const message = apiError?.message ?? `HTTP ${response.status}`;
    const code = apiError?.code;
    if (apiError?.code === "RUN_SEALED") return fail({ kind: "sealed", status: response.status, code, message });
    if (response.status === 400) return fail({ kind: "invalid", status: response.status, code, message });
    if (response.status === 401 || response.status === 403) return fail({ kind: "forbidden", status: response.status, code, message });
    if (response.status === 404) return fail({ kind: "not-found", status: response.status, code, message });
    return fail({ kind: "http", status: response.status, code, message });
  }
}
