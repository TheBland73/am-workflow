/**
 * V2-06: process supervision is deliberately separate from the formal run
 * state machine. These DTOs describe processes owned by this application;
 * `formalStatus` is only ever a read-only projection of state.json.
 */
import { isPlainObject, isRunId, isRunStatus, type RunStatus } from './app-contract.ts';

export const SUPERVISOR_API_PREFIX = '/api/supervisor' as const;
export const SUPERVISOR_RECORD_VERSION = 1 as const;

export interface RuntimeCapabilities {
  readonly startNewRun: boolean;
  readonly resumeExistingRun: boolean;
  readonly submitControlledCommand: boolean;
  readonly terminateProcessTree: boolean;
}

export interface RuntimeCapabilityEvidence {
  readonly adapter: string;
  readonly probedAt: string;
  readonly detail: string;
}

export interface ProcessIdentity {
  readonly pid: number;
  readonly createdAt: string;
  readonly commandLine: string;
  readonly kind: 'windows' | 'posix';
  readonly processGroupId: number | null;
}

export type ProcessIdentityState = 'same' | 'absent' | 'different' | 'unknown';

export interface ProcessExit {
  readonly code: number | null;
  readonly signal: string | null;
  readonly exitedAt: string;
}

export type ProcessState = 'starting' | 'alive' | 'stopping' | 'exited' | 'termination_failed';
export type AttributionState = 'pending' | 'confirmed' | 'unconfirmed';

/** Metadata persisted outside runs/. It is never a substitute for run state. */
export interface SupervisionRecord {
  readonly version: typeof SUPERVISOR_RECORD_VERSION;
  readonly supervisionId: string;
  readonly projectPath: string;
  readonly ideaSummary: string;
  readonly argsSummary: readonly string[];
  readonly pid: number;
  readonly identity: ProcessIdentity;
  readonly startedAt: string;
  readonly runId: string | null;
  readonly attribution: AttributionState;
  readonly attributionNote: string | null;
  readonly processState: ProcessState;
  readonly exit: ProcessExit | null;
  readonly formalStatus: RunStatus | null;
  readonly formalUpdatedAt: string | null;
  readonly lastError: string | null;
}

export type SupervisorNoticeKind =
  | 'prior_run_alive'
  | 'prior_run_interrupted'
  | 'ownership_unconfirmed';

export interface SupervisorNotice {
  readonly kind: SupervisorNoticeKind;
  readonly supervisionId: string;
  readonly projectPath: string;
  readonly runId: string | null;
  readonly actionable: boolean;
  readonly message: string;
}

export interface SupervisorSnapshot {
  readonly capabilities: RuntimeCapabilities;
  readonly evidence: RuntimeCapabilityEvidence;
  readonly records: readonly SupervisionRecord[];
  readonly notices: readonly SupervisorNotice[];
}

export interface SupervisorStartResult {
  readonly supervision: SupervisionRecord;
}

export interface SupervisorStopRequest {
  readonly force: boolean;
}

export interface SupervisorPauseRequest {
  readonly kill_running: false;
}

export interface SupervisorOperationResult {
  readonly supervision: SupervisionRecord;
  readonly confirmed: boolean;
}

export interface ResumeExistingResult {
  readonly resumed: true;
  readonly runId: string;
  readonly adapter: string;
  readonly detail: string;
}

export type SupervisorErrorCode =
  | 'SUPERVISOR_CONFLICT'
  | 'CAPABILITY_UNAVAILABLE'
  | 'SUPERVISOR_NOT_FOUND'
  | 'SUPERVISOR_BAD_REQUEST'
  | 'SUPERVISOR_PROCESS_LOST';

export class SupervisorError extends Error {
  readonly code: SupervisorErrorCode;
  constructor(code: SupervisorErrorCode, message: string) {
    super(message);
    this.name = 'SupervisorError';
    this.code = code;
  }
}

export function isProcessIdentity(value: unknown): value is ProcessIdentity {
  return isPlainObject(value)
    && typeof value.pid === 'number' && Number.isSafeInteger(value.pid) && value.pid > 0
    && typeof value.createdAt === 'string' && value.createdAt.length > 0
    && typeof value.commandLine === 'string' && value.commandLine.length > 0
    && (value.kind === 'windows' || value.kind === 'posix')
    && (value.processGroupId === null || (typeof value.processGroupId === 'number' && Number.isSafeInteger(value.processGroupId) && value.processGroupId > 0));
}

export function isSupervisionRecord(value: unknown): value is SupervisionRecord {
  if (!isPlainObject(value)) return false;
  return value.version === SUPERVISOR_RECORD_VERSION
    && typeof value.supervisionId === 'string' && value.supervisionId.length > 0
    && typeof value.projectPath === 'string' && value.projectPath.length > 0
    && typeof value.ideaSummary === 'string'
    && Array.isArray(value.argsSummary) && value.argsSummary.every((item) => typeof item === 'string')
    && typeof value.pid === 'number' && Number.isSafeInteger(value.pid)
    && isProcessIdentity(value.identity)
    && typeof value.startedAt === 'string'
    && (value.runId === null || isRunId(value.runId))
    && (value.attribution === 'pending' || value.attribution === 'confirmed' || value.attribution === 'unconfirmed')
    && (value.attributionNote === null || typeof value.attributionNote === 'string')
    && ['starting', 'alive', 'stopping', 'exited', 'termination_failed'].includes(String(value.processState))
    && (value.exit === null || (isPlainObject(value.exit) && (value.exit.code === null || typeof value.exit.code === 'number') && (value.exit.signal === null || typeof value.exit.signal === 'string') && typeof value.exit.exitedAt === 'string'))
    && (value.formalStatus === null || isRunStatus(value.formalStatus))
    && (value.formalUpdatedAt === null || typeof value.formalUpdatedAt === 'string')
    && (value.lastError === null || typeof value.lastError === 'string');
}

export function isRuntimeCapabilities(value: unknown): value is RuntimeCapabilities {
  return isPlainObject(value)
    && typeof value.startNewRun === 'boolean'
    && typeof value.resumeExistingRun === 'boolean'
    && typeof value.submitControlledCommand === 'boolean'
    && typeof value.terminateProcessTree === 'boolean';
}

export function parseSupervisorStopRequest(body: unknown): { readonly ok: true; readonly value: SupervisorStopRequest } | { readonly ok: false; readonly message: string } {
  if (!isPlainObject(body) || typeof body.force !== 'boolean' || Object.keys(body).some((key) => key !== 'force')) {
    return { ok: false, message: 'body must be {"force": boolean}' };
  }
  return { ok: true, value: { force: body.force } };
}

export function parseSupervisorPauseRequest(body: unknown): { readonly ok: true; readonly value: SupervisorPauseRequest } | { readonly ok: false; readonly message: string } {
  if (!isPlainObject(body) || body.kill_running !== false || Object.keys(body).some((key) => key !== 'kill_running')) {
    return { ok: false, message: 'pause only accepts {"kill_running": false}; force termination uses stop' };
  }
  return { ok: true, value: { kill_running: false } };
}
