/** POST /control client (spec-ui §5): always a fresh UUIDv4 key, structured outcomes. */

import { ApiError, requestRaw, type ApiOptions } from "./client";

export type ControlCommand =
  | { type: "pause"; kill_running?: boolean }
  | { type: "resume" }
  | { type: "rerun-ticket"; task_id: string }
  | { type: "adjudicate"; task_id: string; decision: "accept" | "reject" | "retry"; reason: string }
  | { type: "evaluation-decision"; evaluation_id: string; decision: "accept" | "request_revision" | "terminate" | "retry_evaluation"; reason: string; required_changes: string[] }
  | { type: "resolve-human"; task_id: string; node_id: string; action: "approve" | "reject" | "supplement"; reason: string; role: string; input?: string; actor?: string };

export type ControlResultKind = "submitted" | "processed" | "duplicate_pending" | "rejected" | "failed" | "sealed" | "error";
export interface ControlResult {
  kind: ControlResultKind; status: number | null; ok: boolean;
  code: string | null; message: string | null; file: string | null;
}

export function newIdempotencyKey(): string {
  const cryptoObj = globalThis.crypto;
  if (cryptoObj && typeof cryptoObj.randomUUID === "function") return cryptoObj.randomUUID().toLowerCase();
  const bytes = new Uint8Array(16);
  if (cryptoObj && typeof cryptoObj.getRandomValues === "function") cryptoObj.getRandomValues(bytes);
  else for (let index = 0; index < 16; index += 1) bytes[index] = Math.floor(Math.random() * 256);
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

function errorDetails(payload: unknown): { code: string | null; message: string | null } {
  const error = (payload as { error?: { code?: unknown; message?: unknown } } | undefined)?.error;
  return {
    code: typeof error?.code === "string" ? error.code : null,
    message: typeof error?.message === "string" ? error.message : null,
  };
}

export async function postControl(
  command: ControlCommand,
  options: ApiOptions & { idempotencyKey?: string } = {},
): Promise<ControlResult> {
  const key = options.idempotencyKey ?? newIdempotencyKey();
  const base = (options.baseUrl ?? "").replace(/\/+$/, "");
  let response;
  try {
    response = await requestRaw(
      `${base}/control`,
      { method: "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": key }, body: JSON.stringify(command) },
      options.timeoutMs,
    );
  } catch (error) {
    return { kind: "error", status: null, ok: false, code: error instanceof ApiError ? error.kind : null, message: error instanceof Error ? error.message : "request failed", file: null };
  }
  const { code, message } = errorDetails(response.payload);
  const fileValue = (response.payload as { file?: unknown } | undefined)?.file;
  const file = typeof fileValue === "string" ? fileValue : null;
  if (response.status === 202) return { kind: "submitted", status: 202, ok: true, code: null, message: null, file };
  if (response.status === 200) return { kind: "processed", status: 200, ok: true, code, message, file: null };
  if (response.status === 409) {
    const kind = code === "RUN_SEALED" ? "sealed" : code === "DUPLICATE_PENDING" ? "duplicate_pending" : "error";
    return { kind, status: 409, ok: false, code, message, file: null };
  }
  if (response.status === 400) return { kind: "rejected", status: 400, ok: false, code, message, file: null };
  if (response.status === 500) return { kind: "failed", status: 500, ok: false, code, message, file: null };
  return { kind: "error", status: response.status, ok: false, code, message, file: null };
}
