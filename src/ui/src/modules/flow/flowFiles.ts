import type { FlowModel, FlowTicket } from "./model.ts";

/** A concrete file a workflow node touches, bound through its tasks' documents, scope and evidence. */
export type FlowFileKind = "doc" | "code" | "test" | "config" | "data" | "other";
export type FlowFileOrigin = "doc" | "scope" | "evidence";

export interface FlowFileRef {
  /** Normalised workspace-relative path, e.g. `artifacts/design.md` or `backend/router.py`. */
  readonly path: string;
  readonly dir: string;
  readonly name: string;
  /** Uppercase extension badge, e.g. `MD`, `PY`, `JSON`. */
  readonly ext: string;
  readonly kind: FlowFileKind;
  /** Line numbers/ranges recorded in evidence, e.g. `155-224, 251-318`. */
  readonly lines: string | null;
  readonly taskIds: readonly string[];
  readonly origins: readonly FlowFileOrigin[];
  /** Human label for known stage documents, e.g. `设计文档`. */
  readonly label: string | null;
  /** True when the run data API publishes this file and it can be previewed in place. */
  readonly previewable: boolean;
}

type Rec = Readonly<Record<string, unknown>>;

function rec(value: unknown): Rec | null {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? (value as Rec) : null;
}

function str(value: unknown): string | null {
  return typeof value === "string" && value.trim().length > 0 ? value : null;
}

/** Playbooks whose task writes a known stage document. */
const PLAYBOOK_DOCS: Readonly<Record<string, { readonly path: string; readonly label: string }>> = {
  "discussion.v1": { path: "artifacts/discussion.md", label: "讨论记录" },
  "doc-goal.v1": { path: "targets/goal.json", label: "目标文档" },
  "doc-proposal.v1": { path: "artifacts/proposal.md", label: "提案文档" },
  "doc-requirement.v1": { path: "artifacts/requirement.md", label: "需求文档" },
  "doc-spec.v1": { path: "artifacts/spec.md", label: "规格文档" },
  "doc-design.v1": { path: "artifacts/design.md", label: "设计文档" },
  "doc-test.v1": { path: "artifacts/test.md", label: "测试文档" },
  "task-plan.v1": { path: "artifacts/task.md", label: "任务拆分" },
};
const EVALUATION_PLAYBOOK = "evaluation.v1";
const EVALUATION_DOC_LABEL = "评价报告";

// Mirrors the per-file publication policy on the server (isPublishedData in app-service.ts).
const PREVIEW_ARTIFACTS = new Set([
  "proposal.md", "requirement.md", "spec.md", "design.md", "task.md", "test.md", "discussion.md", "changelog.ndjson", "CHANGELOG.md",
]);
const SIMPLE_SEGMENT = /^[A-Za-z][A-Za-z0-9._-]*$/;
const REVIEW_SEATS = new Set(["requirement.json", "feasibility.json", "delivery.json"]);
const UUID_FILE = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const EVAL_FILES = new Set(["plan.json", "request.json", "input-snapshot.json", "decision.json", "evaluation.md", "revision-request.json", "author-response.json"]);

/** True when GET /api/runs/:runId/data/<path> is allowed to return this file's text. */
export function isFlowPreviewable(path: string): boolean {
  const parts = path.split("/");
  const [area, second, third] = parts;
  if (area === "state.json" || area === "graph.json" || area === "layout.json" || area === "manifest.json") return parts.length === 1;
  if (area === "artifacts") {
    if (parts.length === 2) return PREVIEW_ARTIFACTS.has(second ?? "");
    return parts.length === 3 && second === "review" && /^[A-Za-z][A-Za-z0-9._-]*\.md$/.test(third ?? "");
  }
  if (area === "targets") {
    return parts.length === 2 && (second === "goal.json" || /^proposal-[A-Za-z0-9._-]+-r\d+\.md$/.test(second ?? ""));
  }
  if (area === "acceptances") return parts.length === 2 && /^acceptance-\d{4}\.json$/.test(second ?? "");
  if (area === "logs") {
    return parts.length === 3 && SIMPLE_SEGMENT.test(second ?? "") && (third === "result.json" || /^[A-Za-z0-9][A-Za-z0-9._-]*\.(?:log|txt)$/.test(third ?? ""));
  }
  if (area === "evaluations") {
    if (!SIMPLE_SEGMENT.test(second ?? "")) return false;
    if (parts.length === 3) return EVAL_FILES.has(third ?? "");
    if (parts.length === 4 && third === "reviews") return REVIEW_SEATS.has(parts[3] ?? "");
    return parts.length === 4 && third === "human-decisions" && /^hd-\d{4}\.(?:json|md)$/.test(parts[3] ?? "");
  }
  return false;
}

