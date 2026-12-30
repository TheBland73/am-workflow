/**
 * V2-05 frozen contract shared by the Electron main process, the controlled
 * local app service and the UI. Keep this module free of Node/DOM APIs so all
 * three runtimes can import the same field names, parsers and error codes.
 */

export const APP_API_VERSION = 1 as const;
export const APP_API_PREFIX = '/api' as const;
export const APP_BOOTSTRAP_PATH = '/bootstrap' as const;
export const APP_SESSION_COOKIE = 'se_session' as const;
export const APP_WRITE_BODY_LIMIT_BYTES: number = 1024 * 1024;
export const APP_BOOTSTRAP_TICKET_TTL_MS: number = 30_000;
export const APP_SESSION_TTL_MS: number = 8 * 60 * 60 * 1000;

export const APP_ERROR_STATUS = {
  BAD_REQUEST: 400,
  UNAUTHENTICATED: 401,
  SESSION_EXPIRED: 401,
  FORBIDDEN: 403,
  NOT_FOUND: 404,
  CONFLICT: 409,
  SUPERVISOR_CONFLICT: 409,
  SUPERVISOR_PROCESS_LOST: 409,
  CAPABILITY_UNAVAILABLE: 409,
  PREFLIGHT_BLOCKED: 409,
  SUPERVISOR_NOT_FOUND: 404,
  RUN_SEALED: 409,
  PAYLOAD_TOO_LARGE: 413,
  UNSUPPORTED_MEDIA_TYPE: 415,
  INTERNAL_ERROR: 500,
} as const;

export type AppErrorCode = keyof typeof APP_ERROR_STATUS;

export interface ApiError {
  readonly ok: false;
  readonly error: {
    readonly code: AppErrorCode;
    readonly message: string;
  };
}

export interface ApiSuccess<T> {
  readonly ok: true;
  readonly data: T;
}

export type ApiResult<T> = ApiSuccess<T> | ApiError;

export type AppPlatform = 'win32' | 'darwin' | 'linux' | 'other';

export interface AppInfo {
  readonly name: string;
  readonly version: string;
  readonly platform: AppPlatform;
  readonly apiVersion: typeof APP_API_VERSION;
}

export const RUN_STATUSES = [
  'running',
  'paused',
  'needs_human',
  'completed',
  'failed',
] as const;

export type RunStatus = (typeof RUN_STATUSES)[number] | 'unknown';

export interface RunSummary {
  readonly projectName: string;
  readonly runId: string;
  readonly status: RunStatus;
  readonly createdAt: string | null;
  readonly updatedAt: string | null;
  readonly pending: boolean;
}

export interface RunsList {
  readonly runs: readonly RunSummary[];
}

export interface RunRoleMetadata {
  readonly role: string;
  readonly model: string | null;
  readonly executor: string | null;
}

export interface RunEvaluationMetadata {
  readonly cycleId: string | null;
  readonly policyVersion: string | null;
  readonly templateVersion: string | null;
  readonly checklistVersion: string | null;
  readonly maxRevisions: number | null;
}

export interface RunManifestMetadata {
  readonly roles: readonly RunRoleMetadata[];
  readonly versions: Readonly<Record<string, string>>;
  readonly evaluation: RunEvaluationMetadata | null;
}

export interface RunStateMetadata {
  readonly seq: number | null;
  readonly status: RunStatus;
  readonly taskCount: number;
  readonly ticketCount: number;
  readonly pendingCount: number;
}

export interface RunDetail extends RunSummary {
  readonly sealed: boolean;
  readonly manifest: RunManifestMetadata | null;
  readonly state: RunStateMetadata | null;
}

export interface RunDataDirectoryEntry {
  readonly name: string;
  readonly type: 'file' | 'dir';
}

export interface RunDataFile {
  readonly path: string;
  readonly kind: 'file';
  readonly contentType: string;
  readonly encoding: 'utf8';
  readonly content: string;
}

export interface RunDataDirectory {
  readonly path: string;
  readonly kind: 'directory';
  readonly entries: readonly RunDataDirectoryEntry[];
}

export type RunDataResult = RunDataFile | RunDataDirectory;

/** Bounded, read-only views used by the timeline and evidence workspace. */
export const RUN_PREVIEW_MAX_BYTES = 65_536 as const;
export const RUN_EVENT_PAGE_MAX_BYTES = 32_768 as const;
export const RUN_EVENT_PAGE_DEFAULT_BYTES = 16_384 as const;
export type RunPreviewState = 'text' | 'binary' | 'undecodable';
export interface RunDataPreview {
  readonly path: string;
  readonly kind: 'preview';
  readonly contentType: string;
  readonly byteLength: number;
  readonly bytesRead: number;
  readonly limitBytes: number;
  readonly state: RunPreviewState;
  readonly text: string | null;
  readonly truncated: boolean;
}
export interface RunEventPage {
  readonly path: 'events.jsonl';
  readonly kind: 'event-page';
  readonly text: string;
  readonly byteLength: number;
  readonly startOffset: number;
  readonly endOffset: number;
  readonly nextBefore: number | null;
  readonly reset: boolean;
}
const isByteCount = (value: unknown): value is number =>
  typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
