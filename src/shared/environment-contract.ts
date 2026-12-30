/** Real preflight results shared by the settings page, start wizard and home summary. */
export const ENVIRONMENT_CHECK_IDS = [
  'os-architecture',
  'python-runtime',
  'project-access',
  'loopback-port',
  'git',
  'uv',
  'model-credential',
] as const;
export type EnvironmentCheckId = (typeof ENVIRONMENT_CHECK_IDS)[number];

export type EnvironmentCheckGroup = 'required' | 'optional' | 'credentials';
export type EnvironmentCheckStatus = 'ready' | 'warning' | 'fail' | 'unknown';
export type EnvironmentReadiness = 'unchecked' | 'checking' | 'ready' | 'warning' | 'blocked' | 'unknown';

export interface EnvironmentCheck {
  readonly id: EnvironmentCheckId;
  readonly label: string;
  readonly group: EnvironmentCheckGroup;
  readonly required: boolean;
  readonly status: EnvironmentCheckStatus;
  readonly summary: string;
  readonly detail: string;
  readonly version: string | null;
  readonly location: string | null;
  readonly hint: string | null;
  readonly checkedAt: string;
}

export interface EnvironmentSnapshot {
  readonly state: 'unchecked' | 'checking' | 'checked';
  /** Aggregate of the current run only. Never carried over from an older run. */
  readonly readiness: EnvironmentReadiness;
  readonly checkedAt: string | null;
  readonly startedAt: string | null;
  readonly durationMs: number | null;
  readonly checks: readonly EnvironmentCheck[];
}

export const UNCHECKED_ENVIRONMENT: EnvironmentSnapshot = Object.freeze({
  state: 'unchecked',
  readiness: 'unchecked',
  checkedAt: null,
  startedAt: null,
  durationMs: null,
  checks: [],
});

export interface CapabilityItem {
  readonly id: string;
  readonly label: string;
  readonly active: boolean;
  readonly detail: string;
}

export function isEnvironmentSnapshot(value: unknown): value is EnvironmentSnapshot {
  if (typeof value !== 'object' || value === null) return false;
  const candidate = value as Partial<EnvironmentSnapshot>;
  return (candidate.state === 'unchecked' || candidate.state === 'checking' || candidate.state === 'checked')
    && typeof candidate.readiness === 'string'
    && Array.isArray(candidate.checks);
}