const CODE_EXT = new Set(["py", "ts", "tsx", "js", "jsx", "mjs", "cjs", "sql", "css", "html", "sh", "ps1", "go", "rs", "java", "kt", "c", "h", "cpp", "cs", "rb", "php"]);
const CONFIG_EXT = new Set(["json", "yml", "yaml", "toml", "ini", "cfg", "conf", "env", "xml"]);
const DATA_EXT = new Set(["ndjson", "csv", "tsv", "txt", "log"]);

function classify(path: string): FlowFileKind {
  const name = path.split("/").pop() ?? path;
  const ext = name.includes(".") ? name.split(".").pop()!.toLowerCase() : "";
  if (ext === "md" || ext === "mdx") return "doc";
  if (/(^|\/)tests?\//.test(path) || /(^|[._-])tests?([._-]|$)/i.test(name)) return "test";
  if (CODE_EXT.has(ext)) return "code";
  if (CONFIG_EXT.has(ext)) return "config";
  if (DATA_EXT.has(ext)) return "data";
  return "other";
}

function normalizePath(raw: string): string | null {
  const path = raw.trim().replace(/\\/g, "/").replace(/^\.\//, "").replace(/^\/+/, "").replace(/\/+/g, "/");
  if (path.length === 0 || path.split("/").some((part) => part === ".." || part === ".")) return null;
  return path;
}

const FILE_PATH = /(?:[A-Za-z0-9_.-]+\/)*[A-Za-z0-9_-][A-Za-z0-9_.-]*\.[A-Za-z][A-Za-z0-9]{0,7}/g;

function lineSpecOf(segment: string): string | null {
  const cleaned = segment.replace(/\([^)]*\)/g, " ");
  const match = /^\s*:\s*([0-9][0-9\s,\-–]*)/.exec(cleaned);
  if (match === null) return null;
  const spec = match[1]!
    .replace(/\s+/g, " ")
    .replace(/\s*,\s*/g, ", ")
    .replace(/\s*-\s*/g, "-")
    .replace(/[,\s]+$/, "")
    .trim();
  return spec.length > 0 ? spec : null;
}

/**
 * Extract concrete file paths (and optional line ranges) from a free-form evidence ref.
 * Handles refs such as `backend/router.py:248-264 (routes), backend/a.py:1,3` and `a.py:1-2; b.py:3`.
 */
export function parseEvidenceFileRefs(ref: string): Array<{ readonly path: string; readonly lines: string | null }> {
  const text = ref.replace(/\\/g, "/");
  const matches: Array<{ path: string; start: number; end: number }> = [];
  FILE_PATH.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = FILE_PATH.exec(text)) !== null) {
    const path = normalizePath(match[0]);
    if (path !== null) matches.push({ path, start: match.index, end: match.index + match[0].length });
  }
  const result: Array<{ path: string; lines: string | null }> = [];
  matches.forEach((item, index) => {
    const next = matches[index + 1]?.start ?? text.length;
    const segment = text.slice(item.end, next);
    result.push({ path: item.path, lines: lineSpecOf(segment) });
  });
  return result;
}

const EVIDENCE_FILE_TYPES = new Set(["file", "file_ref", "artifact", "artifact_ref"]);

/** Files cited by one ticket's evidence entries. */
export function ticketFileRefs(ticket: FlowTicket): Array<{ readonly path: string; readonly lines: string | null }> {
  const raw = rec(ticket.raw);
  const evidence = raw?.evidence;
  if (!Array.isArray(evidence)) return [];
  const refs: Array<{ path: string; lines: string | null }> = [];
  for (const item of evidence) {
    const entry = rec(item);
    if (entry === null) continue;
    const type = str(entry.type)?.toLowerCase() ?? "";
    const ref = str(entry.ref);
    if (ref === null || !EVIDENCE_FILE_TYPES.has(type)) continue;
    const text = ref.replace(/\\/g, "/").trim();
    const bare = normalizePath(text);
    if (bare !== null && !/\s/.test(bare)) {
      // A plain path such as `targets/goal.json`; keep line info when a trailing `:1-2` is present.
      const colon = bare.lastIndexOf(":");
      if (colon > 0 && /^[0-9][0-9,\-\s]*$/.test(bare.slice(colon + 1))) {
        refs.push({ path: bare.slice(0, colon), lines: lineSpecOf(bare.slice(colon)) });
      } else {
        refs.push({ path: bare, lines: null });
      }
      continue;
    }
    refs.push(...parseEvidenceFileRefs(ref));
  }
  return refs;
}

