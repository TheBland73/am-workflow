/** Fetch helpers for the local page server (spec-ui §2, §5.3): unified errors + timeout. */

export type ApiErrorKind = "http" | "network" | "timeout" | "parse";
export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly status: number | null;
  readonly code: string | null;
  constructor(message: string, options: { kind: ApiErrorKind; status?: number | null; code?: string | null }) {
    super(message);
    this.name = "ApiError";
    this.kind = options.kind;
    this.status = options.status ?? null;
    this.code = options.code ?? null;
  }
}
export interface ApiOptions { baseUrl?: string; timeoutMs?: number; }
export interface DirEntry { name: string; type: "dir" | "file"; }
export interface RawResponse { status: number; ok: boolean; text: string; payload: unknown; }
const DEFAULT_TIMEOUT_MS = 5000;

function stripBom(text: string): string { return text.charCodeAt(0) === 0xfeff ? text.slice(1) : text; }
export function dataUrl(path: string, baseUrl = ""): string {
  const base = baseUrl.replace(/\/+$/, "");
  const clean = path.replace(/^\/+/, "").replace(/\/+$/, "");
  return `${base}/data/${clean}`;
}
function parseJsonSafe(text: string): unknown {
  try { return JSON.parse(stripBom(text)); } catch { return undefined; }
}

export async function requestRaw(url: string, init: RequestInit, timeoutMs = DEFAULT_TIMEOUT_MS): Promise<RawResponse> {
  // In jsdom, DOM AbortSignal is not an undici AbortSignal; race a timer instead of passing `signal`.
  let timer: ReturnType<typeof setTimeout> | undefined;
  let timedOut = false;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      timedOut = true;
      reject(new ApiError(`request timed out: ${url}`, { kind: "timeout" }));
    }, timeoutMs);
  });
  let response: Response;
  try {
    response = await Promise.race([fetch(url, init), timeout]);
  } catch (error) {
    if (timedOut || error instanceof ApiError) {
      throw error instanceof ApiError ? error : new ApiError(`request timed out: ${url}`, { kind: "timeout" });
    }
    throw new ApiError(`network error: ${url}`, { kind: "network" });
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
  let text = "";
  try { text = await response.text(); } catch { text = ""; }
  return { status: response.status, ok: response.ok, text, payload: parseJsonSafe(text) };
}

export function httpError(response: RawResponse, url: string): ApiError {
  const error = (response.payload as { error?: { code?: unknown; message?: unknown } } | undefined)?.error;
  const code = typeof error?.code === "string" ? error.code : null;
  const message = typeof error?.message === "string" ? error.message : `HTTP ${response.status}: ${url}`;
  return new ApiError(message, { kind: "http", status: response.status, code });
}

export async function getText(path: string, options: ApiOptions = {}): Promise<string> {
  const url = dataUrl(path, options.baseUrl);
  const response = await requestRaw(url, { method: "GET" }, options.timeoutMs);
  if (!response.ok) throw httpError(response, url);
  return response.text;
}

export async function getJson<T = unknown>(path: string, options: ApiOptions = {}): Promise<T> {
  const url = dataUrl(path, options.baseUrl);
  const response = await requestRaw(url, { method: "GET" }, options.timeoutMs);
  if (!response.ok) throw httpError(response, url);
  try {
    return JSON.parse(stripBom(response.text)) as T;
  } catch {
    throw new ApiError(`invalid JSON: ${url}`, { kind: "parse" });
  }
}

export async function getDir(path: string, options: ApiOptions = {}): Promise<DirEntry[]> {
  const clean = path.replace(/^\/+/, "").replace(/\/+$/, "");
  const url = `${dataUrl(clean, options.baseUrl)}/`;
  const response = await requestRaw(url, { method: "GET" }, options.timeoutMs);
  if (!response.ok) throw httpError(response, url);
  const entries = (response.payload as { entries?: unknown } | undefined)?.entries;
  if (!Array.isArray(entries)) throw new ApiError(`invalid directory payload: ${url}`, { kind: "parse" });
  return entries
    .filter((entry): entry is { name: string; type?: unknown } =>
      typeof entry === "object" && entry !== null && typeof (entry as { name?: unknown }).name === "string")
    .map((entry) => ({ name: entry.name, type: entry.type === "dir" ? "dir" : "file" }));
}
