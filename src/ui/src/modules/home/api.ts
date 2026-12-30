import type { RunDetail, RunStatus, RunSummary, RunsList } from "../../../../shared/app-contract";
import type { EnvironmentSnapshot } from "../../../../shared/environment-contract";
import { isEnvironmentSnapshot, UNCHECKED_ENVIRONMENT } from "../../../../shared/environment-contract";
import type { RunsSourceSnapshot } from "../../../../shared/runs-source-contract";
import { isRunsSourceSnapshot } from "../../../../shared/runs-source-contract";
import type {
  ResumeExistingResult,
  SupervisorNotice,
  SupervisorOperationResult,
  SupervisorSnapshot,
} from "../../../../shared/supervisor-contract";
import { isRuntimeCapabilities, isSupervisionRecord } from "../../../../shared/supervisor-contract";
import { AppApiError, apiRequest } from "../../shell/preferences";

const RUN_STATUS_KEYS: readonly RunStatus[] = ["running", "paused", "needs_human", "completed", "failed", "unknown"];
const NOTICE_KINDS: readonly SupervisorNotice["kind"][] = ["prior_run_alive", "prior_run_interrupted", "ownership_unconfirmed"];

/** Typed failure for a home payload that does not match the shared contract. */
export class HomeContractError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "HomeContractError";
  }
}

