/** HTTP 出口的基础设施：BASE、ApiError、request<T>()。 */

import type { StreamEvent } from "../types";

export const BASE = import.meta.env.VITE_API_BASE || "/api";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { ...(init.headers as Record<string, string>) };
  if (init.body) headers["Content-Type"] = "application/json";
  const resp = await fetch(`${BASE}${path}`, { ...init, headers });
  if (resp.status === 204) return undefined as T;
  const text = await resp.text();
  let data: unknown = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!resp.ok) {
    const detail = (data as { detail?: unknown })?.detail;
    const nested = detail && typeof detail === "object"
      ? (detail as { message?: unknown; code?: unknown })
      : null;
    const message = typeof detail === "string"
      ? detail
      : typeof nested?.message === "string"
        ? nested.message
        : text || resp.statusText;
    throw new ApiError(resp.status, message);
  }
  return data as T;
}

export type { StreamEvent };
