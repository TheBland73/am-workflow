/** Browser client for application-local write receipts. Never sends control commands. */
import {
  isLocalReceipt,
  isLocalReceiptClear,
  isLocalReceiptLedger,
  type LocalReceipt,
  type LocalReceiptAction,
  type LocalReceiptClear,
  type LocalReceiptLedger,
} from "../../../../shared/local-receipts.ts";

export interface ReceiptsPort {
  read(runId: string, options?: { readonly signal?: AbortSignal }): Promise<LocalReceiptLedger>;
  recordClientFailure(
    runId: string,
    input: { readonly actionKey: string | null; readonly action: LocalReceiptAction; readonly code: string },
    options?: { readonly signal?: AbortSignal },
  ): Promise<LocalReceipt>;
  clear(runId: string, options?: { readonly signal?: AbortSignal }): Promise<LocalReceiptClear>;
}

const RUN_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
const FAILURE_CODES = new Set(["NETWORK_ERROR", "INVALID_RESPONSE", "REQUEST_TIMEOUT", "REQUEST_ABORTED"]);

/** The browser can only attest its own failed observation, never whether a command took effect. */
export function failureCode(outcome: { readonly kind: string; readonly message?: string }): string {
  if (outcome.kind !== "network") return "INVALID_RESPONSE";
  const message = (outcome.message ?? "").toLowerCase();
  if (message.includes("abort")) return "REQUEST_ABORTED";
  if (message.includes("timeout") || message.includes("timed out") || message.includes("超时")) return "REQUEST_TIMEOUT";
  if (message.includes("json") || message.includes("未预期")) return "INVALID_RESPONSE";
  return "NETWORK_ERROR";
}

function apiData(payload: unknown): unknown {
  if (typeof payload !== "object" || payload === null || Array.isArray(payload)) return null;
  const record = payload as Record<string, unknown>;
  return record.ok === true && "data" in record ? record.data : null;
}

/** HTTP receipts adapter. GET/POST/DELETE only; it has no method capable of submitting a control command. */
export class HttpReceiptsPort implements ReceiptsPort {
  private readonly baseUrl: string;
  private readonly fetcher: typeof fetch;
  private readonly timeoutMs: number;

  constructor(options: { readonly baseUrl?: string; readonly fetcher?: typeof fetch; readonly timeoutMs?: number } = {}) {
    this.baseUrl = (options.baseUrl ?? "").replace(/\/+$/, "");
    this.fetcher = options.fetcher ?? globalThis.fetch.bind(globalThis);
    this.timeoutMs = options.timeoutMs ?? 15000;
  }

  private async request(runId: string, init: RequestInit, options: { readonly signal?: AbortSignal } = {}): Promise<unknown> {
    if (!RUN_ID.test(runId)) throw new Error("运行标识形状不正确");
    const controller = new AbortController();
    const abort = () => controller.abort();
    options.signal?.addEventListener("abort", abort, { once: true });
    if (options.signal?.aborted) controller.abort();
    const timer = setTimeout(abort, this.timeoutMs);
    try {
      const response = await this.fetcher(`${this.baseUrl}/api/runs/${encodeURIComponent(runId)}/receipts`, {
        ...init,
        credentials: "include",
        headers: { Accept: "application/json", ...(init.headers as Record<string, string> | undefined) },
        signal: controller.signal,
      });
      let payload: unknown;
      try { payload = await response.json(); } catch { throw new Error(`读取本机回执响应失败（HTTP ${response.status}）`); }
      if (!response.ok) {
        const error = typeof payload === "object" && payload !== null && !Array.isArray(payload)
          ? (payload as Record<string, unknown>).error as Record<string, unknown> | undefined : undefined;
        const message = typeof error?.message === "string" ? error.message : `HTTP ${response.status}`;
        throw new Error(message);
      }
      return apiData(payload);
    } finally {
      clearTimeout(timer);
      options.signal?.removeEventListener("abort", abort);
    }
  }

  async read(runId: string, options: { readonly signal?: AbortSignal } = {}): Promise<LocalReceiptLedger> {
    const data = await this.request(runId, { method: "GET" }, options);
    if (!isLocalReceiptLedger(data)) throw new Error("本机回执响应格式不正确");
    return data;
  }

  async recordClientFailure(
    runId: string,
    input: { readonly actionKey: string | null; readonly action: LocalReceiptAction; readonly code: string },
    options: { readonly signal?: AbortSignal } = {},
  ): Promise<LocalReceipt> {
    const code = FAILURE_CODES.has(input.code) ? input.code : "NETWORK_ERROR";
    const data = await this.request(runId, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ outcome: "network_failure", code, actionKey: input.actionKey, action: input.action }),
    }, options);
    if (!isLocalReceipt(data)) throw new Error("本机回执响应格式不正确");
    return data;
  }

  async clear(runId: string, options: { readonly signal?: AbortSignal } = {}): Promise<LocalReceiptClear> {
    const data = await this.request(runId, { method: "DELETE" }, options);
    if (!isLocalReceiptClear(data)) throw new Error("本机回执清除响应格式不正确");
    return data;
  }
}