interface MutableFile {
  path: string;
  lines: string[];
  taskIds: string[];
  origins: FlowFileOrigin[];
  label: string | null;
}

const ORIGIN_ORDER: readonly FlowFileOrigin[] = ["doc", "scope", "evidence"];

function buildFileRef(file: MutableFile): FlowFileRef {
  const parts = file.path.split("/");
  const name = parts.pop() ?? file.path;
  const ext = name.includes(".") ? name.split(".").pop()!.toUpperCase() : "";
  return {
    path: file.path,
    dir: parts.length === 0 ? "" : `${parts.join("/")}/`,
    name,
    ext,
    kind: classify(file.path),
    lines: file.lines.length === 0 ? null : file.lines.join("; "),
    taskIds: file.taskIds,
    origins: [...file.origins].sort((a, b) => ORIGIN_ORDER.indexOf(a) - ORIGIN_ORDER.indexOf(b)),
    label: file.label,
    previewable: isFlowPreviewable(file.path),
  };
}

/**
 * Gather documents, task scope files and ticket evidence files for one diagram node.
 * Results: stage documents first (in task order), then code/config/data files by origin then path.
 */
export function flowFilesForNode(model: FlowModel, taskIds: readonly string[]): FlowFileRef[] {
  const taskById = new Map(model.tasks.map((task) => [task.id, task] as const));
  const ticketsByTask = new Map<string, FlowTicket[]>();
  for (const ticket of model.tickets) {
    if (ticket.taskId === null) continue;
    ticketsByTask.set(ticket.taskId, [...(ticketsByTask.get(ticket.taskId) ?? []), ticket]);
  }
  const files = new Map<string, MutableFile>();
  const add = (rawPath: string, origin: FlowFileOrigin, taskId: string, extra?: { lines?: string | null; label?: string }): void => {
    const path = normalizePath(rawPath);
    if (path === null) return;
    let file = files.get(path);
    if (file === undefined) {
      file = { path, lines: [], taskIds: [], origins: [], label: null };
      files.set(path, file);
    }
    if (!file.taskIds.includes(taskId)) file.taskIds.push(taskId);
    if (!file.origins.includes(origin)) file.origins.push(origin);
    if (extra?.label !== undefined && file.label === null) file.label = extra.label;
    const lines = extra?.lines ?? null;
    if (lines !== null && lines.length > 0 && !file.lines.includes(lines)) file.lines.push(lines);
  };

  for (const taskId of taskIds) {
    const task = taskById.get(taskId);
    if (task === undefined) continue;
    const playbook = str(rec(task.raw)?.playbook);
    const doc = playbook === null ? undefined : PLAYBOOK_DOCS[playbook];
    if (doc !== undefined) add(doc.path, "doc", taskId, { label: doc.label });
    if (playbook === EVALUATION_PLAYBOOK) {
      for (const ticket of ticketsByTask.get(taskId) ?? []) {
        const evaluationId = str(rec(ticket.raw)?.evaluation_id);
        if (evaluationId !== null && /^[A-Za-z0-9._-]+$/.test(evaluationId)) {
          add(`evaluations/${evaluationId}/evaluation.md`, "doc", taskId, { label: EVALUATION_DOC_LABEL });
        }
      }
    }
    for (const file of task.allowedFiles) add(file, "scope", taskId);
    for (const ticket of ticketsByTask.get(taskId) ?? []) {
      for (const ref of ticketFileRefs(ticket)) add(ref.path, "evidence", taskId, { lines: ref.lines });
    }
  }

  const all = [...files.values()];
  const isDocument = (file: MutableFile): boolean => file.label !== null || file.origins.includes("doc") || classify(file.path) === "doc";
  const docs = all.filter(isDocument);
  const rest = all.filter((file) => !isDocument(file)).sort((a, b) => {
    const originDelta = ORIGIN_ORDER.indexOf(a.origins[0] ?? "evidence") - ORIGIN_ORDER.indexOf(b.origins[0] ?? "evidence");
    if (originDelta !== 0) return originDelta;
    return a.path.localeCompare(b.path, "en");
  });
  return [...docs, ...rest].map(buildFileRef);
}

export const FLOW_FILE_LIMIT = 8;