function badPayload(what: string): never {
  throw new HomeContractError(`服务返回的${what}格式异常，请稍后重试或重新加载。`);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

function parseRunSummary(value: unknown): RunSummary {
  if (!isRecord(value)) badPayload("运行记录");
  const { projectName, runId, status, createdAt, updatedAt, pending } = value;
  if (typeof projectName !== "string" || typeof runId !== "string") badPayload("运行记录");
  if (typeof status !== "string" || !RUN_STATUS_KEYS.includes(status as RunStatus)) badPayload("运行记录");
  if (!isNullableString(createdAt) || !isNullableString(updatedAt) || typeof pending !== "boolean") badPayload("运行记录");
  return { projectName, runId, status: status as RunStatus, createdAt, updatedAt, pending };
}

/** Validate the list payload field by field so the page never renders raw unknowns. */
export function parseRunsList(value: unknown): RunsList {
  if (!isRecord(value) || !Array.isArray(value.runs)) badPayload("运行记录");
  return { runs: value.runs.map((item) => parseRunSummary(item)) };
}

/** Run detail shares the summary prefix; Home only reads that prefix and passes the payload through. */
export function parseRunDetail(value: unknown): RunDetail {
  const summary = parseRunSummary(value);
  if (!isRecord(value) || typeof value.sealed !== "boolean") badPayload("运行详情");
  return { ...(value as unknown as RunDetail), ...summary };
}

/** Validate the environment snapshot (shared guard) and never fall back to a synthetic "ready". */
export function parseEnvironmentSnapshot(value: unknown): EnvironmentSnapshot {
  if (!isEnvironmentSnapshot(value)) badPayload("环境检查结果");
  return value;
}

function parseNotice(value: unknown): SupervisorNotice {
  if (!isRecord(value)) badPayload("运行层提醒");
  const { kind, supervisionId, projectPath, runId, actionable, message } = value;
  if (typeof kind !== "string" || !NOTICE_KINDS.includes(kind as SupervisorNotice["kind"])) badPayload("运行层提醒");
  if (typeof supervisionId !== "string" || typeof projectPath !== "string" || !isNullableString(runId)) badPayload("运行层提醒");
  if (typeof actionable !== "boolean" || typeof message !== "string") badPayload("运行层提醒");
  return { kind: kind as SupervisorNotice["kind"], supervisionId, projectPath, runId, actionable, message };
}

/** Validate the supervisor snapshot: capabilities, evidence, records and notices. */
export function parseSupervisorSnapshot(value: unknown): SupervisorSnapshot {
  if (!isRecord(value)) badPayload("运行层状态");
  const { capabilities, evidence, records, notices } = value;
  if (!isRuntimeCapabilities(capabilities)) badPayload("运行层状态");
  if (!isRecord(evidence) || typeof evidence.adapter !== "string" || typeof evidence.probedAt !== "string" || typeof evidence.detail !== "string") {
    badPayload("运行层状态");
  }
  if (!Array.isArray(records) || !records.every((record) => isSupervisionRecord(record))) badPayload("运行层状态");
  if (!Array.isArray(notices)) badPayload("运行层状态");
  return {
    capabilities,
    evidence: { adapter: evidence.adapter, probedAt: evidence.probedAt, detail: evidence.detail },
    records: records as SupervisorSnapshot["records"],
    notices: notices.map((notice) => parseNotice(notice)),
  };
}

export function parseResumeResult(value: unknown): ResumeExistingResult {
  if (!isRecord(value) || value.resumed !== true || typeof value.runId !== "string" || typeof value.adapter !== "string" || typeof value.detail !== "string") {
    badPayload("继续运行结果");
  }
  return { resumed: true, runId: value.runId, adapter: value.adapter, detail: value.detail };
}

export function parseSupervisorOperationResult(value: unknown): SupervisorOperationResult {
  if (!isRecord(value) || !isSupervisionRecord(value.supervision) || typeof value.confirmed !== "boolean") {
    badPayload("停止操作结果");
  }
  return { supervision: value.supervision, confirmed: value.confirmed };
}

export function parseRunsSource(value: unknown): RunsSourceSnapshot {
  if (!isRunsSourceSnapshot(value)) badPayload("运行记录来源");
  return value;
}

/** Client for the home view. Every call goes through the host HTTP API; nothing is inferred locally. */
export interface HomeApi {
  runs(): Promise<RunsList>;
  runsSource(): Promise<RunsSourceSnapshot>;
  selectRunsSource(path: string): Promise<RunsSourceSnapshot>;
  resetRunsSource(): Promise<RunsSourceSnapshot>;
  runDetail(runId: string): Promise<RunDetail>;
  environment(): Promise<EnvironmentSnapshot>;
  /** Ask the host to run a fresh check; returns the current snapshot (possibly still checking). */
  checkEnvironment(): Promise<EnvironmentSnapshot>;
  /** Resolves null only when the host reports that no supervisor is attached (404). */
  supervisor(): Promise<SupervisorSnapshot | null>;
  resume(runId: string): Promise<ResumeExistingResult>;
  stop(supervisionId: string, force: boolean): Promise<SupervisorOperationResult>;
}

export function createHomeApi(): HomeApi {
  return {
    async runs() {
      return parseRunsList(await apiRequest<unknown>("/api/runs"));
    },
    async runsSource() {
      return parseRunsSource(await apiRequest<unknown>("/api/runs-source"));
    },
    async selectRunsSource(path) {
      return parseRunsSource(await apiRequest<unknown>("/api/runs-source", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path }),
      }));
    },
    async resetRunsSource() {
      return parseRunsSource(await apiRequest<unknown>("/api/runs-source", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reset: true }),
      }));
    },
    async runDetail(runId) {
      return parseRunDetail(await apiRequest<unknown>(`/api/runs/${encodeURIComponent(runId)}`));
    },
    async environment() {
      return parseEnvironmentSnapshot(await apiRequest<unknown>("/api/environment"));
    },
    async checkEnvironment() {
      return parseEnvironmentSnapshot(
        await apiRequest<unknown>("/api/environment/check", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }),
      );
    },
    async supervisor() {
      try {
        return parseSupervisorSnapshot(await apiRequest<unknown>("/api/supervisor"));
      } catch (error) {
        if (error instanceof AppApiError && (error.status === 404 || error.code === "SUPERVISOR_NOT_FOUND" || error.code === "NOT_FOUND")) {
          return null;
        }
        throw error;
      }
    },
    async resume(runId) {
      // Resume is a supervisor operation: the host only accepts it under /api/supervisor/runs/:id/resume.
      return parseResumeResult(
        await apiRequest<unknown>(`/api/supervisor/runs/${encodeURIComponent(runId)}/resume`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: "{}",
        }),
      );
    },
    async stop(supervisionId, force) {
      return parseSupervisorOperationResult(
        await apiRequest<unknown>(`/api/supervisor/processes/${encodeURIComponent(supervisionId)}/stop`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ force }),
        }),
      );
    },
  };
}

export { AppApiError, UNCHECKED_ENVIRONMENT };

/** Human-readable failure text; server messages are shown verbatim. */
export function describeFailure(error: unknown, fallback: string): string {
  if (error instanceof AppApiError) return error.message;
  if (error instanceof HomeContractError) return error.message;
  if (error instanceof Error && error.message.trim() !== "") return error.message;
  return fallback;
}