export function isRunDataPreview(value: unknown): value is RunDataPreview {
  if (!isPlainObject(value) || !hasOnlyKeys(value, ['path', 'kind', 'contentType', 'byteLength', 'bytesRead', 'limitBytes', 'state', 'text', 'truncated'])) return false;
  if (typeof value.path !== 'string' || value.kind !== 'preview' || typeof value.contentType !== 'string') return false;
  if (!isByteCount(value.byteLength) || !isByteCount(value.bytesRead) || !isByteCount(value.limitBytes) || value.limitBytes < 1 || value.limitBytes > RUN_PREVIEW_MAX_BYTES) return false;
  if (value.bytesRead > value.byteLength || value.bytesRead > value.limitBytes || typeof value.truncated !== 'boolean' || value.truncated !== (value.bytesRead < value.byteLength)) return false;
  if (!['text', 'binary', 'undecodable'].includes(value.state as string)) return false;
  return value.state === 'text' ? typeof value.text === 'string' : value.text === null;
}
export function isRunEventPage(value: unknown): value is RunEventPage {
  if (!isPlainObject(value) || !hasOnlyKeys(value, ['path', 'kind', 'text', 'byteLength', 'startOffset', 'endOffset', 'nextBefore', 'reset'])) return false;
  if (value.path !== 'events.jsonl' || value.kind !== 'event-page' || typeof value.text !== 'string' || typeof value.reset !== 'boolean') return false;
  if (!isByteCount(value.byteLength) || !isByteCount(value.startOffset) || !isByteCount(value.endOffset)) return false;
  if (value.startOffset > value.endOffset || value.endOffset > value.byteLength) return false;
  if (value.nextBefore !== null && (!isByteCount(value.nextBefore) || value.nextBefore !== value.startOffset)) return false;
  return value.startOffset > 0 ? value.nextBefore === value.startOffset : value.nextBefore === null;
}

/** Project-scoped checks shown before starting and enforced again by the start route. */
export interface PreflightRequest {
  readonly projectPath: string;
}

export function parsePreflightRequest(body: unknown): ParseResult<PreflightRequest> {
  if (!isPlainObject(body) || !hasOnlyKeys(body, ['projectPath']) || !isNonEmptyString(body.projectPath)) return { ok: false, code: 'INVALID_BODY' };
  return { ok: true, value: { projectPath: body.projectPath } };
}

export const PREFLIGHT_CATEGORIES = ['project', 'config', 'runtime', 'tools', 'output', 'supervisor'] as const;
export type PreflightCategory = (typeof PREFLIGHT_CATEGORIES)[number];

export interface PreflightCheck {
  readonly id: string;
  readonly category: PreflightCategory;
  readonly level: 'pass' | 'warn' | 'block';
  readonly reason: string;
  readonly hint: string | null;
}

export interface ResumableRun {
  readonly runId: string;
  readonly status: RunStatus;
  readonly updatedAt: string | null;
}

export interface PreflightResult {
  /** Canonical project directory when it exists; otherwise the submitted path. */
  readonly projectPath: string;
  readonly ready: boolean;
  readonly checks: readonly PreflightCheck[];
  readonly resumableRuns: readonly ResumableRun[];
  readonly checkedAt: string;
}

/** Request for the real start route. Retries carry the same Idempotency-Key header. */
export interface StartRunRequest {
  readonly projectPath: string;
  readonly idea: string;
}

export interface StartRunResult {
  readonly run: RunSummary;
}

/** Frozen request for the later stop route (not executed here). */
export interface StopRunRequest {
  readonly runId: string;
  readonly force: boolean;
}

export interface StopRunResult {
  readonly runId: string;
  readonly accepted: true;
}

export interface PauseCommand {
  readonly type: 'pause';
  readonly kill_running: boolean;
}

export interface ResumeCommand {
  readonly type: 'resume';
}

export interface RerunTicketCommand {
  readonly type: 'rerun-ticket';
  readonly task_id: string;
}

export type AdjudicateDecision = 'accept' | 'reject' | 'retry';

export interface AdjudicateCommand {
  readonly type: 'adjudicate';
  readonly task_id: string;
  readonly decision: AdjudicateDecision;
  readonly reason: string;
}

