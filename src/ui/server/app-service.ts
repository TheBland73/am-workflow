/**
 * V2-05 controlled local application service.
 *
 * Loopback + random port; one-time high-entropy bootstrap exchanged for an
 * HttpOnly SameSite=Strict session cookie; exact Host/Origin checks; strict
 * read whitelist and JSON-only APIs. No run-start/stop/preflight execution or
 * renderer write forms are implemented in this step.
 */
import { randomBytes, timingSafeEqual } from 'node:crypto';
import { createServer } from 'node:http';
import type { IncomingMessage, Server, ServerResponse } from 'node:http';
import * as fsp from 'node:fs/promises';
import { basename, extname, join, relative, resolve, sep } from 'node:path';
import { TextDecoder } from 'node:util';
import {
  APP_API_PREFIX,
  APP_API_VERSION,
  APP_BOOTSTRAP_PATH,
  APP_BOOTSTRAP_TICKET_TTL_MS,
  APP_SESSION_COOKIE,
  APP_SESSION_TTL_MS,
  APP_WRITE_BODY_LIMIT_BYTES,
  RUN_EVENT_PAGE_DEFAULT_BYTES,
  RUN_EVENT_PAGE_MAX_BYTES,
  RUN_PREVIEW_MAX_BYTES,
  appErrorStatus,
  isAppInfo,
  isRunDataPreview,
  isRunEventPage,
  isPlainObject,
  isRunDataResult,
  isRunDetail,
  isRunId,
  isRunStatus,
  isRunsList,
  makeApiError,
  makeApiSuccess,
  parsePreflightRequest,
  parseStartRunRequest,
  type ApiResult,
  type AppErrorCode,
  type AppInfo,
  type AppPlatform,
  type RunDataDirectoryEntry,
  type RunDataPreview,
  type RunDataResult,
  type RunDetail,
  type RunEventPage,
  type RunEvaluationMetadata,
  type RunManifestMetadata,
  type RunStateMetadata,
  type RunSummary,
  type RunsList,
} from '../../shared/app-contract.ts';
import {
  DATA_DIRS,
  DATA_FILES,
  HOST,
  dataRealRelative,
  dataRelative,
  errorCode,
  isAllowedData,
  readSealState,
  stripBom,
} from './run-access.ts';
import { SupervisorError, parseSupervisorPauseRequest, parseSupervisorStopRequest, type SupervisorSnapshot, type SupervisorStartResult } from '../../shared/supervisor-contract.ts';
import type { RunSupervisorPort } from './run-supervisor.ts';
import { createPreflightService, type PreflightService } from './preflight-service.ts';
import type { DiagnosticsAbout, DiagnosticsBundle } from '../../shared/diagnostics-contract.ts';
import { createDiagnosticsExporter, createErrorLog, type ErrorLog } from './diagnostics.ts';
import { createEnvironmentService, type EnvironmentProbe, type EnvironmentService } from './environment-service.ts';
import type { EnvironmentCheckId } from '../../shared/environment-contract.ts';
import { createSettingsStore, settingsFilePath, SettingsValidationError } from './settings-store.ts';
import { LayoutWriteError, writeRunLayout } from './layout-store.ts';
import { submitControl } from './control-store.ts';
import { isLocalReceiptClear, isLocalReceiptLedger } from '../../shared/local-receipts.ts';
import { createLocalReceiptsStore, LocalReceiptInputError } from './local-receipts.ts';
import { isRunsSourceSnapshot, parseRunsSourceChange } from '../../shared/runs-source-contract.ts';
import { createRunsSourceStore, RunsSourceInputError } from './runs-source-store.ts';
import { readRunStateSummary } from './run-state-summary.ts';
import { readRolesCatalog } from './roles-service.ts';

const MIME: Readonly<Record<string, string>> = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.jsonl': 'application/x-ndjson; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
  '.log': 'text/plain; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
};

const STATIC_CSP = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "font-src 'self'",
  "connect-src 'self'",
  "object-src 'none'",
  "base-uri 'none'",
  "frame-ancestors 'none'",
  "form-action 'none'",
].join('; ');
const ROLE_CODES = new Set(['pm', 'architect', 'planner', 'coder', 'tester', 'reviewer', 'fixer', 'evaluator']);
const ARTIFACTS = new Set(['proposal.md', 'requirement.md', 'spec.md', 'design.md', 'task.md', 'test.md', 'discussion.md', 'changelog.ndjson', 'CHANGELOG.md']);
const SIMPLE_SEGMENT = /^[A-Za-z][A-Za-z0-9._-]*$/;
const REVIEW_SEATS = new Set(['requirement.json', 'feasibility.json', 'delivery.json']);
const UUID_FILE = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const MAX_SUMMARY_BYTES = 2 * 1024 * 1024;
const SAFE_METHODS = new Set(['GET', 'HEAD']);
// Fetch/XHR reject these ports even on loopback; an OS ephemeral assignment
// can land on one of them, so retry before exposing an unusable origin.
const FETCH_BLOCKED_PORTS = new Set([
  1, 7, 9, 11, 13, 15, 17, 19, 20, 21, 22, 23, 25, 37, 42, 43, 53, 69, 77, 79, 87, 95,
  101, 102, 103, 104, 109, 110, 111, 113, 115, 117, 119, 123, 135, 137, 139, 143, 161,
  179, 389, 427, 465, 512, 513, 514, 515, 526, 530, 531, 532, 540, 548, 554, 556, 563,
  587, 601, 636, 989, 990, 993, 995, 1719, 1720, 1723, 2049, 3659, 4045, 4190, 5060,
  5061, 6000, 6566, 6665, 6666, 6667, 6668, 6669, 6697, 10080,
]);
const MAX_PORT_ATTEMPTS = 16;

interface Headers { [name: string]: string }

export interface AppServiceOptions {
  readonly appInfo: Omit<AppInfo, 'apiVersion'>;
  readonly runsDir: string;
  /** Built `src/ui/dist` directory. */
  readonly assetsDir: string;
  readonly ticketTtlMs?: number;
  readonly sessionTtlMs?: number;
  readonly secureCookies?: boolean;
  readonly bodyLimitBytes?: number;
  readonly now?: () => number;
  /** Trusted main-process supervisor; absent in read-only V2-05 deployments. */
  readonly supervisor?: RunSupervisorPort;
  /** Application-owned data directory. Preferences, if present, live in `<userDataDir>/settings.json`. */
  readonly userDataDir?: string;
  /** Project whose configuration and tools the environment page inspects. Defaults to the process directory. */
  readonly projectRoot?: string;
  /** Environment used by the bounded environment and project probes (defaults to process.env). */
  readonly environment?: NodeJS.ProcessEnv;
  /** Real runtime versions supplied by the Electron main process; absent outside Electron. */
  readonly runtimeInfo?: {
    readonly electron?: string | null;
    readonly chromium?: string | null;
    readonly node?: string;
    readonly buildChannel?: string;
  };
  /** Test seam: replace individual environment probes. Production uses real read-only probes. */
  readonly environmentProbes?: Partial<Record<EnvironmentCheckId, EnvironmentProbe>>;
  readonly environmentTimeoutMs?: number;
  /** Test seam: reuse a preconfigured environment service. */
  readonly environmentService?: EnvironmentService;
  /** Test seam: inject an error ring buffer. Production keeps a bounded in-memory log. */
  readonly errorLog?: ErrorLog;
  /** Test seam for project preflight and resumable-run discovery. */
  readonly preflightService?: PreflightService;
}

export interface AppServiceAddress {
  readonly origin: string;
  readonly port: number;
  readonly bootstrapUrl: string;
}

export interface AppServiceInstance {
  readonly appInfo: AppInfo;
  start(): Promise<AppServiceAddress>;
  close(): Promise<void>;
}

interface Session { readonly expiresAt: number; readonly bootstrapId: string }
interface BootstrapTicket { readonly value: string; readonly expiresAt: number; used: boolean }
interface IdempotentStart { readonly fingerprint: string; readonly promise: Promise<SupervisorStartResult> }

