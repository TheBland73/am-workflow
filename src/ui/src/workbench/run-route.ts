import { isRunId } from "../../../shared/app-contract.ts";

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