export type EvaluationDecision = 'accept' | 'request_revision' | 'terminate' | 'retry_evaluation';

export interface EvaluationDecisionCommand {
  readonly type: 'evaluation-decision';
  readonly evaluation_id: string;
  readonly decision: EvaluationDecision;
  readonly reason: string;
  readonly required_changes: readonly string[];
}

export type HumanCommand =
  | PauseCommand
  | ResumeCommand
  | RerunTicketCommand
  | AdjudicateCommand
  | EvaluationDecisionCommand;

export interface HumanCommandRequest {
  readonly command: HumanCommand;
  readonly idempotencyKey: string;
}

export interface HumanCommandResult {
  readonly command: HumanCommand;
  readonly status: 'accepted' | 'already_processed';
}

export type ParseResult<T> =
  | { readonly ok: true; readonly value: T }
  | { readonly ok: false; readonly code: 'INVALID_BODY' | 'INVALID_TYPE' };

export function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim() !== '';
}

function hasOnlyKeys(value: Record<string, unknown>, keys: readonly string[]): boolean {
  return Object.keys(value).every((key) => keys.includes(key));
}

const RUN_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;

export function isRunId(value: unknown): value is string {
  return typeof value === 'string' && RUN_ID_PATTERN.test(value);
}

export function isRunStatus(value: unknown): value is RunStatus {
  return value === 'unknown' || (RUN_STATUSES as readonly unknown[]).includes(value);
}

export function isAppErrorCode(value: unknown): value is AppErrorCode {
  return typeof value === 'string' && Object.prototype.hasOwnProperty.call(APP_ERROR_STATUS, value);
}

export function appErrorStatus(code: AppErrorCode): number {
  return APP_ERROR_STATUS[code];
}

export function makeApiError(code: AppErrorCode, message: string): ApiError {
  return { ok: false, error: { code, message } };
}

export function makeApiSuccess<T>(data: T): ApiSuccess<T> {
  return { ok: true, data };
}

export function isAppInfo(value: unknown): value is AppInfo {
  if (!isPlainObject(value)) return false;
  return (
    isNonEmptyString(value.name) &&
    isNonEmptyString(value.version) &&
    ['win32', 'darwin', 'linux', 'other'].includes(value.platform as string) &&
    value.apiVersion === APP_API_VERSION
  );
}

function hasRunSummaryFields(value: unknown): value is RunSummary {
  if (!isPlainObject(value)) return false;
  return (
    isNonEmptyString(value.projectName) &&
    isRunId(value.runId) &&
    isRunStatus(value.status) &&
    (value.createdAt === null || typeof value.createdAt === 'string') &&
    (value.updatedAt === null || typeof value.updatedAt === 'string') &&
    typeof value.pending === 'boolean'
  );
}

export function isRunSummary(value: unknown): value is RunSummary {
  return isPlainObject(value) && hasOnlyKeys(value, ['projectName', 'runId', 'status', 'createdAt', 'updatedAt', 'pending']) && hasRunSummaryFields(value);
}

export function isRunsList(value: unknown): value is RunsList {
  return isPlainObject(value) && Array.isArray(value.runs) && value.runs.every(isRunSummary);
}

export function isRunDetail(value: unknown): value is RunDetail {
  if (!hasRunSummaryFields(value)) return false;
  const candidate = value as unknown as Record<string, unknown>;
  if (
    !hasOnlyKeys(candidate, ['projectName', 'runId', 'status', 'createdAt', 'updatedAt', 'pending', 'sealed', 'manifest', 'state']) ||
    typeof candidate.sealed !== 'boolean' ||
    !(candidate.manifest === null || isPlainObject(candidate.manifest)) ||
    !(candidate.state === null || isPlainObject(candidate.state))
  ) {
    return false;
  }
  if (candidate.manifest !== null) {
    const manifest = candidate.manifest as Record<string, unknown>;
    if (!hasOnlyKeys(manifest, ['roles', 'versions', 'evaluation']) || !Array.isArray(manifest.roles) || !isPlainObject(manifest.versions)) return false;
    if (!Object.values(manifest.versions).every((item) => typeof item === 'string')) return false;
    if (!manifest.roles.every((item) => isPlainObject(item) && hasOnlyKeys(item, ['role', 'model', 'executor']) && typeof item.role === 'string' && (item.model === null || typeof item.model === 'string') && (item.executor === null || typeof item.executor === 'string'))) return false;
    if (manifest.evaluation !== null) {
      if (!isPlainObject(manifest.evaluation) || !hasOnlyKeys(manifest.evaluation, ['cycleId', 'policyVersion', 'templateVersion', 'checklistVersion', 'maxRevisions'])) return false;
      for (const key of ['cycleId', 'policyVersion', 'templateVersion', 'checklistVersion']) {
        if (!(manifest.evaluation[key] === null || typeof manifest.evaluation[key] === 'string')) return false;
      }
      if (!(manifest.evaluation.maxRevisions === null || typeof manifest.evaluation.maxRevisions === 'number')) return false;
    }
  }
  if (candidate.state !== null) {
    const state = candidate.state as Record<string, unknown>;
    if (!hasOnlyKeys(state, ['seq', 'status', 'taskCount', 'ticketCount', 'pendingCount']) || !(state.seq === null || typeof state.seq === 'number') || !isRunStatus(state.status) || !['taskCount', 'ticketCount', 'pendingCount'].every((key) => typeof state[key] === 'number')) return false;
  }
  return true;
}

