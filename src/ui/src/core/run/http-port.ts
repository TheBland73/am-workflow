import {
  RUN_EVENT_PAGE_DEFAULT_BYTES, RUN_EVENT_PAGE_MAX_BYTES, RUN_PREVIEW_MAX_BYTES,
  isRunDataPreview, isRunDataResult, isRunDetail, isRunEventPage, isRunSummary,
} from "../../../../shared/app-contract.ts";
import { isAllowedRunDataPath, isPlainRecord, isValidRunId, parseRunJson } from "./paths.ts";
import type {
  DirectoryListing, EventBatch, EventCursor, RunCapabilities, RunDataError, RunDataPort, RunDataRequestOptions,
  RunDataPreview, RunDataResult, RunDetail, RunEventPage, RunEventPageOptions, RunPreviewOptions, RunSummary,
} from "./types.ts";

export interface HttpRunDataPortOptions {
  readonly baseUrl: string;
  readonly fetchImpl?: typeof fetch;
  readonly timeoutMs?: number;
  readonly credentials?: RequestCredentials;
}

const ok = <T,>(data: T): RunDataResult<T> => ({ ok: true, data });
const fail = (error: RunDataError): RunDataResult<never> => ({ ok: false, error });
function invalid(message: string): RunDataResult<never> { return fail({ kind: "invalid-response", message }); }

interface ErrorEnvelope { readonly code: string; readonly message: string }
function errorEnvelope(value: unknown): ErrorEnvelope | null {
  if (!isPlainRecord(value) || value.ok !== false || !isPlainRecord(value.error)) return null;
  const { code, message } = value.error;
  return typeof code === "string" && typeof message === "string" ? { code, message } : null;
}
function successEnvelope(value: unknown): value is { readonly ok: true; readonly data: unknown } {
  return isPlainRecord(value) && value.ok === true && Object.prototype.hasOwnProperty.call(value, "data")
    && Object.keys(value).every((key) => key === "ok" || key === "data");
}

/** Read-only HTTP adapter for the controlled local app service. */
export class HttpRunDataPort implements RunDataPort {
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;
  private readonly timeoutMs: number;
  private readonly credentials: RequestCredentials;

