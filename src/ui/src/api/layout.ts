/** PUT /layout client and layout.json read helper (spec-ui §6). */

import { ApiError, getText, requestRaw, type ApiOptions } from "./client";

export interface LayoutPutResult {
  kind: "saved" | "invalid" | "sealed" | "failed" | "error";
  status: number | null; code: string | null; message: string | null;
}

export async function fetchLayoutText(options: ApiOptions = {}): Promise<string | null> {
  try {
    return await getText("layout.json", options);
  } catch (error) {
    if (error instanceof ApiError && error.kind === "http" && error.status === 404) return null;
    throw error;
  }
}

export async function putLayout(layout: unknown, options: ApiOptions = {}): Promise<LayoutPutResult> {
  const base = (options.baseUrl ?? "").replace(/\/+$/, "");
  let response;
  try {
    response = await requestRaw(
      `${base}/layout`,
      { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(layout) },
      options.timeoutMs,
    );
  } catch (error) {
    return { kind: "error", status: null, code: error instanceof ApiError ? error.kind : null, message: error instanceof Error ? error.message : "request failed" };
  }
  const error = (response.payload as { error?: { code?: unknown; message?: unknown } } | undefined)?.error;
  const code = typeof error?.code === "string" ? error.code : null;
  const message = typeof error?.message === "string" ? error.message : null;
  if (response.status === 204) return { kind: "saved", status: 204, code: null, message: null };
  if (response.status === 400) return { kind: "invalid", status: 400, code, message };
  if (response.status === 409) return { kind: code === "RUN_SEALED" ? "sealed" : "error", status: 409, code, message };
  if (response.status === 500) return { kind: "failed", status: 500, code, message };
  return { kind: "error", status: response.status, code, message };
}