export function isRunDataResult(value: unknown): value is RunDataResult {
  if (!isPlainObject(value) || typeof value.path !== 'string') return false;
  if (value.kind === 'file') {
    return (
      hasOnlyKeys(value, ['path', 'kind', 'contentType', 'encoding', 'content']) &&
      typeof value.contentType === 'string' &&
      value.encoding === 'utf8' &&
      typeof value.content === 'string'
    );
  }
  if (value.kind === 'directory') {
    return (
      hasOnlyKeys(value, ['path', 'kind', 'entries']) &&
      Array.isArray(value.entries) &&
      value.entries.every((entry) => isPlainObject(entry) && hasOnlyKeys(entry, ['name', 'type']) && typeof entry.name === 'string' && (entry.type === 'file' || entry.type === 'dir'))
    );
  }
  return false;
}

/**
 * Shared validator for control/human commands. Unknown fields are ignored and
 * the returned command contains only the frozen semantic fields.
 */
export function parseHumanCommand(body: unknown): ParseResult<HumanCommand> {
  if (!isPlainObject(body)) return { ok: false, code: 'INVALID_BODY' };
  const type = body.type;
  if (typeof type !== 'string' || !['pause', 'resume', 'rerun-ticket', 'adjudicate', 'evaluation-decision'].includes(type)) {
    return { ok: false, code: 'INVALID_TYPE' };
  }
  if (type === 'pause') {
    const killRunning = body.kill_running === undefined ? false : body.kill_running;
    if (typeof killRunning !== 'boolean') return { ok: false, code: 'INVALID_BODY' };
    return { ok: true, value: { type, kill_running: killRunning } };
  }
  if (type === 'resume') return { ok: true, value: { type } };
  if (type === 'evaluation-decision') {
    if (!isNonEmptyString(body.evaluation_id)) return { ok: false, code: 'INVALID_BODY' };
    if (!['accept', 'request_revision', 'terminate', 'retry_evaluation'].includes(body.decision as string)) return { ok: false, code: 'INVALID_BODY' };
    if (!isNonEmptyString(body.reason)) return { ok: false, code: 'INVALID_BODY' };
    if (!Array.isArray(body.required_changes) || body.required_changes.some((item) => !isNonEmptyString(item))) return { ok: false, code: 'INVALID_BODY' };
    return {
      ok: true,
      value: {
        type,
        evaluation_id: body.evaluation_id,
        decision: body.decision as EvaluationDecision,
        reason: body.reason,
        required_changes: body.required_changes as string[],
      },
    };
  }
  if (!isNonEmptyString(body.task_id)) return { ok: false, code: 'INVALID_BODY' };
  if (type === 'rerun-ticket') return { ok: true, value: { type, task_id: body.task_id } };
  if (!['accept', 'reject', 'retry'].includes(body.decision as string) || !isNonEmptyString(body.reason)) return { ok: false, code: 'INVALID_BODY' };
  return { ok: true, value: { type: 'adjudicate', task_id: body.task_id, decision: body.decision as AdjudicateDecision, reason: body.reason } };
}

export function parseStartRunRequest(body: unknown): ParseResult<StartRunRequest> {
  if (!isPlainObject(body) || !hasOnlyKeys(body, ['projectPath', 'idea']) || !isNonEmptyString(body.projectPath) || !isNonEmptyString(body.idea)) return { ok: false, code: 'INVALID_BODY' };
  return { ok: true, value: { projectPath: body.projectPath, idea: body.idea } };
}

export function parseStopRunRequest(body: unknown): ParseResult<StopRunRequest> {
  if (!isPlainObject(body) || !hasOnlyKeys(body, ['runId', 'force']) || !isRunId(body.runId) || typeof body.force !== 'boolean') return { ok: false, code: 'INVALID_BODY' };
  return { ok: true, value: { runId: body.runId, force: body.force } };
}