class AppRequestError extends Error {
  readonly code: AppErrorCode;
  constructor(code: AppErrorCode, message: string) {
    super(message);
    this.name = 'AppRequestError';
    this.code = code;
  }
}

function toPlatform(platform: string): AppPlatform {
  return platform === 'win32' || platform === 'darwin' || platform === 'linux' ? platform : 'other';
}

function send(res: ServerResponse, status: number, body: string | Buffer, headers: Headers = {}): void {
  res.writeHead(status, {
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    ...headers,
  });
  res.end(body);
}

function sendJson<T>(res: ServerResponse, status: number, payload: ApiResult<T>, headers: Headers = {}): void {
  send(res, status, JSON.stringify(payload), { 'Content-Type': 'application/json; charset=utf-8', ...headers });
}

/** Control queue responses use the published raw {ok,file}|{error} envelope, not the app-service envelope. */
function sendControlJson(res: ServerResponse, status: number, payload: unknown, headers: Headers = {}): void {
  send(res, status, JSON.stringify(payload), { 'Content-Type': 'application/json; charset=utf-8', ...headers });
}

function sendError(res: ServerResponse, code: AppErrorCode, message: string, headers: Headers = {}): void {
  sendJson(res, appErrorStatus(code), makeApiError(code, message), headers);
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function mediaType(value: string | string[] | undefined): string {
  return (Array.isArray(value) ? value[0] ?? '' : value ?? '').split(';')[0]?.trim().toLowerCase() ?? '';
}

function safeEqual(left: string, right: string): boolean {
  const a = Buffer.from(left);
  const b = Buffer.from(right);
  return a.length === b.length && timingSafeEqual(a, b);
}

function parseCookies(header: string | undefined): string[] {
  if (header === undefined) return [];
  const values: string[] = [];
  for (const part of header.split(';')) {
    const index = part.indexOf('=');
    if (index > 0 && part.slice(0, index).trim() === APP_SESSION_COOKIE) values.push(part.slice(index + 1).trim());
  }
  return values;
}

/**
 * Stricter per-file publication policy for the V2 app API. The base directory
 * whitelist still comes from run-access.ts; these rules only narrow it, so
 * unknown files/directories are never listed or read.
 */
function isPublishedData(rel: string): boolean {
  if (!isAllowedData(rel)) return false;
  if (DATA_FILES.has(rel)) return true;
  const parts = rel.split('/');
  const [area, second, third] = parts;
  if (area === 'artifacts') {
    if (parts.length === 2) return ARTIFACTS.has(rel.slice('artifacts/'.length));
    return parts.length === 3 && second === 'review' && /^[A-Za-z][A-Za-z0-9._-]*\.md$/.test(third ?? '');
  }
  if (area === 'logs') {
    return parts.length === 3 && SIMPLE_SEGMENT.test(second ?? '') && (third === 'result.json' || /^[A-Za-z0-9][A-Za-z0-9._-]*\.(?:log|txt)$/.test(third ?? ''));
  }
  if (area === 'quarantine') {
    return false;
  }
  if (area === 'targets') {
    return parts.length === 2 && (second === 'goal.json' || /^proposal-[A-Za-z0-9._-]+-r\d+\.md$/.test(second ?? ''));
  }
  if (area === 'acceptances') return parts.length === 2 && /^acceptance-\d{4}\.json$/.test(second ?? '');
  if (area === 'control') {
    return parts.length === 3 && second === 'rejected' && (UUID_FILE.test((third ?? '').replace(/\.reason\.json$|\.json$/, '')) && ((third ?? '').endsWith('.json')));
  }
  if (area === 'evaluations') {
    if (!SIMPLE_SEGMENT.test(second ?? '')) return false;
    if (parts.length === 3) return ['plan.json', 'request.json', 'input-snapshot.json', 'decision.json', 'evaluation.md', 'revision-request.json', 'author-response.json'].includes(third ?? '');
    if (parts.length === 4 && third === 'reviews') return REVIEW_SEATS.has(parts[3] ?? '');
    return parts.length === 4 && third === 'human-decisions' && /^hd-\d{4}\.(?:json|md)$/.test(parts[3] ?? '');
  }
  return false;
}

/** Quarantine entries are published by name only; their contents are never served. */
function isNameOnlyQuarantineEntry(rel: string): boolean {
  const parts = rel.split('/');
  return parts.length === 3 && parts[0] === 'quarantine' && SIMPLE_SEGMENT.test(parts[1] ?? '') && SIMPLE_SEGMENT.test(parts[2] ?? '');
}

/** Directories that may be listed only so their whitelisted children can be discovered. */
function isPublishedContainer(rel: string): boolean {
  const parts = rel.split('/');
  const [area, second, third] = parts;
  if ((DATA_DIRS as readonly string[]).includes(rel)) return true;
  if (parts.length === 2 && area === 'artifacts' && second === 'review') return true;
  if (parts.length === 2 && area === 'logs' && SIMPLE_SEGMENT.test(second ?? '')) return true;
  if (parts.length === 2 && area === 'quarantine' && SIMPLE_SEGMENT.test(second ?? '')) return true;
  if (parts.length === 2 && area === 'evaluations' && SIMPLE_SEGMENT.test(second ?? '')) return true;
  return parts.length === 3 && area === 'evaluations' && SIMPLE_SEGMENT.test(second ?? '') && (third === 'reviews' || third === 'human-decisions');
}

async function readFormalJson(runDir: string, name: 'manifest.json' | 'state.json'): Promise<Record<string, unknown> | null> {
  const path = join(runDir, name);
  try {
    const stat = await fsp.lstat(path);
    if (!stat.isFile()) return null;
    if (stat.size > MAX_SUMMARY_BYTES) {
      // Large snapshots are common after many review rounds. Project only the
      // summary fields from state instead of loading all embedded evidence.
      return name === 'state.json' ? await readRunStateSummary(path) : null;
    }
    const parsed: unknown = JSON.parse(stripBom(await fsp.readFile(path, 'utf8')));
    return isPlainObject(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function stringOrNull(value: unknown): string | null {
  return typeof value === 'string' ? value : null;
}

function projectName(manifest: Record<string, unknown> | null, state: Record<string, unknown> | null, runId: string): string {
  if (manifest !== null) {
    if (typeof manifest.idea === 'string') {
      const firstLine = manifest.idea.split(/\r?\n/).map((line) => line.trim()).find(Boolean);
      if (firstLine !== undefined) return firstLine.slice(0, 160);
    }
    if (typeof manifest.project_path === 'string' && manifest.project_path.trim() !== '') {
      const name = basename(manifest.project_path);
      if (name.trim() !== '') return name;
    }
  }
  if (state !== null && typeof state.project_path === 'string' && state.project_path.trim() !== '') {
    const name = basename(state.project_path);
    if (name.trim() !== '') return name;
  }
  return runId;
}

function summaryFrom(runId: string, manifest: Record<string, unknown> | null, state: Record<string, unknown> | null): RunSummary | null {
  if (manifest === null && state === null) return null;
  const rawStatus = state?.status;
  const status = isRunStatus(rawStatus) && rawStatus !== 'unknown' ? rawStatus : 'unknown';
  const tasks = state !== null && Array.isArray(state.tasks) ? state.tasks : [];
  const tickets = state !== null && Array.isArray(state.tickets) ? state.tickets : [];
  const evaluation = state !== null && isPlainObject(state.evaluation) ? state.evaluation : null;
  const pending =
    status === 'needs_human' ||
    tasks.some((task) => isPlainObject(task) && task.status === 'NEEDS_HUMAN') ||
    tickets.some((ticket) => isPlainObject(ticket) && ticket.status === 'NEEDS_HUMAN') ||
    (evaluation !== null && (evaluation.status === 'waiting_human' || Boolean(evaluation.waiting_human)));
  return {
    projectName: projectName(manifest, state, runId),
    runId,
    status,
    createdAt: stringOrNull(manifest?.created_at) ?? stringOrNull(state?.created_at),
    updatedAt: stringOrNull(state?.updated_at) ?? stringOrNull(manifest?.sealed_at),
    pending,
  };
}

/** Resolves a real, non-symlink run directory that is a direct child of runsDir. */
async function formalRunDir(runsDir: string, runId: string): Promise<string | null> {
  const candidate = join(runsDir, runId);
  try {
    const entry = await fsp.lstat(candidate);
    if (!entry.isDirectory() || entry.isSymbolicLink()) return null;
    const runsReal = await fsp.realpath(runsDir);
    const runReal = await fsp.realpath(candidate);
    return relative(runsReal, runReal) === runId ? runReal : null;
  } catch {
    return null;
  }
}

async function buildSummary(runsDir: string, runId: string): Promise<RunSummary | null> {
  const runDir = await formalRunDir(runsDir, runId);
  if (runDir === null) return null;
  const manifest = await readFormalJson(runDir, 'manifest.json');
  const state = await readFormalJson(runDir, 'state.json');
  const summary = summaryFrom(runId, manifest, state);
  if (summary !== null) return summary;
  // A corrupt/partial formal snapshot still identifies a real run directory.
  for (const name of ['manifest.json', 'state.json']) {
    try {
      if ((await fsp.lstat(join(runDir, name))).isFile()) return summaryFrom(runId, {}, null);
    } catch { /* both formal snapshots absent: not a run */ }
  }
  return null;
}

function manifestMetadata(manifest: Record<string, unknown> | null): RunManifestMetadata | null {
  if (manifest === null) return null;
  const roles = Array.isArray(manifest.roles)
    ? manifest.roles.flatMap((item) => {
        if (!isPlainObject(item) || typeof item.role !== 'string' || !ROLE_CODES.has(item.role)) return [];
        return [{ role: item.role, model: stringOrNull(item.model), executor: stringOrNull(item.executor) }];
      })
    : [];
  const versions: Record<string, string> = {};
  if (isPlainObject(manifest.versions)) {
    for (const [key, value] of Object.entries(manifest.versions)) if (typeof value === 'string') versions[key] = value;
  }
  let evaluation: RunEvaluationMetadata | null = null;
  if (isPlainObject(manifest.evaluation)) {
    const raw = manifest.evaluation;
    evaluation = {
      cycleId: stringOrNull(raw.cycle_id),
      policyVersion: stringOrNull(raw.policy_version),
      templateVersion: stringOrNull(raw.template_version),
      checklistVersion: stringOrNull(raw.checklist_version),
      maxRevisions: typeof raw.max_revisions === 'number' && Number.isFinite(raw.max_revisions) ? raw.max_revisions : null,
    };
  }
  return { roles, versions, evaluation };
}

function stateMetadata(state: Record<string, unknown> | null): RunStateMetadata | null {
  if (state === null) return null;
  const tasks = Array.isArray(state.tasks) ? state.tasks : [];
  return {
    seq: typeof state.seq === 'number' && Number.isFinite(state.seq) ? state.seq : null,
    status: isRunStatus(state.status) ? state.status : 'unknown',
    taskCount: tasks.length,
    ticketCount: Array.isArray(state.tickets) ? state.tickets.length : 0,
    pendingCount: tasks.filter((task) => isPlainObject(task) && task.status === 'NEEDS_HUMAN').length,
  };
}

async function buildDetail(runsDir: string, runId: string): Promise<RunDetail | null> {
  const runDir = await formalRunDir(runsDir, runId);
  if (runDir === null) return null;
  const manifest = await readFormalJson(runDir, 'manifest.json');
  const state = await readFormalJson(runDir, 'state.json');
  const summary = summaryFrom(runId, manifest, state);
  let effective = summary;
  if (effective === null) {
    for (const name of ['manifest.json', 'state.json']) {
      try {
        if ((await fsp.lstat(join(runDir, name))).isFile()) effective = summaryFrom(runId, {}, null);
      } catch { /* absent */ }
    }
  }
  if (effective === null) return null;
  const seal = await readSealState(runDir).catch(() => ({ kind: 'invalid' as const }));
  return { ...effective, sealed: seal.kind === 'sealed', manifest: manifestMetadata(manifest), state: stateMetadata(state) };
}

function decodeSegment(raw: string): string | null {
  try {
    const decoded = decodeURIComponent(raw);
    if (decoded === '' || decoded === '.' || decoded === '..' || decoded.includes('/') || decoded.includes('\\') || decoded.includes('\0') || decoded.startsWith('.')) return null;
    return decoded;
  } catch {
    return null;
  }
}

/** Fail closed if an internal producer ever drifts from the frozen app contract. */
function assertContract<T>(value: T, guard: (input: unknown) => input is T, label: string): T {
  if (!guard(value)) throw new Error(`app service produced an invalid ${label}`);
  return value;
}

function listEntries(real: string, realRel: string, dirents: readonly { name: string; isDirectory(): boolean; isFile(): boolean }[]): RunDataDirectoryEntry[] {
  const entries: RunDataDirectoryEntry[] = [];
  for (const entry of dirents) {
    if (!entry.isDirectory() && !entry.isFile()) continue;
    const rel = realRel === '' ? entry.name : `${realRel}/${entry.name}`;
    if (entry.isDirectory() ? isPublishedData(rel) || isPublishedContainer(rel) : isPublishedData(rel) || isNameOnlyQuarantineEntry(rel)) {
      entries.push({ name: entry.name, type: entry.isDirectory() ? 'dir' : 'file' });
    }
  }
  return entries.sort((a, b) => a.name.localeCompare(b.name));
}

/** Reads a run file with symlink/realpath checks; returns null when the response was already sent. */
async function resolvePublishedTarget(runsDir: string, runId: string, rel: string): Promise<{ runReal: string; real: string; realRel: string; isDirectory: boolean } | AppErrorCode> {
  if (rel === '') {
    const runReal = await formalRunDir(runsDir, runId);
    return runReal === null ? 'NOT_FOUND' : { runReal, real: runReal, realRel: '', isDirectory: true };
  }
  const parsed = dataRelative(`/data/${rel}`);
  if (parsed === null || parsed === undefined) return 'FORBIDDEN';
  if (!isPublishedData(rel) && !isPublishedContainer(rel)) return 'FORBIDDEN';
  let runsReal: string;
  let runReal: string;
  try {
    runsReal = await fsp.realpath(runsDir);
    runReal = await fsp.realpath(join(runsDir, runId));
  } catch {
    return 'NOT_FOUND';
  }
  if (relative(runsReal, runReal) !== runId) return 'FORBIDDEN';
  const target = resolve(runReal, ...parsed.segments);
  if (target !== runReal && !target.startsWith(`${runReal}${sep}`)) return 'FORBIDDEN';
  let real: string;
  let stat;
  try {
    real = await fsp.realpath(target);
    stat = await fsp.stat(real);
  } catch {
    return 'NOT_FOUND';
  }
  const realRel = dataRealRelative(runReal, real);
  if (realRel === null) return 'FORBIDDEN';
  const allowed = stat.isDirectory() ? isPublishedContainer(realRel) : isPublishedData(realRel);
  if (!allowed) return 'FORBIDDEN';
  if (!stat.isDirectory() && !stat.isFile()) return 'NOT_FOUND';
  return { runReal, real, realRel, isDirectory: stat.isDirectory() };
}

async function readRunData(runsDir: string, runId: string, rel: string): Promise<{ result: RunDataResult } | { error: AppErrorCode }> {
  const target = await resolvePublishedTarget(runsDir, runId, rel);
  if (typeof target === 'string') return { error: target };
  try {
    if (target.isDirectory) {
      const entries = listEntries(target.real, target.realRel, await fsp.readdir(target.real, { withFileTypes: true }));
      return { result: { path: target.realRel, kind: 'directory', entries } };
    }
    const content = await fsp.readFile(target.real, 'utf8');
    return { result: { path: target.realRel, kind: 'file', contentType: MIME[extname(target.real).toLowerCase()] ?? 'application/octet-stream', encoding: 'utf8', content } };
  } catch (error) {
    const code = errorCode(error);
    return { error: code === 'ENOENT' || code === 'ENOTDIR' ? 'NOT_FOUND' : 'FORBIDDEN' };
  }
}

async function readSlice(real: string, position: number, length: number): Promise<Buffer> {
  const handle = await fsp.open(real, 'r');
  try {
    const buffer = Buffer.alloc(length);
    let done = 0;
    while (done < length) {
      const { bytesRead } = await handle.read(buffer, done, length - done, position + done);
      if (bytesRead === 0) break;
      done += bytesRead;
    }
    return buffer.subarray(0, done);
  } finally {
    await handle.close();
  }
}

function parseBoundedInteger(raw: string | null, fallback: number, maximum: number): number | null {
  if (raw === null) return fallback;
  if (!/^\d{1,12}$/.test(raw)) return null;
  const value = Number(raw);
  return Number.isSafeInteger(value) && value >= 1 && value <= maximum ? value : null;
}

/** Byte-bounded preview: never reads a large run file in full just to show a prefix. */
async function readRunPreview(runsDir: string, runId: string, rel: string, limit: number): Promise<{ result: RunDataPreview } | { error: AppErrorCode }> {
  const target = await resolvePublishedTarget(runsDir, runId, rel);
  if (typeof target === 'string') return { error: target };
  if (target.isDirectory) return { error: 'BAD_REQUEST' };
  try {
    const stat = await fsp.stat(target.real);
    const byteLength = stat.size;
    let bytesRead = Math.min(byteLength, limit);
    let bytes = await readSlice(target.real, 0, bytesRead);
    const contentType = MIME[extname(target.real).toLowerCase()] ?? 'application/octet-stream';
    const base = { path: target.realRel, kind: 'preview' as const, contentType, byteLength, limitBytes: limit, truncated: bytesRead < byteLength };
    const binary = bytes.some((byte) => (byte < 0x20 && byte !== 0x09 && byte !== 0x0a && byte !== 0x0d) || byte === 0x7f);
    if (binary) return { result: { ...base, bytesRead, state: 'binary', text: null } };
    const decoder = new TextDecoder('utf-8', { fatal: true });
    try {
      let text = decoder.decode(bytes);
      return { result: { ...base, bytesRead, state: 'text', text } };
    } catch {
      // A prefix can end in the middle of a UTF-8 code point. Only in that
      // truncated case, drop the incomplete trailing sequence and report the
      // smaller byte count; invalid bytes anywhere else remain undecodable.
      if (base.truncated) {
        for (let drop = 1; drop <= 3 && bytes.length > drop; drop += 1) {
          const candidate = bytes.subarray(0, bytes.length - drop);
          try {
            const text = decoder.decode(candidate);
            bytesRead -= drop;
            return { result: { ...base, bytesRead, state: 'text', text } };
          } catch {
            // Try a shorter tail or classify as undecodable.
          }
        }
      }
      return { result: { ...base, bytesRead, state: 'undecodable', text: null } };
    }
  } catch (error) {
    const code = errorCode(error);
    return { error: code === 'ENOENT' || code === 'ENOTDIR' ? 'NOT_FOUND' : 'FORBIDDEN' };
  }
}

/** Byte-addressed complete-line page of the append-only event log. */
async function readRunEventPage(runsDir: string, runId: string, beforeRaw: string | null, limit: number): Promise<{ result: RunEventPage } | { error: AppErrorCode }> {
  const target = await resolvePublishedTarget(runsDir, runId, 'events.jsonl');
  if (typeof target === 'string') return { error: target };
  if (target.isDirectory || target.realRel !== 'events.jsonl') return { error: 'BAD_REQUEST' };
  try {
    const size = (await fsp.stat(target.real)).size;
    let before = size;
    let reset = true;
    if (beforeRaw !== null) {
      if (!/^\d{1,16}$/.test(beforeRaw)) return { error: 'BAD_REQUEST' };
      const parsed = Number(beforeRaw);
      if (!Number.isSafeInteger(parsed)) return { error: 'BAD_REQUEST' };
      if (parsed <= size) {
        before = parsed;
        reset = false;
      }
    }
    const make = (text: string, startOffset: number, endOffset: number): { result: RunEventPage } => ({
      result: { path: 'events.jsonl', kind: 'event-page', text, byteLength: size, startOffset, endOffset, nextBefore: startOffset > 0 ? startOffset : null, reset },
    });
    if (before === 0 || size === 0) return make('', 0, 0);
    const windowStart = Math.max(0, before - limit);
    const bytes = await readSlice(target.real, windowStart, before - windowStart);
    // Only newline-terminated lines are visible. A newest line that is still
    // being appended (or a cursor in the middle of a line) stays for the next
    // poll instead of being returned as half an event.
    let startInPage = 0;
    if (windowStart > 0) {
      const previous = (await readSlice(target.real, windowStart - 1, 1))[0];
      if (previous !== 0x0a) {
        const firstNewline = bytes.indexOf(0x0a);
        if (firstNewline < 0) return make('', windowStart, windowStart);
        startInPage = firstNewline + 1;
      }
    }
    const lastNewline = bytes.lastIndexOf(0x0a);
    // No complete line in this window. Point at its start so a caller can
    // continue scanning backwards even across a single very long line.
    if (lastNewline < startInPage) return make('', windowStart, windowStart);
    const endInPage = lastNewline + 1;
    // Newlines cannot be UTF-8 continuation bytes, so these boundaries never
    // split a code point. Reading at most `limit` bytes keeps huge files cheap.
    const startOffset = windowStart + startInPage;
    const endOffset = windowStart + endInPage;
    const text = Buffer.from(bytes.subarray(startInPage, endInPage)).toString('utf8');
    return make(text, startOffset, endOffset);
  } catch (error) {
    const code = errorCode(error);
    return { error: code === 'ENOENT' || code === 'ENOTDIR' ? 'NOT_FOUND' : 'FORBIDDEN' };
  }
}

function readBounded(req: IncomingMessage, limit: number): Promise<{ ok: true; body: Buffer } | { ok: false; code: 'BAD_REQUEST' | 'PAYLOAD_TOO_LARGE' }> {
  const declared = req.headers['content-length'];
  if (declared !== undefined) {
    const length = Number(declared);
    if (!Number.isFinite(length) || length < 0) return Promise.resolve({ ok: false, code: 'BAD_REQUEST' });
    if (length > limit) return Promise.resolve({ ok: false, code: 'PAYLOAD_TOO_LARGE' });
  }
  return new Promise((done) => {
    let settled = false;
    let size = 0;
    const chunks: Buffer[] = [];
    const finish = (value: { ok: true; body: Buffer } | { ok: false; code: 'BAD_REQUEST' | 'PAYLOAD_TOO_LARGE' }): void => {
      if (settled) return;
      settled = true;
      done(value);
    };
    req.on('data', (chunk: Buffer) => {
      size += chunk.length;
      if (size > limit) {
        chunks.length = 0;
        req.resume();
        finish({ ok: false, code: 'PAYLOAD_TOO_LARGE' });
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => finish({ ok: true, body: Buffer.concat(chunks) }));
    req.on('error', () => finish({ ok: false, code: 'BAD_REQUEST' }));
  });
}

/** V2-05 controlled local application service (tests use an ephemeral port 0). */
export function createAppService(options: AppServiceOptions): AppServiceInstance {
  const appInfo: AppInfo = Object.freeze({ ...options.appInfo, platform: toPlatform(options.appInfo.platform), apiVersion: APP_API_VERSION });
  let runsDir = resolve(options.runsDir);
  const assetsDir = resolve(options.assetsDir);
  const ticketTtlMs = options.ticketTtlMs ?? APP_BOOTSTRAP_TICKET_TTL_MS;
  const sessionTtlMs = options.sessionTtlMs ?? APP_SESSION_TTL_MS;
  const bodyLimit = options.bodyLimitBytes ?? APP_WRITE_BODY_LIMIT_BYTES;
  const secureCookies = options.secureCookies ?? true;
  const now = options.now ?? Date.now;
  const supervisor = options.supervisor;
  const projectRoot = resolve(options.projectRoot ?? process.cwd());
  const preflight: PreflightService = options.preflightService ?? createPreflightService({
    projectRoot,
    env: options.environment ?? process.env,
    now,
    getSupervisor: () => supervisor,
  });
  const idempotentStarts = new Map<string, IdempotentStart>();
  const sessions = new Map<string, Session>();
  let ticket: BootstrapTicket | null = null;
  let origin = '';
  let port = 0;
  let cleanupTimer: NodeJS.Timeout | null = null;
  let started = false;
  let closed = false;
  const userDataDir = options.userDataDir === undefined ? null : resolve(options.userDataDir);
  const settingsStore = createSettingsStore(userDataDir === null ? null : settingsFilePath(userDataDir));
  const runsSourceStore = createRunsSourceStore(runsDir, userDataDir);
  const localReceipts = createLocalReceiptsStore(userDataDir === null ? null : join(userDataDir, 'local-receipts'), now);
  const RECEIPTS_PATH = /^\/api\/runs\/([^/]+)\/receipts$/;
  const errorLog = options.errorLog ?? createErrorLog({ now });
  const environment: EnvironmentService = options.environmentService ?? createEnvironmentService({
    projectRoot,
    env: options.environment ?? process.env,
    now,
    probes: options.environmentProbes,
    timeoutMs: options.environmentTimeoutMs,
    hostCapabilities: () => {
      const snapshot = supervisor?.snapshot();
      const caps = snapshot?.capabilities as { startNewRun?: boolean; resumeExistingRun?: boolean } | undefined;
      const attached = supervisor !== undefined;
      return [
        // These two capabilities describe the mounted local service surfaces,
        // not whether a queued human command has been executed. Queue acceptance
        // is deliberately separate from the supervisor's adapter capabilities.
        { id: 'run:control', label: '提交运行控制', active: true, detail: '本机控制队列接口可用；只接收受控命令草稿，排队或受理不代表已执行，由运行编排器裁决。' },
        { id: 'run:layout:write', label: '保存运行布局', active: true, detail: '本机运行布局接口可用；仅未封存、清单可解析且结构合法的展示布局可保存。' },
        { id: 'run:resume', label: '恢复运行', active: attached && caps?.resumeExistingRun === true, detail: caps?.resumeExistingRun === true ? '适配器声明支持恢复已有运行。' : attached ? '当前适配器未声明支持恢复已有运行。' : '未接入运行监督器，不能恢复已有运行。' },
        { id: 'run:start', label: '启动新运行', active: attached && caps?.startNewRun === true, detail: caps?.startNewRun === true ? '适配器声明支持启动新运行。' : attached ? '当前适配器未声明支持启动新运行。' : '未接入运行监督器，不能启动新运行。' },
      ];
    },
  });
  const about = (): DiagnosticsAbout => ({
    name: appInfo.name,
    version: appInfo.version,
    platform: appInfo.platform,
    buildChannel: options.runtimeInfo?.buildChannel ?? (process.versions.electron !== undefined ? 'production' : 'development'),
    runtime: {
      electron: options.runtimeInfo?.electron ?? null,
      chromium: options.runtimeInfo?.chromium ?? null,
      node: options.runtimeInfo?.node ?? process.versions.node,
    },
    dataDir: userDataDir,
    logDir: userDataDir === null ? null : join(userDataDir, 'logs'),
  });
  const diagnostics = createDiagnosticsExporter({
    about,
    environment: () => environment.snapshot(),
    capabilities: () => environment.capabilities(),
    errors: errorLog,
    now,
  });

  function sessionValid(req: IncomingMessage): 'ok' | 'missing' | 'expired' {
    let expired = false;
    for (const token of parseCookies(req.headers.cookie)) {
      const session = sessions.get(token);
      if (session === undefined) continue;
      if (session.expiresAt <= now()) {
        sessions.delete(token);
        expired = true;
        continue;
      }
      return 'ok';
    }
    return expired ? 'expired' : 'missing';
  }

  function supervisorFailure(res: ServerResponse, error: unknown): void {
    if (error instanceof SupervisorError) {
      const code: AppErrorCode = error.code === 'SUPERVISOR_BAD_REQUEST' ? 'BAD_REQUEST' : error.code;
      sendError(res, code, error.message);
      return;
    }
    if (error instanceof AppRequestError) {
      sendError(res, error.code, error.message);
      return;
    }
    sendError(res, 'INTERNAL_ERROR', 'supervisor operation failed');
  }

  async function startGatedRun(owner: RunSupervisorPort, input: { readonly projectPath: string; readonly idea: string }): Promise<SupervisorStartResult> {
    let result;
    try {
      result = await preflight.check(input.projectPath);
    } catch {
      throw new AppRequestError('INTERNAL_ERROR', '启动前检查执行失败，未启动运行');
    }
    if (!result.ready) {
      const reason = result.checks.find((item) => item.level === 'block')?.reason ?? '存在阻塞项';
      throw new AppRequestError('PREFLIGHT_BLOCKED', `启动前检查未通过：${reason}`);
    }
    return owner.startNewRun(input);
  }

  async function startIdempotentRun(owner: RunSupervisorPort, input: { readonly projectPath: string; readonly idea: string }, header: string | string[] | undefined): Promise<SupervisorStartResult> {
    if (header === undefined || header === '') return startGatedRun(owner, input);
    if (typeof header !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$/.test(header)) {
      throw new AppRequestError('BAD_REQUEST', 'Idempotency-Key 必须是 8–128 位字母、数字或 . _ : -');
    }
    const fingerprint = `${input.projectPath}\0${input.idea}`;
    const existing = idempotentStarts.get(header);
    if (existing !== undefined) {
      if (existing.fingerprint !== fingerprint) throw new AppRequestError('CONFLICT', '同一 Idempotency-Key 不能用于不同的启动内容');
      return existing.promise;
    }
    const entry: IdempotentStart = { fingerprint, promise: startGatedRun(owner, input) };
    idempotentStarts.set(header, entry);
    if (idempotentStarts.size > 128) {
      const oldest = idempotentStarts.keys().next().value;
      if (oldest !== undefined && oldest !== header) idempotentStarts.delete(oldest);
    }
    try {
      return await entry.promise;
    } catch (error) {
      if (idempotentStarts.get(header) === entry) idempotentStarts.delete(header);
      throw error;
    }
  }

  async function handleSupervisorWrite(req: IncomingMessage, res: ServerResponse, rawParts: readonly string[], parsedBody: unknown): Promise<void> {
    if (supervisor === undefined) {
      sendError(res, 'NOT_FOUND', 'write capability is not available in this step');
      return;
    }
    try {
      let parts: string[];
      try {
        const decoded = rawParts.map(decodeSegment);
        if (decoded.some((part) => part === null)) { sendError(res, 'FORBIDDEN', 'invalid supervisor path'); return; }
        parts = decoded as string[];
      } catch { sendError(res, 'BAD_REQUEST', 'invalid supervisor path encoding'); return; }
      if (parts.length === 2 && parts[0] === 'supervisor' && parts[1] === 'runs') {
        const parsed = parseStartRunRequest(parsedBody);
        if (!parsed.ok) { sendError(res, 'BAD_REQUEST', 'projectPath and idea are required'); return; }
        const data = await startIdempotentRun(supervisor, parsed.value, req.headers['idempotency-key']);
        sendJson(res, 202, makeApiSuccess(data));
        return;
      }
      if (parts.length === 4 && parts[0] === 'supervisor' && parts[1] === 'runs' && parts[3] === 'resume') {
        if (!isPlainObject(parsedBody) || Object.keys(parsedBody).length !== 0) { sendError(res, 'BAD_REQUEST', 'resume expects an empty JSON object'); return; }
        const data = await supervisor.resumeExistingRun(parts[2] as string);
        sendJson(res, 200, makeApiSuccess(data));
        return;
      }
      if (parts.length === 4 && parts[0] === 'supervisor' && parts[1] === 'processes' && parts[3] === 'stop') {
        const parsed = parseSupervisorStopRequest(parsedBody);
        if (!parsed.ok) { sendError(res, 'BAD_REQUEST', 'stop expects {force: boolean}'); return; }
        const data = await supervisor.stop(parts[2] as string, parsed.value);
        sendJson(res, 200, makeApiSuccess(data));
        return;
      }
      if (parts.length === 4 && parts[0] === 'supervisor' && parts[1] === 'processes' && parts[3] === 'pause') {
        const parsed = parseSupervisorPauseRequest(parsedBody);
        if (!parsed.ok) { sendError(res, 'BAD_REQUEST', 'pause expects {kill_running: false}'); return; }
        const data = await supervisor.pause(parts[2] as string);
        sendJson(res, 200, makeApiSuccess(data));
        return;
      }
      sendError(res, 'NOT_FOUND', 'unknown supervisor operation');
    } catch (error) { supervisorFailure(res, error); }
  }

  async function handleBootstrap(req: IncomingMessage, res: ServerResponse, rawUrl: string): Promise<void> {
    const url = new URL(rawUrl, origin);
    if (url.pathname !== APP_BOOTSTRAP_PATH) {
      sendError(res, 'NOT_FOUND', 'not found');
      return;
    }
    if (req.method !== 'GET') {
      sendError(res, 'FORBIDDEN', 'bootstrap requires GET', { Allow: 'GET' });
      return;
    }
    const supplied = url.searchParams.get('ticket');
    if (ticket === null || supplied === null || ticket.used || !safeEqual(supplied, ticket.value)) {
      sendError(res, 'UNAUTHENTICATED', 'bootstrap ticket is invalid or already used');
      return;
    }
    if (ticket.expiresAt <= now()) {
      sendError(res, 'SESSION_EXPIRED', 'bootstrap ticket has expired');
      return;
    }
    ticket.used = true;
    const token = randomBytes(32).toString('base64url');
    sessions.set(token, { expiresAt: now() + sessionTtlMs, bootstrapId: randomBytes(12).toString('hex') });
    const attributes = [`${APP_SESSION_COOKIE}=${token}`, 'Path=/', 'HttpOnly', 'SameSite=Strict', `Max-Age=${Math.max(1, Math.floor(sessionTtlMs / 1000))}`];
    if (secureCookies) attributes.push('Secure');
    res.writeHead(303, {
      Location: '/',
      'Set-Cookie': attributes.join('; '),
      'Cache-Control': 'no-store',
      'Referrer-Policy': 'no-referrer',
      'X-Content-Type-Options': 'nosniff',
      'X-Frame-Options': 'DENY',
    });
    res.end();
  }

  async function handleApi(req: IncomingMessage, res: ServerResponse, rawPath: string): Promise<void> {
    const session = sessionValid(req);
    if (session !== 'ok') {
      sendError(res, session === 'expired' ? 'SESSION_EXPIRED' : 'UNAUTHENTICATED', session === 'expired' ? 'session has expired' : 'a valid local session is required');
      return;
    }
    const method = (req.method ?? 'GET').toUpperCase();
    const receiptRoute = RECEIPTS_PATH.exec(rawPath);
    const receiptRunId = receiptRoute === null ? null : decodeSegment(receiptRoute[1] ?? '');
    if (receiptRoute !== null && method === 'GET') {
      if (receiptRunId === null || !isRunId(receiptRunId)) {
        sendError(res, 'BAD_REQUEST', 'invalid run id');
        return;
      }
      try {
        const ledger = await localReceipts.read(receiptRunId);
        if (!isLocalReceiptLedger(ledger)) throw new Error('invalid local receipt ledger');
        sendJson(res, 200, makeApiSuccess(ledger));
      } catch {
        sendError(res, 'INTERNAL_ERROR', 'could not read application-local receipts');
      }
      return;
    }
    if (receiptRoute !== null && method === 'DELETE') {
      if (req.headers.origin !== origin) {
        sendError(res, 'FORBIDDEN', 'write Origin does not match this local application');
        return;
      }
      if (receiptRunId === null || !isRunId(receiptRunId)) {
        sendError(res, 'BAD_REQUEST', 'invalid run id');
        return;
      }
      try {
        const cleared = await localReceipts.clear(receiptRunId);
        if (!isLocalReceiptClear(cleared)) throw new Error('invalid local receipt clear result');
        sendJson(res, 200, makeApiSuccess(cleared));
      } catch {
        sendError(res, 'INTERNAL_ERROR', 'could not clear application-local receipts');
      }
      return;
    }
    const isWrite = !SAFE_METHODS.has(method);
    if (isWrite) {
      if (method === 'OPTIONS') {
        sendError(res, 'FORBIDDEN', 'cross-origin preflight is not allowed');
        return;
      }
      if (req.headers.origin !== origin) {
        sendError(res, 'FORBIDDEN', 'write Origin does not match this local application');
        return;
      }
      if (mediaType(req.headers['content-type']) !== 'application/json') {
        sendError(res, 'UNSUPPORTED_MEDIA_TYPE', 'write requests require application/json');
        return;
      }
      const body = await readBounded(req, bodyLimit);
      if (!body.ok) {
        sendError(res, body.code, body.code === 'PAYLOAD_TOO_LARGE' ? 'request body exceeds the configured limit' : 'request body is invalid');
        return;
      }
      let parsedBody: unknown;
      try {
        parsedBody = JSON.parse(body.body.toString('utf8'));
      } catch {
        sendError(res, 'BAD_REQUEST', 'request body must be valid JSON');
        return;
      }
      const rawRest = rawPath.slice(APP_API_PREFIX.length);
      const rawParts = rawRest.split('/').slice(1);
      if (rawParts.length === 1 && rawParts[0] === 'preflight') {
        if (method !== 'POST') { sendError(res, 'BAD_REQUEST', 'preflight requires POST'); return; }
        const parsed = parsePreflightRequest(parsedBody);
        if (!parsed.ok) { sendError(res, 'BAD_REQUEST', 'projectPath is required'); return; }
        try {
          sendJson(res, 200, makeApiSuccess(await preflight.check(parsed.value.projectPath)));
        } catch {
          sendError(res, 'INTERNAL_ERROR', '启动前检查执行失败');
        }
        return;
      }
      if (rawParts[0] === 'supervisor') {
        await handleSupervisorWrite(req, res, rawParts, parsedBody);
        return;
      }
      if (rawParts.length === 2 && rawParts[0] === 'environment' && rawParts[1] === 'check') {
        sendJson(res, 202, makeApiSuccess(environment.startCheck()));
        return;
      }
      if (rawParts.length === 1 && rawParts[0] === 'runs-source') {
        if (method !== 'POST') { sendError(res, 'BAD_REQUEST', 'runs source changes require POST'); return; }
        const change = parseRunsSourceChange(parsedBody);
        if (change === null) { sendError(res, 'BAD_REQUEST', '请选择目录，或恢复默认运行目录。'); return; }
        try {
          const snapshot = "reset" in change
            ? await runsSourceStore.reset()
            : await runsSourceStore.select(change.path);
          runsDir = resolve(snapshot.currentPath);
          sendJson(res, 200, makeApiSuccess(assertContract(snapshot, isRunsSourceSnapshot, 'runs source')));
        } catch (error) {
          if (error instanceof RunsSourceInputError) {
            sendError(res, 'BAD_REQUEST', error.message);
            return;
          }
          throw error;
        }
        return;
      }
      if (rawParts.length === 1 && rawParts[0] === 'settings') {
        try {
          sendJson(res, 200, makeApiSuccess(await settingsStore.save(parsedBody)));
        } catch (error) {
          if (error instanceof SettingsValidationError) {
            sendError(res, 'BAD_REQUEST', `设置未保存：${error.issues.slice(0, 4).join('；')}`);
            return;
          }
          throw error;
        }
        return;
      }
      const runId = rawParts[0] === 'runs' && rawParts[1] !== undefined ? decodeSegment(rawParts[1]) : null;
      if (runId !== null && isRunId(runId)) {
        if (rawParts.length === 3 && rawParts[2] === 'receipts') {
          if (method !== 'POST') {
            sendError(res, 'NOT_FOUND', 'application-local receipt writes require POST');
            return;
          }
          try {
            const receipt = await localReceipts.recordClientFailure(runId, parsedBody);
            sendJson(res, 201, makeApiSuccess(receipt));
          } catch (error) {
            if (error instanceof LocalReceiptInputError) {
              sendError(res, 'BAD_REQUEST', 'only an observed client network failure can be recorded here');
              return;
            }
            sendError(res, 'INTERNAL_ERROR', 'could not store application-local receipt');
          }
          return;
        }
        if (rawParts.length === 3 && rawParts[2] === 'control') {
          if (method !== 'POST') {
            sendControlJson(res, 405, { ok: false, error: { code: 'METHOD_NOT_ALLOWED', message: 'control requires POST' } }, { Allow: 'POST' });
            return;
          }
          const queued = await submitControl(runsDir, runId, req.headers['idempotency-key'], parsedBody);
          // Receipt persistence is an application-local convenience and never
          // participates in the queue's result or in formal run evidence.
          await localReceipts.recordControl(runId, req.headers['idempotency-key'], parsedBody, queued).catch(() => undefined);
          sendControlJson(res, queued.status, queued.body);
          return;
        }
        const seal = await readSealState(join(runsDir, runId)).catch(() => ({ kind: 'invalid' as const }));
        if (seal.kind === 'sealed') {
          sendError(res, 'RUN_SEALED', 'run is sealed and read-only');
          return;
        }
        if (rawParts.length === 3 && rawParts[2] === 'layout') {
          if (method !== 'PUT') {
            sendError(res, 'NOT_FOUND', 'layout writes require PUT');
            return;
          }
          try {
            await writeRunLayout(runsDir, runId, parsedBody);
          } catch (error) {
            if (error instanceof LayoutWriteError) {
              if (error.code === 'INVALID') sendError(res, 'BAD_REQUEST', error.message);
              else if (error.code === 'SEALED') sendError(res, 'RUN_SEALED', error.message);
              else sendError(res, 'INTERNAL_ERROR', error.message);
              return;
            }
            sendError(res, 'INTERNAL_ERROR', 'layout write failed');
            return;
          }
          res.writeHead(204, { 'Cache-Control': 'no-store' });
          res.end();
          return;
        }
      }
      sendError(res, 'NOT_FOUND', 'write capability is not available in this step');
      return;
    }
    const rest = rawPath.slice(APP_API_PREFIX.length);
    if (rest === '' || rest === '/') {
      sendError(res, 'NOT_FOUND', 'unknown API endpoint');
      return;
    }
    if (!rest.startsWith('/')) {
      sendError(res, 'NOT_FOUND', 'unknown API endpoint');
      return;
    }
    const rawParts = rest.split('/').slice(1);
    const dataRoot = rawParts.length === 4 && rawParts[0] === 'runs' && rawParts[2] === 'data' && rawParts[3] === '';
    if (rawParts.length === 0) {
      sendError(res, 'NOT_FOUND', 'unknown API endpoint');
      return;
    }
    const segments: string[] = [];
    for (const raw of rawParts) {
      if (raw === '' && rawParts.length > 1 && !dataRoot) {
        sendError(res, 'BAD_REQUEST', 'path contains an empty segment');
        return;
      }
      if (raw === '') continue;
      const decoded = decodeSegment(raw);
      if (decoded === null) {
        sendError(res, 'FORBIDDEN', 'path outside the read whitelist');
        return;
      }
      segments.push(decoded);
    }
    if (segments.length === 1 && segments[0] === 'supervisor') {
      if (supervisor === undefined) { sendError(res, 'NOT_FOUND', 'supervisor is not attached to this service'); return; }
      const snapshot: SupervisorSnapshot = supervisor.snapshot();
      sendJson(res, 200, makeApiSuccess(snapshot));
      return;
    }
    if (segments.length === 2 && segments[0] === 'app' && segments[1] === 'info') {
      sendJson(res, 200, makeApiSuccess(assertContract(appInfo, isAppInfo, 'app info')));
      return;
    }
    if (segments.length === 1 && segments[0] === 'settings') {
      sendJson(res, 200, makeApiSuccess(await settingsStore.load()));
      return;
    }
    if (segments.length === 1 && segments[0] === 'roles') {
      try {
        sendJson(res, 200, makeApiSuccess(await readRolesCatalog(projectRoot)));
      } catch {
        sendError(res, 'INTERNAL_ERROR', '角色配置读取失败');
      }
      return;
    }
    if (segments.length === 1 && segments[0] === 'runs-source') {
      sendJson(res, 200, makeApiSuccess(assertContract(runsSourceStore.snapshot(), isRunsSourceSnapshot, 'runs source')));
      return;
    }
    if (segments.length === 1 && segments[0] === 'environment') {
      sendJson(res, 200, makeApiSuccess(environment.snapshot()));
      return;
    }
    if (segments.length === 1 && segments[0] === 'capabilities') {
      sendJson(res, 200, makeApiSuccess({ items: environment.capabilities() }));
      return;
    }
    if (segments.length === 1 && segments[0] === 'about') {
      sendJson(res, 200, makeApiSuccess(about()));
      return;
    }
    if (segments.length === 1 && segments[0] === 'diagnostics') {
      const bundle: DiagnosticsBundle = diagnostics.exportBundle();
      sendJson(res, 200, makeApiSuccess(bundle));
      return;
    }
    if (segments[0] === 'runs' && segments.length === 1) {
      const runs: RunSummary[] = [];
      let entries;
      try {
        entries = await fsp.readdir(runsDir, { withFileTypes: true });
      } catch (error) {
        if (errorCode(error) === 'ENOENT') {
          const empty: RunsList = { runs: [] };
          sendJson(res, 200, makeApiSuccess(empty));
          return;
        }
        sendError(res, 'INTERNAL_ERROR', 'could not enumerate runs');
        return;
      }
      for (const entry of entries) {
        if (!entry.isDirectory() || !isRunId(entry.name)) continue;
        const summary = await buildSummary(runsDir, entry.name);
        if (summary !== null) runs.push(summary);
      }
      runs.sort((a, b) => b.runId.localeCompare(a.runId));
      const list: RunsList = { runs };
      sendJson(res, 200, makeApiSuccess(assertContract(list, isRunsList, 'runs list')));
      return;
    }
    if (segments[0] === 'runs' && segments.length >= 2) {
      const runId = segments[1];
      if (!isRunId(runId)) {
        sendError(res, 'BAD_REQUEST', 'invalid run id');
        return;
      }
      if (segments.length === 2) {
        const detail = await buildDetail(runsDir, runId);
        if (detail === null) {
          sendError(res, 'NOT_FOUND', 'run not found');
          return;
        }
        sendJson(res, 200, makeApiSuccess(assertContract(detail, isRunDetail, 'run detail')));
        return;
      }
      if (segments[2] === 'data' && segments.length >= 3) {
        const rel = segments.slice(3).join('/');
        const query = new URL(req.url ?? '/', 'http://local').searchParams;
        const view = query.get('view');
        if (view === 'preview' || view === 'event-page') {
          const defaultLimit = view === 'preview' ? RUN_PREVIEW_MAX_BYTES : RUN_EVENT_PAGE_DEFAULT_BYTES;
          const maximum = view === 'preview' ? RUN_PREVIEW_MAX_BYTES : RUN_EVENT_PAGE_MAX_BYTES;
          const limit = parseBoundedInteger(query.get('limitBytes'), defaultLimit, maximum);
          if (limit === null) {
            sendError(res, 'BAD_REQUEST', 'invalid byte limit');
            return;
          }
          if (view === 'preview') {
            const preview = await readRunPreview(runsDir, runId, rel, limit);
            if ('error' in preview) {
              sendError(res, preview.error, preview.error === 'BAD_REQUEST' ? 'preview requires a published file' : 'run data unavailable');
              return;
            }
            sendJson(res, 200, makeApiSuccess(assertContract(preview.result, isRunDataPreview, 'run data preview')));
            return;
          }
          if (rel !== 'events.jsonl' || query.has('before') && !/^\d{1,16}$/.test(query.get('before') ?? '')) {
            if (rel === 'events.jsonl') {
              sendError(res, 'BAD_REQUEST', 'invalid event byte cursor');
              return;
            }
            sendError(res, 'BAD_REQUEST', 'event pages require events.jsonl');
            return;
          }
          const page = await readRunEventPage(runsDir, runId, query.get('before'), limit);
          if ('error' in page) {
            sendError(res, page.error, page.error === 'BAD_REQUEST' ? 'event page requires a byte cursor' : 'run data unavailable');
            return;
          }
          sendJson(res, 200, makeApiSuccess(assertContract(page.result, isRunEventPage, 'run event page')));
          return;
        }
        const data = await readRunData(runsDir, runId, rel);
        if ('error' in data) {
          sendError(res, data.error, data.error === 'FORBIDDEN' ? 'path outside the published read whitelist' : 'run or data not found');
          return;
        }
        sendJson(res, 200, makeApiSuccess(assertContract(data.result, isRunDataResult, 'run data')));
        return;
      }
    }
    sendError(res, 'NOT_FOUND', 'unknown API endpoint');
  }

  async function serveStatic(req: IncomingMessage, res: ServerResponse, rawPath: string): Promise<void> {
    if (!SAFE_METHODS.has((req.method ?? 'GET').toUpperCase())) {
      sendError(res, 'FORBIDDEN', 'static resources are read-only', { Allow: 'GET, HEAD' });
      return;
    }
    let decoded: string;
    try {
      decoded = decodeURIComponent(rawPath);
    } catch {
      sendError(res, 'BAD_REQUEST', 'invalid path encoding');
      return;
    }
    // `/start`, `/runs/:runId` and its `/run/:runId` alias are client-side entries, not run files.
    // Serve the built SPA document for these known routes only; keep malformed
    // or unrelated paths as static 404s instead of a catch-all history fallback.
    const runEntry = /^\/runs?\/([^/]+)\/?$/.exec(decoded);
    if (decoded === '/' || decoded === '/start' || (runEntry !== null && isRunId(runEntry[1]))) decoded = '/index.html';
    if (decoded.includes('\\') || decoded.includes('\0')) {
      sendError(res, 'FORBIDDEN', 'path outside the static root');
      return;
    }
    const parts = decoded.split('/').filter(Boolean);
    if (parts.length === 0 || parts.some((part) => part === '.' || part === '..' || part.startsWith('.'))) {
      sendError(res, 'FORBIDDEN', 'path outside the static root');
      return;
    }
    let root: string;
    let real: string;
    try {
      root = await fsp.realpath(assetsDir);
      const target = resolve(root, ...parts);
      if (target !== root && !target.startsWith(`${root}${sep}`)) {
        sendError(res, 'FORBIDDEN', 'path outside the static root');
        return;
      }
      real = await fsp.realpath(target);
      if (!real.startsWith(`${root}${sep}`)) {
        sendError(res, 'FORBIDDEN', 'path outside the static root');
        return;
      }
      const stat = await fsp.stat(real);
      if (!stat.isFile()) throw new Error('not a regular file');
    } catch {
      sendError(res, 'NOT_FOUND', 'static resource not found');
      return;
    }
    try {
      const content = await fsp.readFile(real);
      const headers: Headers = {
        'Content-Type': MIME[extname(real).toLowerCase()] ?? 'application/octet-stream',
        'Content-Security-Policy': STATIC_CSP,
        'X-Frame-Options': 'DENY',
        'Cross-Origin-Resource-Policy': 'same-origin',
      };
      if (extname(real).toLowerCase() === '.html') headers['Referrer-Policy'] = 'no-referrer';
      send(res, 200, req.method === 'HEAD' ? '' : content, headers);
    } catch {
      sendError(res, 'INTERNAL_ERROR', 'could not read static resource');
    }
  }

  const server: Server = createServer((req, res) => {
    void (async () => {
      const rawUrl = req.url ?? '/';
      if (!rawUrl.startsWith('/') || rawUrl.includes('\0')) {
        sendError(res, 'BAD_REQUEST', 'invalid request target');
        return;
      }
      if (req.headers.host !== `${HOST}:${port}`) {
        sendError(res, 'FORBIDDEN', 'unexpected Host header');
        return;
      }
      const queryIndex = rawUrl.indexOf('?');
      const rawPath = queryIndex === -1 ? rawUrl : rawUrl.slice(0, queryIndex);
      const pathWithoutQuery = rawPath;
      if (pathWithoutQuery.includes('\\') || pathWithoutQuery.split('/').some((part) => part === '.' || part === '..')) {
        sendError(res, 'FORBIDDEN', 'path traversal is not allowed');
        return;
      }
      if (pathWithoutQuery === APP_BOOTSTRAP_PATH) {
        await handleBootstrap(req, res, rawUrl);
        return;
      }
      if (pathWithoutQuery === APP_API_PREFIX || pathWithoutQuery.startsWith(`${APP_API_PREFIX}/`)) {
        await handleApi(req, res, pathWithoutQuery);
        return;
      }
      await serveStatic(req, res, pathWithoutQuery);
    })().catch((error: unknown) => {
      errorLog.record(`${req.method ?? '?'} ${(req.url ?? '/').split('?')[0] ?? '/'}`, error);
      console.error(`app service: ${req.method ?? '?'} request failed: ${errorMessage(error)}`);
      if (!res.headersSent) sendError(res, 'INTERNAL_ERROR', 'internal application service error');
      else if (!res.destroyed) res.destroy();
    });
  });

  return {
    appInfo,
    async start(): Promise<AppServiceAddress> {
      if (started) return Promise.reject(new Error('App service can only be started once.'));
      if (closed) return Promise.reject(new Error('App service is already closed.'));
      started = true;
      await runsSourceStore.load();
      runsDir = resolve(runsSourceStore.snapshot().currentPath);
      return new Promise<AppServiceAddress>((done, reject) => {
        let attempts = 0;
        const onError = (error: Error): void => {
          server.off('listening', onListening);
          reject(error);
        };
        const onListening = (): void => {
          server.off('error', onError);
          const address = server.address();
          if (address === null || typeof address === 'string') {
            reject(new Error('App service did not receive a TCP address.'));
            return;
          }
          attempts += 1;
          if (FETCH_BLOCKED_PORTS.has(address.port)) {
            if (attempts >= MAX_PORT_ATTEMPTS) {
              reject(new Error('App service could not acquire a fetch-compatible loopback port.'));
              return;
            }
            server.close(() => {
              if (closed) { reject(new Error('App service closed while selecting a port.')); return; }
              server.once('error', onError);
              server.once('listening', onListening);
              server.listen(0, HOST);
            });
            return;
          }
          port = address.port;
          origin = `http://${HOST}:${port}`;
          const value = randomBytes(32).toString('base64url');
          ticket = { value, expiresAt: now() + ticketTtlMs, used: false };
          cleanupTimer = setInterval(() => {
            const current = now();
            for (const [token, session] of sessions) if (session.expiresAt <= current) sessions.delete(token);
            if (ticket !== null && ticket.expiresAt <= current) ticket = null;
          }, Math.max(250, Math.min(60_000, Math.floor(sessionTtlMs / 2))));
          cleanupTimer.unref();
          server.on('error', (error: Error) => console.error(`app service error: ${error.message}`));
          done({ origin, port, bootstrapUrl: `${origin}${APP_BOOTSTRAP_PATH}?ticket=${encodeURIComponent(value)}` });
        };
        server.once('error', onError);
        server.once('listening', onListening);
        server.listen(0, HOST);
      });
    },
    close(): Promise<void> {
      if (closed) return Promise.resolve();
      closed = true;
      if (cleanupTimer !== null) {
        clearInterval(cleanupTimer);
        cleanupTimer = null;
      }
      sessions.clear();
      ticket = null;
      if (!server.listening) return Promise.resolve();
      return new Promise<void>((done) => {
        server.close(() => done());
        server.closeAllConnections();
      });
    },
  };
}
