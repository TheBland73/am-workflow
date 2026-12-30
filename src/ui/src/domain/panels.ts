/** Pure read-only panel parsing (spec-ui §2.2/§2.3, spec-doc-contracts §2/§3.9). */

import { isDocStatus, isRoleCode, type DocStatus, type RoleCode } from "./status";
import { isPlainObject } from "./types";

export const NINE_ARTIFACTS = [
  "proposal.md", "requirement.md", "spec.md", "design.md", "task.md",
  "test.md", "discussion.md", "changelog.ndjson", "CHANGELOG.md",
] as const;
export const MANIFEST_EVALUATION_FIELDS = [
  "cycle_id", "policy_version", "template_version", "checklist_version", "max_revisions",
] as const;
export const DOC_STATUS_WARNING = "未知状态值";

export function stripBom(text: string): string {
  return text.charCodeAt(0) === 0xfeff ? text.slice(1) : text;
}

/** Extract frontmatter doc_status; only draft/approved/frozen are valid states. */
export function parseDocStatus(text: string): DocStatus | null {
  const normalized = stripBom(text).replace(/\r\n/g, "\n");
  if (!normalized.startsWith("---\n")) return null;
  const end = normalized.indexOf("\n---", 4);
  if (end < 0) return null;
  for (const line of normalized.slice(4, end).split("\n")) {
    const colon = line.indexOf(":");
    if (colon < 0 || line.slice(0, colon).trim() !== "doc_status") continue;
    const raw = line.slice(colon + 1).trim().replace(/^["']|["']$/g, "");
    return isDocStatus(raw) ? raw : null;
  }
  return null;
}

export interface ChangelogRow { seq: number; line: number; raw: Record<string, unknown>; }

export function parseChangelog(text: string): ChangelogRow[] {
  const rows: ChangelogRow[] = [];
  stripBom(text).split(/\r?\n/).forEach((line, index) => {
    if (line.trim() === "") return;
    try {
      const value: unknown = JSON.parse(line);
      if (isPlainObject(value) && typeof value.seq === "number" && Number.isInteger(value.seq)) {
        rows.push({ seq: value.seq, line: index, raw: value });
      }
    } catch {
      // Malformed ndjson lines are ignored; the panel never fabricates rows.
    }
  });
  return rows.sort((a, b) => a.seq - b.seq || a.line - b.line);
}

export interface ManifestRoleView { role: RoleCode; model: string; executor: string; }

const isExecutor = (value: unknown): value is "cli" | "direct" => value === "cli" || value === "direct";

export function manifestRoleViews(manifest: Record<string, unknown> | null): ManifestRoleView[] {
  if (!manifest || !Array.isArray(manifest.roles)) return [];
  const views: ManifestRoleView[] = [];
  const seen = new Set<string>();
  for (const raw of manifest.roles) {
    if (!isPlainObject(raw) || !isRoleCode(raw.role) || seen.has(raw.role)) continue;
    seen.add(raw.role);
    views.push({
      role: raw.role,
      model: typeof raw.model === "string" && raw.model !== "" ? raw.model : "—",
      executor: isExecutor(raw.executor) ? raw.executor : "—",
    });
  }
  return views;
}

export function manifestVersions(manifest: Record<string, unknown> | null): Array<[string, string]> {
  if (!manifest || !isPlainObject(manifest.versions)) return [];
  return Object.entries(manifest.versions).map(([key, value]) => [
    key,
    typeof value === "string" || typeof value === "number" ? String(value) : "—",
  ]);
}

export function manifestEvaluationValue(manifest: Record<string, unknown> | null, field: string): string {
  const evaluation = manifest && isPlainObject(manifest.evaluation) ? manifest.evaluation : null;
  const value = evaluation ? evaluation[field] : undefined;
  return typeof value === "string" || typeof value === "number" ? String(value) : "—";
}

export interface RejectedEntryLike { name: string; type: "dir" | "file"; }
export interface RejectedGroup { base: string; commandFile: string | null; reasonFile: string | null; }

export function groupRejected(entries: readonly RejectedEntryLike[]): RejectedGroup[] {
  const groups = new Map<string, RejectedGroup>();
  for (const entry of entries) {
    if (entry.type !== "file") continue;
    let base: string | null = null;
    let kind: "command" | "reason" | null = null;
    if (entry.name.endsWith(".reason.json")) {
      base = entry.name.slice(0, -".reason.json".length);
      kind = "reason";
    } else if (entry.name.endsWith(".json")) {
      base = entry.name.slice(0, -".json".length);
      kind = "command";
    }
    if (!base || !kind) continue;
    const group = groups.get(base) ?? { base, commandFile: null, reasonFile: null };
    if (kind === "command") group.commandFile = entry.name;
    else group.reasonFile = entry.name;
    groups.set(base, group);
  }
  return [...groups.values()].sort((a, b) => (a.base < b.base ? -1 : a.base > b.base ? 1 : 0));
}

export function changelogSummary(raw: Record<string, unknown>): string {
  const files = Array.isArray(raw.files_modified)
    ? raw.files_modified.map((item) => isPlainObject(item) ? `${String(item.path)}(${String(item.change)})` : String(item)).join(", ")
    : "";
  const parts: unknown[] = [raw.seq, raw.task_id, raw.ticket_id, raw.agent_role, raw.status, raw.commit, raw.reason, files];
  return parts.filter((part) => part !== undefined && part !== null && part !== "").map(String).join(" · ");
}
