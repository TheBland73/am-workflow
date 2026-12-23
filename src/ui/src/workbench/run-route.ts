import { isRunId } from "../../../shared/app-contract.ts";
import type { NavigationLocation } from "../core/registry/types";

/** Read the run identity from `/runs/:runId` (or `/run/:runId`); reject malformed segments. */
export function runIdFromPath(pathname: string): string | null {
  const match = /^\/runs?\/([^/]+)\/?$/.exec(pathname);
  if (!match) return null;
  try {
    const id = decodeURIComponent(match[1] ?? "");
    return isRunId(id) ? id : null;
  } catch {
    return null;
  }
}

/** Canonical same-origin path for switching to a run. */
export function runPath(runId: string): string {
  return `/runs/${encodeURIComponent(runId)}`;
}

/**
 * Run-scoped contributions only exist on the full-page run workbench. A shell
 * host must hand a navigation carrying a run identity to that route instead of
 * trying to resolve a run module inside its own app-scoped registry.
 */
export function runPathFromNavigation(location: Pick<NavigationLocation, "runId">): string | null {
  const runId = location.runId;
  return runId !== undefined && isRunId(runId) ? runPath(runId) : null;
}
