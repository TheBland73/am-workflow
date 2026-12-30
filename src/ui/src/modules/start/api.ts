import type { PreflightResult, StartRunRequest } from '../../../../shared/app-contract.ts';
import type { ResumeExistingResult, SupervisorSnapshot, SupervisorStartResult } from '../../../../shared/supervisor-contract.ts';
import { apiRequest } from '../../shell/preferences.tsx';

export interface StartApi {
  preflight(projectPath: string): Promise<PreflightResult>;
  start(request: StartRunRequest, idempotencyKey: string): Promise<SupervisorStartResult>;
  supervisor(): Promise<SupervisorSnapshot>;
  resume(runId: string): Promise<ResumeExistingResult>;
}

export interface RecentProject {
  readonly path: string;
  readonly label: string;
}

export const RECENT_PROJECTS_KEY = 'se.start.recent-projects.v1';
export const IDEA_MAX_LENGTH = 32_000;
export const IDEMPOTENCY_KEY_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$/;

/** One key per confirmation attempt; retries reuse the key held by that confirmation. */
export function newIdempotencyKey(): string {
  const random = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}`;
  return `start-${random}`;
}

export function projectLabel(path: string): string {
  const parts = path.replace(/[\\/]+$/, '').split(/[\\/]/).filter(Boolean);
  return parts.at(-1) ?? path;
}

export function readRecentProjects(): RecentProject[] {
  try {
    const raw = window.localStorage.getItem(RECENT_PROJECTS_KEY);
    if (raw === null) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const seen = new Set<string>();
    const result: RecentProject[] = [];
    for (const item of parsed) {
      if (typeof item !== 'object' || item === null) continue;
      const path = (item as { path?: unknown }).path;
      if (typeof path !== 'string' || path.trim() === '' || seen.has(path)) continue;
      seen.add(path);
      result.push({ path, label: projectLabel(path) });
      if (result.length === 5) break;
    }
    return result;
  } catch {
    return [];
  }
}

export function rememberRecentProject(projectPath: string): RecentProject[] {
  const next: RecentProject[] = [
    { path: projectPath, label: projectLabel(projectPath) },
    ...readRecentProjects().filter((item) => item.path !== projectPath),
  ].slice(0, 5);
  try {
    window.localStorage.setItem(RECENT_PROJECTS_KEY, JSON.stringify(next));
  } catch {
    // A full or unavailable localStorage never turns an accepted start into a failure.
  }
  return next;
}

function jsonBody(value: unknown): string {
  return JSON.stringify(value);
}

export function createStartApi(): StartApi {
  return {
    preflight(projectPath) {
      return apiRequest<PreflightResult>('/api/preflight', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: jsonBody({ projectPath }),
      });
    },
    start(request, idempotencyKey) {
      return apiRequest<SupervisorStartResult>('/api/supervisor/runs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Idempotency-Key': idempotencyKey },
        body: jsonBody(request),
      });
    },
    supervisor() {
      return apiRequest<SupervisorSnapshot>('/api/supervisor');
    },
    resume(runId) {
      return apiRequest<ResumeExistingResult>(`/api/supervisor/runs/${encodeURIComponent(runId)}/resume`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      });
    },
  };
}
