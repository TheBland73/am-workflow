import type { FlowFileRef } from "./flowFiles.ts";
import type { FlowTask } from "./model.ts";

/** Published task breakdown document; the human-readable source for every task. */
export const TASK_DOCUMENT_PATH = "artifacts/task.md";

/** One task entry parsed from `artifacts/task.md`. */
export interface FlowTaskDoc {
  readonly id: string;
  readonly title: string;
  readonly phase: string | null;
  readonly kind: string | null;
  readonly playbook: string | null;
  readonly scope: string | null;
  readonly deps: readonly string[];
  readonly designSection: string | null;
  readonly testCases: readonly string[];
  readonly allowedFiles: readonly string[];
  readonly retryLimit: number | null;
  /** Prose paragraphs written under the same `## Phase` heading in task.md. */
  readonly notes: readonly string[];
}

/** Task content for the detail panel, merged from task.md and the run records. */
export interface FlowTaskContent {
  readonly title: string | null;
  readonly kind: string | null;
  readonly playbook: string | null;
  readonly scope: string | null;
  readonly designSection: string | null;
  readonly testCases: readonly string[];
  readonly allowedFiles: readonly string[];
  readonly retryLimit: number | null;
  readonly notes: readonly string[];
  readonly fromDocument: boolean;
}

// Mirrors the contract regex in src/se/contracts/_internal/common.py (TASK_ITEM_RE).
const TASK_ITEM = /^\s*-\s*\[[ xX]\]\s+(\S+)\s+(.+?)\s*<!--(.*?)-->\s*$/;
const PHASE_HEADING = /^##\s+Phase\s+(\S+)\s*$/;
const SECTION_HEADING = /^#{1,2}(?!#)/;

type Rec = Readonly<Record<string, unknown>>;

function rec(value: unknown): Rec | null {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? (value as Rec) : null;
}

function str(value: unknown): string | null {
  return typeof value === "string" && value.trim().length > 0 ? value.trim() : null;
}

function splitList(value: string | undefined): string[] {
  return (value ?? "").split(",").map((item) => item.trim()).filter((item) => item.length > 0);
}

function parseMeta(raw: string): Map<string, string> {
  const meta = new Map<string, string>();
  for (const chunk of raw.split(";")) {
    const colon = chunk.indexOf(":");
    if (colon <= 0) continue;
    const key = chunk.slice(0, colon).trim();
    if (key.length > 0) meta.set(key, chunk.slice(colon + 1).trim());
  }
  return meta;
}

function stripFrontMatter(markdown: string): string[] {
  const lines = markdown.replace(/\r\n?/g, "\n").split("\n");
  if (lines[0]?.trim() === "---") {
    for (let index = 1; index < lines.length; index += 1) {
      if (lines[index]?.trim() === "---") return lines.slice(index + 1);
    }
  }
  return lines;
}

function defaultPlaybook(kind: string | null): string | null {
  if (kind === "coding") return "coding.v1";
  if (kind === "test-code") return "test-code.v1";
  return null;
}

interface TaskDraft {
  readonly doc: Omit<FlowTaskDoc, "notes">;
  readonly phaseInstance: number | null;
}

/**
 * Parse the published `task.md`: every checklist item keeps its title and machine metadata,
 * and inherits the prose paragraphs written under the same `## Phase` heading.
 */
export function parseTaskDocument(markdown: string): readonly FlowTaskDoc[] {
  const lines = stripFrontMatter(markdown);
  const drafts: TaskDraft[] = [];
  const notesByPhase = new Map<number, string[]>();
  let phase: string | null = null;
  let phaseInstance: number | null = null;
  let phaseCounter = 0;
  let buffer: string[] = [];

  const flush = (): void => {
    const text = buffer.join("\n").trim();
    buffer = [];
    if (text.length === 0 || phaseInstance === null) return;
    notesByPhase.get(phaseInstance)?.push(text);
  };

  for (const line of lines) {
    const phaseMatch = PHASE_HEADING.exec(line);
    if (phaseMatch !== null) {
      flush();
      phase = phaseMatch[1] ?? null;
      phaseCounter += 1;
      phaseInstance = phaseCounter;
      notesByPhase.set(phaseInstance, []);
      continue;
    }
    if (SECTION_HEADING.test(line)) {
      flush();
      phase = null;
      phaseInstance = null;
      continue;
    }
    const taskMatch = TASK_ITEM.exec(line);
    if (taskMatch !== null) {
      flush();
      const lineId = taskMatch[1] ?? "";
      const title = (taskMatch[2] ?? "").trim();
      const meta = parseMeta(taskMatch[3] ?? "");
      const id = str(meta.get("id")) ?? lineId;
      const kind = str(meta.get("kind"));
      const rawDeps = (meta.get("deps") ?? "").trim();
      const retryRaw = (meta.get("retry-limit") ?? "").trim();
      const design = str(meta.get("design-section"));
      drafts.push({
        phaseInstance,
        doc: {
          id,
          title: title.length > 0 ? title : id,
          phase,
          kind,
          playbook: str(meta.get("playbook")) ?? defaultPlaybook(kind),
          scope: str(meta.get("scope")),
          deps: rawDeps === "" || rawDeps === "-" ? [] : splitList(rawDeps),
          designSection: design,
          testCases: splitList(meta.get("test-cases")),
          allowedFiles: splitList(meta.get("allowed-files")),
          retryLimit: /^\d+$/.test(retryRaw) ? Number(retryRaw) : null,
        },
      });
      continue;
    }
    if (line.trim().length === 0) {
      flush();
      continue;
    }
    if (phaseInstance !== null) buffer.push(line);
  }
  flush();

  return drafts.map(({ doc, phaseInstance: own }) => ({
    ...doc,
    notes: own === null ? [] : [...(notesByPhase.get(own) ?? [])],
  }));
}