  constructor(options: HttpRunDataPortOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, "");
    this.fetchImpl = options.fetchImpl ?? globalThis.fetch.bind(globalThis);
    this.timeoutMs = options.timeoutMs ?? 8000;
    this.credentials = options.credentials ?? "same-origin";
  }

  private interpret(response: Response, text: string): RunDataResult<unknown> {
    let decoded: unknown;
    try { decoded = JSON.parse(text) as unknown; } catch { decoded = undefined; }
    const envelope = errorEnvelope(decoded);
    if (!response.ok) {
      const message = envelope?.message ?? `HTTP ${response.status}`;
      const code = envelope === null ? {} : { code: envelope.code };
      if (response.status === 401 || response.status === 403) return fail({ kind: "forbidden", message, ...code });
      if (response.status === 404) return fail({ kind: "missing", message, ...code });
      return fail({ kind: "http", status: response.status, message, ...code });
    }
    if (envelope !== null) {
      const kind = envelope.code === "NOT_FOUND" ? "missing"
        : envelope.code === "UNAUTHENTICATED" || envelope.code === "SESSION_EXPIRED" || envelope.code === "FORBIDDEN" ? "forbidden" : "http";
      return fail({ kind, status: response.status, code: envelope.code, message: envelope.message });
    }
    if (!successEnvelope(decoded)) return invalid(`HTTP ${response.status} 返回了无效的 API 信封`);
    return ok(decoded.data);
  }

  private async getEnvelope(url: string, options?: RunDataRequestOptions): Promise<RunDataResult<unknown>> {
    const caller = options?.signal;
    if (caller?.aborted) return fail({ kind: "aborted", message: "request aborted" });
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
      const request = Promise.resolve().then(() => this.fetchImpl(url, {
        method: "GET", headers: { Accept: "application/json" }, credentials: this.credentials, signal: controller.signal,
      }));
      response = await Promise.race([request, aborted]);
      text = await Promise.race([response.text(), aborted]);
    } catch (error) {
      if (abortReason === "timeout") return fail({ kind: "timeout", message: "读取运行数据超时" });
      if (abortReason === "caller") return fail({ kind: "aborted", message: "读取运行数据已取消" });
      return fail({ kind: "network", message: error instanceof Error ? error.message : String(error) });
    } finally {
      globalThis.clearTimeout(timer);
      caller?.removeEventListener("abort", onCallerAbort);
    }
    return this.interpret(response, text);
  }

  private dataUrl(runId: string, path: string): string {
    const encoded = path.split("/").map(encodeURIComponent).join("/");
    return `${this.baseUrl}/api/runs/${encodeURIComponent(runId)}/data/${encoded}`;
  }

  async listRuns(options?: RunDataRequestOptions): Promise<RunDataResult<readonly RunSummary[]>> {
    const result = await this.getEnvelope(`${this.baseUrl}/api/runs`, options);
    if (!result.ok) return result;
    if (!isPlainRecord(result.data) || !Array.isArray(result.data.runs) || !result.data.runs.every(isRunSummary)) {
      return invalid("runs 列表形状无效");
    }
    return ok(result.data.runs);
  }

  async getRun(runId: string, options?: RunDataRequestOptions): Promise<RunDataResult<RunDetail>> {
    if (!isValidRunId(runId)) return fail({ kind: "forbidden", message: "无效的 runId" });
    const result = await this.getEnvelope(`${this.baseUrl}/api/runs/${encodeURIComponent(runId)}`, options);
    if (!result.ok) return result;
    return isRunDetail(result.data) ? ok(result.data) : invalid("run 详情形状无效");
  }

  async getCapabilities(runId: string, _options?: RunDataRequestOptions): Promise<RunDataResult<RunCapabilities>> {
    if (!isValidRunId(runId)) return fail({ kind: "forbidden", message: "无效的 runId" });
    return ok({ flags: {} });
  }

  async readText(runId: string, path: string, options?: RunDataRequestOptions): Promise<RunDataResult<string>> {
    if (!isValidRunId(runId) || !isAllowedRunDataPath(path)) return fail({ kind: "forbidden", message: "路径不在运行数据白名单内" });
    const result = await this.getEnvelope(this.dataUrl(runId, path), options);
    if (!result.ok) return result;
    if (!isRunDataResult(result.data) || result.data.kind !== "file") return invalid("预期读取文件，但响应不是文件数据");
    return ok(result.data.content);
  }

  async readJson(runId: string, path: string, options?: RunDataRequestOptions): Promise<RunDataResult<unknown>> {
    const result = await this.readText(runId, path, options);
    if (!result.ok) return result;
    const parsed = parseRunJson(result.data);
    return parsed.ok ? ok(parsed.value) : fail(parsed.error);
  }

  async listDirectory(runId: string, path: string, options?: RunDataRequestOptions): Promise<RunDataResult<DirectoryListing>> {
    const root = path === "";
    if (!isValidRunId(runId) || (!root && !isAllowedRunDataPath(path))) {
      return fail({ kind: "forbidden", message: "路径不在运行数据白名单内" });
    }
    const result = await this.getEnvelope(this.dataUrl(runId, path), options);
    if (!result.ok) return result;
    if (!isRunDataResult(result.data) || result.data.kind !== "directory") return invalid("预期读取目录，但响应不是目录数据");
    return ok({ path: result.data.path, entries: result.data.entries });
  }

  async readEvents(runId: string, cursor: EventCursor | null, options?: RunDataRequestOptions): Promise<RunDataResult<EventBatch>> {
    if (!isValidRunId(runId)) return fail({ kind: "forbidden", message: "无效的 runId" });
    const result = await this.getEnvelope(this.dataUrl(runId, "events.jsonl"), options);
    if (!result.ok) return result;
    if (!isRunDataResult(result.data) || result.data.kind !== "file") return invalid("预期读取事件文件，但响应不是文件数据");
    const text = result.data.content;
    const offset = cursor?.offset;
    const nextCursor: EventCursor = { offset: text.length };
    if (cursor === null || typeof offset !== "number" || !Number.isSafeInteger(offset) || offset < 0 || offset > text.length) {
      return ok({ text, nextCursor, reset: true });
    }
    return ok({ text: text.slice(offset), nextCursor, reset: false });
  }

  async readEventPage(runId: string, options?: RunEventPageOptions): Promise<RunDataResult<RunEventPage>> {
    const before = options?.before ?? null;
    const limit = options?.limitBytes ?? RUN_EVENT_PAGE_DEFAULT_BYTES;
    if (!isValidRunId(runId) || (before !== null && (!Number.isSafeInteger(before) || before < 0))
      || !Number.isSafeInteger(limit) || limit < 1 || limit > RUN_EVENT_PAGE_MAX_BYTES) {
      return fail({ kind: "forbidden", message: "无效的事件页参数" });
    }
    const cursor = before === null ? "" : `&before=${before}`;
    const result = await this.getEnvelope(`${this.dataUrl(runId, "events.jsonl")}?view=event-page&limitBytes=${limit}${cursor}`, options);
    if (!result.ok) return result;
    return isRunEventPage(result.data) ? ok(result.data) : invalid("事件分页响应形状无效");
  }

  async readFilePreview(runId: string, path: string, options?: RunPreviewOptions): Promise<RunDataResult<RunDataPreview>> {
    const limit = options?.limitBytes ?? RUN_PREVIEW_MAX_BYTES;
    if (!isValidRunId(runId) || !isAllowedRunDataPath(path)) return fail({ kind: "forbidden", message: "路径不在运行数据白名单内" });
    if (!Number.isSafeInteger(limit) || limit < 1 || limit > RUN_PREVIEW_MAX_BYTES) return fail({ kind: "forbidden", message: "无效的预览字节上限" });
    const result = await this.getEnvelope(`${this.dataUrl(runId, path)}?view=preview&limitBytes=${limit}`, options);
    if (!result.ok) return result;
    return isRunDataPreview(result.data) ? ok(result.data) : invalid("文件预览响应形状无效");
  }
}
