/** Run-scoped control queue port. It never writes run state or decides command semantics. */

export type InterventionCommand =
  | { readonly type: "pause"; readonly kill_running?: boolean }
  | { readonly type: "resume" }
  | { readonly type: "rerun-ticket"; readonly task_id: string }
  | { readonly type: "adjudicate"; readonly task_id: string; readonly decision: "accept" | "reject" | "retry"; readonly reason: string }
  | { readonly type: "evaluation-decision"; readonly evaluation_id: string; readonly decision: "accept" | "request_revision" | "terminate" | "retry_evaluation"; readonly reason: string; readonly required_changes: readonly string[] };

export type ControlOutcome =
  | { readonly kind: "submitted"; readonly status: 202; readonly file: string }
  | { readonly kind: "processed"; readonly status: 200; readonly message: string }
  | { readonly kind: "duplicate_pending"; readonly status: 409; readonly code: "DUPLICATE_PENDING"; readonly message: string }
  | { readonly kind: "sealed"; readonly status: 409; readonly code: string; readonly message: string }
  | { readonly kind: "rejected"; readonly status: 400 | 403; readonly code: string; readonly message: string }
  | { readonly kind: "failed"; readonly status: 500 | 401; readonly code: string; readonly message: string }
  | { readonly kind: "network"; readonly status: null; readonly message: string };

export interface ControlPort {
  submit(runId: string, command: InterventionCommand, idempotencyKey: string, options?: { readonly signal?: AbortSignal }): Promise<ControlOutcome>;
}

const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const RUN_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;

export function newControlKey(): string {
  const c = globalThis.crypto;
  if (c && typeof c.randomUUID === "function") return c.randomUUID().toLowerCase();
  const bytes = new Uint8Array(16);
  if (c && typeof c.getRandomValues === "function") c.getRandomValues(bytes);
  else for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

function object(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : null;
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function errorDetails(payload: unknown): { code: string; message: string } {
  const error = object(object(payload)?.error);
  return { code: text(error?.code), message: text(error?.message) };
}

/** One HTTP attempt. Caller owns retry/key/draft policy; this port never regenerates a key. */
export class HttpControlPort implements ControlPort {
  private readonly baseUrl: string;
  private readonly fetcher: typeof fetch;
  private readonly timeoutMs: number;

  constructor(options: { readonly baseUrl?: string; readonly fetcher?: typeof fetch; readonly timeoutMs?: number } = {}) {
    this.baseUrl = (options.baseUrl ?? "").replace(/\/+$/, "");
    this.fetcher = options.fetcher ?? globalThis.fetch.bind(globalThis);
    this.timeoutMs = options.timeoutMs ?? 15000;
  }

  async submit(runId: string, command: InterventionCommand, idempotencyKey: string, options: { readonly signal?: AbortSignal } = {}): Promise<ControlOutcome> {
    if (!RUN_ID.test(runId) || !UUID_V4.test(idempotencyKey)) {
      return { kind: "rejected", status: 400, code: "INVALID_REQUEST", message: "运行标识或幂等键形状不正确；未发送请求。" };
    }
    const controller = new AbortController();
    const abort = () => controller.abort();
    options.signal?.addEventListener("abort", abort, { once: true });
    if (options.signal?.aborted) controller.abort();
    const timer = setTimeout(abort, this.timeoutMs);
    let response: Response;
    try {
      response = await this.fetcher(`${this.baseUrl}/api/runs/${encodeURIComponent(runId)}/control`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", "Idempotency-Key": idempotencyKey, Accept: "application/json" },
        body: JSON.stringify(command),
        signal: controller.signal,
      });
    } catch (error) {
      return { kind: "network", status: null, message: error instanceof Error ? error.message : "网络请求失败" };
    } finally {
      clearTimeout(timer);
      options.signal?.removeEventListener("abort", abort);
    }
    let payload: unknown;
    try { payload = await response.json(); }
    catch { return { kind: "network", status: null, message: `HTTP ${response.status} 响应不是有效 JSON` }; }
    const record = object(payload);
    if (response.status === 202) {
      const file = text(record?.file);
      if (record?.ok === true && UUID_V4.test(file.replace(/\.json$/i, ""))) return { kind: "submitted", status: 202, file };
    } else if (response.status === 200 && record?.ok === true && record.status === "already_processed") {
      return { kind: "processed", status: 200, message: "此前已处理" };
    } else if (response.status === 409) {
      const detail = errorDetails(payload);
      if (detail.code === "DUPLICATE_PENDING") return { kind: "duplicate_pending", status: 409, code: "DUPLICATE_PENDING", message: detail.message };
      if (detail.code === "RUN_SEALED") return { kind: "sealed", status: 409, code: detail.code, message: detail.message };
    } else if (response.status === 400 || response.status === 403) {
      const detail = errorDetails(payload);
      return { kind: "rejected", status: response.status, code: detail.code || `HTTP_${response.status}`, message: detail.message || "服务拒绝该请求" };
    } else if (response.status >= 500 || response.status === 401) {
      const detail = errorDetails(payload);
      return { kind: "failed", status: response.status >= 500 ? 500 : 401, code: detail.code || `HTTP_${response.status}`, message: detail.message || "服务未能处理该请求" };
    }
    return { kind: "network", status: null, message: `服务返回未预期的响应（HTTP ${response.status}），未据此认定提交成功。` };
  }
}

export { HttpReceiptsPort, failureCode } from "./receipts.ts";
export type { ReceiptsPort } from "./receipts.ts";

/** Read only the orchestrator's rejection note for this attempt. Missing means no note yet. */
export async function readControlRejection(
  runId: string,
  key: string,
  options: { readonly baseUrl?: string; readonly fetcher?: typeof fetch } = {},
): Promise<{ readonly code: string; readonly message: string } | null> {
  if (!RUN_ID.test(runId) || !UUID_V4.test(key)) return null;
  const base = (options.baseUrl ?? "").replace(/\/+$/, "");
  const fetcher = options.fetcher ?? globalThis.fetch.bind(globalThis);
  try {
    const response = await fetcher(`${base}/api/runs/${encodeURIComponent(runId)}/data/control/rejected/${key.toLowerCase()}.reason.json`, { credentials: "include" });
    if (!response.ok) return null;
    const value = object(await response.json());
    const data = object(value?.data);
    let record = object(data?.code !== undefined ? data : value?.code !== undefined ? value : null);
    // The app service returns a RunDataPreview envelope: { kind, encoding, content }.
    // Parse the file text, while keeping direct JSON responses accepted for adapters/tests.
    if (!record && typeof data?.content === "string") {
      try { record = object(JSON.parse(data.content)); } catch { return null; }
    }
    const code = text(record?.code);
    return code ? { code, message: text(record?.message) || "编排器未附原因说明" } : null;
  } catch { return null; }
}