/**
 * Slice the published `task.md` down to what belongs to one task: its own checklist
 * entry, the `## Phase` heading above it, and the prose written under that phase
 * heading. Front matter and every other task stay out of the preview.
 * Returns null when the document has no entry for the task.
 */
export function extractTaskMarkdown(markdown: string, taskId: string): string | null {
  const id = taskId.trim();
  if (id.length === 0) return null;
  const lines = stripFrontMatter(markdown);
  const notesByPhase = new Map<number, string[]>();
  let phaseHeading: string | null = null;
  let phaseInstance: number | null = null;
  let phaseCounter = 0;
  let buffer: string[] = [];
  let taskLine: string | null = null;
  let taskPhaseHeading: string | null = null;
  let taskPhaseInstance: number | null = null;

  const flush = (): void => {
    const text = buffer.join("\n").trim();
    buffer = [];
    if (text.length === 0 || phaseInstance === null) return;
    notesByPhase.get(phaseInstance)?.push(text);
  };

  for (const line of lines) {
    if (PHASE_HEADING.test(line)) {
      flush();
      phaseCounter += 1;
      phaseHeading = line.trim();
      phaseInstance = phaseCounter;
      notesByPhase.set(phaseInstance, []);
      continue;
    }
    if (SECTION_HEADING.test(line)) {
      flush();
      phaseHeading = null;
      phaseInstance = null;
      continue;
    }
    const taskMatch = TASK_ITEM.exec(line);
    if (taskMatch !== null) {
      flush();
      if (taskLine === null) {
        const meta = parseMeta(taskMatch[3] ?? "");
        if ((str(meta.get("id")) ?? taskMatch[1]) === id) {
          taskLine = line.trim();
          taskPhaseHeading = phaseHeading;
          taskPhaseInstance = phaseInstance;
        }
      }
      continue;
    }
    if (line.trim().length === 0) {
      flush();
      continue;
    }
    if (phaseInstance !== null) buffer.push(line);
  }
  flush();

  if (taskLine === null) return null;
  const notes = taskPhaseInstance === null ? [] : notesByPhase.get(taskPhaseInstance) ?? [];
  return [taskPhaseHeading, taskLine, ...notes]
    .filter((part): part is string => part !== null && part.length > 0)
    .join("\n\n");
}

function rawTestCases(anchors: Rec | null): string[] {
  const value = anchors?.test_cases;
  if (!Array.isArray(value)) return [];
  return value
    .filter((item): item is string | number => typeof item === "string" || typeof item === "number")
    .map((item) => String(item).trim())
    .filter((item) => item.length > 0);
}

function rawDesignSection(anchors: Rec | null): string | null {
  const value = anchors?.design_section;
  if (typeof value === "string" && value.trim().length > 0) return value.trim();
  if (typeof value === "number") return String(value);
  return null;
}

function rawAllowedFiles(raw: Rec | null, task: FlowTask): readonly string[] {
  const value = raw?.allowed_files;
  if (Array.isArray(value)) {
    const files = value.filter((item): item is string => typeof item === "string" && item.trim().length > 0);
    if (files.length > 0) return files;
  }
  return task.allowedFiles;
}

/** Merge the parsed task.md entry with fields stored in the run records. */
export function taskContentFor(task: FlowTask, documents: readonly FlowTaskDoc[]): FlowTaskContent {
  const doc = documents.find((item) => item.id === task.id);
  const raw = rec(task.raw);
  const anchors = rec(raw?.anchors);
  const rawTitle = task.title.trim() === task.id.trim() ? null : str(task.title);
  const retry = raw?.retry_limit;
  const fromRecord = rawAllowedFiles(raw, task);
  const rawKind = str(raw?.kind) ?? task.kind;
  const rawPlaybook = str(raw?.playbook);
  const rawScope = str(raw?.scope);
  return {
    title: doc?.title ?? rawTitle,
    kind: doc?.kind ?? rawKind,
    playbook: doc?.playbook ?? rawPlaybook ?? defaultPlaybook(doc?.kind ?? rawKind),
    scope: doc?.scope ?? rawScope,
    designSection: doc?.designSection ?? rawDesignSection(anchors),
    testCases: doc !== undefined && doc.testCases.length > 0 ? doc.testCases : rawTestCases(anchors),
    allowedFiles: doc !== undefined && doc.allowedFiles.length > 0 ? doc.allowedFiles : fromRecord,
    retryLimit: doc?.retryLimit ?? (typeof retry === "number" && Number.isFinite(retry) ? retry : null),
    notes: doc?.notes ?? [],
    fromDocument: doc !== undefined,
  };
}

/** File reference for the shared task breakdown document, bound to one task. */
export function taskDocumentFile(taskId: string): FlowFileRef {
  return {
    path: TASK_DOCUMENT_PATH,
    dir: "artifacts/",
    name: "task.md",
    ext: "MD",
    kind: "doc",
    lines: null,
    taskIds: [taskId],
    origins: ["doc"],
    label: "任务拆分",
    previewable: true,
  };
}
