import { useEffect, useMemo, useRef, useState } from "react";
import type { EnumResult } from "../../core/run/index.ts";
import {
  diagramDependencies,
  diagramNodesForTask,
  phaseLabel,
  taskTitle,
  type DiagramNode,
  type FlowDiagram,
} from "./diagram.ts";
import { GraphCanvas } from "./GraphCanvas.tsx";
import { FlowNodeFiles, type FlowFileLoader } from "./FlowFiles.tsx";
import { flowFilesForNode } from "./flowFiles.ts";
import type { FlowModel, FlowTask, SelectionResolution } from "./model.ts";
import {
  parseTaskDocument,
  TASK_DOCUMENT_PATH,
  taskContentFor,
  taskDocumentFile,
  type FlowTaskDoc,
} from "./taskContent.ts";

interface TaskStatusView {
  readonly text: string;
  readonly tone: "ok" | "run" | "ready" | "todo" | "err" | "warn" | "none";
  readonly known: boolean;
  readonly value: string | null;
}

function taskStatusView(status: EnumResult | undefined): TaskStatusView {
  if (status === undefined || status.state === "missing") return { text: "未记录", tone: "none", known: false, value: null };
  if (status.state === "unrecognized") return { text: `未识别（${status.raw}）`, tone: "none", known: false, value: null };
  const toneMap: Record<string, TaskStatusView["tone"]> = {
    DONE: "ok", RUNNING: "run", READY: "ready", TODO: "todo",
    BLOCKED: "err", FAILED: "err", NEEDS_HUMAN: "warn",
  };
  return { text: status.display, tone: toneMap[status.value] ?? "none", known: true, value: status.value };
}

function taskGlyph(view: TaskStatusView): string {
  switch (view.value) {
    case "DONE": return "✓";
    case "RUNNING": return "●";
    case "READY": return "◐";
    case "TODO": return "○";
    case "BLOCKED":
    case "FAILED": return "!";
    case "NEEDS_HUMAN": return "!";
    default: return "·";
  }
}

function compareTaskId(a: string, b: string): number {
  return a.localeCompare(b, "en", { numeric: true });
}

function comparePhase(a: string, b: string): number {
  const aNumeric = /^\d+$/.test(a);
  const bNumeric = /^\d+$/.test(b);
  if (aNumeric && bNumeric) return Number(a) - Number(b);
  if (aNumeric !== bNumeric) return aNumeric ? -1 : 1;
  return 0;
}

interface PhaseGroup {
  readonly id: string;
  readonly phase: string | null;
  readonly tasks: readonly FlowTask[];
  readonly done: number;
  readonly known: number;
  readonly total: number;
}

const TASK_ID_PHASE = /^T(\d+)(?=$|[.\-_\s])/i;

/**
 * Stage a task belongs to. The recorded phase wins: planner-defined phases are
 * content-driven, so an id prefix must not move a task into another phase.
 * Legacy records without a phase fall back to the T<number> id prefix.
 */
export function taskStageKey(task: FlowTask): string | null {
  const phase = task.phase === null ? "" : task.phase.trim();
  if (phase.length > 0) return phase;
  const match = TASK_ID_PHASE.exec(task.id.trim());
  return match === null ? null : String(Number(match[1]));
}

function groupPhases(tasks: readonly FlowTask[]): PhaseGroup[] {
  const buckets = new Map<string, FlowTask[]>();
  for (const task of tasks) {
    const stage = taskStageKey(task);
    const key = stage ?? "\u0000none";
    buckets.set(key, [...(buckets.get(key) ?? []), task]);
  }
  const keys = [...buckets.keys()].sort((a, b) => {
    if (a === "\u0000none") return 1;
    if (b === "\u0000none") return -1;
    return comparePhase(a, b);
  });
  return keys.map((key) => {
    const list = [...(buckets.get(key) ?? [])].sort((a, b) => compareTaskId(a.id, b.id));
    let done = 0;
    let known = 0;
    for (const task of list) {
      const view = taskStatusView(task.status);
      if (view.known) known += 1;
      if (view.value === "DONE") done += 1;
    }
    return {
      id: key === "\u0000none" ? "unphased" : `phase-${encodeURIComponent(key)}`,
      phase: key === "\u0000none" ? null : key,
      tasks: list,
      done,
      known,
      total: list.length,
    };
  });
}

function pct(part: number, whole: number): number {
  if (whole <= 0) return 0;
  return Math.round((part / whole) * 100);
}

export interface FlowHeaderProps {
  readonly model: FlowModel;
  readonly diagram: FlowDiagram;
  readonly loading: boolean;
  readonly canRetry: boolean;
  readonly onRetry: () => void;
}

export function FlowHeader({ model, diagram, loading, canRetry, onRetry }: FlowHeaderProps) {
  return (
    <header className="flow-header">
      <div className="flow-header-titles">
        <p className="flow-eyebrow">FLOW</p>
        <h1 id="flow-title" className="flow-title">流程</h1>
      </div>
      <p className="flow-header-summary" data-flow-summary="true">
        {loading
          ? "读取流程中…"
          : `${model.tasks.length} 个任务 · ${diagram.nodes.length} 个节点 · ${diagram.edges.length} 条流转`}
      </p>
      {canRetry ? (
        <button type="button" className="flow-retry-button" onClick={onRetry}>重试读取运行数据</button>
      ) : null}
    </header>
  );
}

interface FlowTaskCardProps {
  readonly task: FlowTask;
  readonly selected: boolean;
  readonly onSelect: (id: string) => void;
  readonly buttonRef?: (element: HTMLButtonElement | null) => void;
}

function FlowTaskCard({ task, selected, onSelect, buttonRef }: FlowTaskCardProps) {
  const view = taskStatusView(task.status);
  const classes = ["flow-task", `flow-task--${view.tone}`, selected ? "is-selected" : ""].filter((value) => value.length > 0).join(" ");
  return (
    <button
      type="button"
      ref={buttonRef}
      className={classes}
      data-task-id={task.id}
      data-task-status={view.value ?? "unknown"}
      aria-pressed={selected}
      onClick={() => onSelect(task.id)}
    >
      <span className="flow-task-icon" data-tone={view.tone} aria-hidden="true">{taskGlyph(view)}</span>
      <span className="flow-task-body">
        <span className="flow-task-id">{task.id}</span>
        {taskTitle(task) === task.id ? null : <span className="flow-task-title">{taskTitle(task)}</span>}
      </span>
      <span className="flow-task-status">{view.text}</span>
    </button>
  );
}

export interface FlowTaskSidebarProps {
  readonly tasks: readonly FlowTask[];
  readonly selectedTaskId: string | null;
  readonly onSelect: (id: string) => void;
}

/** Left column: Progress bar, then collapsible phases with their tasks. */
export function FlowTaskSidebar({ tasks, selectedTaskId, onSelect }: FlowTaskSidebarProps) {
  const groups = useMemo(() => groupPhases(tasks), [tasks]);
  const [override, setOverride] = useState<ReadonlySet<string> | null>(null);
  const selectedRef = useRef<HTMLButtonElement | null>(null);

  const autoCollapsed = useMemo(() => {
    const result = new Set<string>();
    if (groups.length <= 1) return result;
    for (const group of groups) {
      const active = group.tasks.some((task) => {
        const value = taskStatusView(task.status).value;
        return value === "RUNNING" || value === "READY";
      });
      if (!active) result.add(group.id);
    }
    return result;
  }, [groups]);
  const collapsed = override ?? autoCollapsed;

  // Selecting a task from elsewhere (URL, node detail) reveals its phase.
  useEffect(() => {
    if (selectedTaskId === null || override === null) return;
    const group = groups.find((candidate) => candidate.tasks.some((task) => task.id === selectedTaskId));
    if (group !== undefined && override.has(group.id)) {
      const next = new Set(override);
      next.delete(group.id);
      setOverride(next);
    }
  }, [groups, override, selectedTaskId]);

  const toggle = (id: string): void => {
    const next = new Set(collapsed);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setOverride(next);
  };

  const openIds = groups
    .filter((group) => !collapsed.has(group.id) || group.tasks.some((task) => task.id === selectedTaskId))
    .map((group) => group.id)
    .join(",");
  useEffect(() => {
    selectedRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [openIds, selectedTaskId]);

  let done = 0;
  let unknown = 0;
  for (const task of tasks) {
    const view = taskStatusView(task.status);
    if (view.value === "DONE") done += 1;
    if (!view.known) unknown += 1;
  }
  const total = tasks.length;
  const percent = pct(done, total);

  return (
    <aside className="flow-tasks" aria-label="分阶段任务">
      <section className="flow-progress" aria-label="Progress">
        <div className="flow-progress-head">
          <span className="flow-progress-label">Progress</span>
          <span className="flow-progress-percent">{percent}%</span>
        </div>
        <div
          className="flow-progress-track"
          role="progressbar"
          aria-label="任务完成进度"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
        >
          <span className="flow-progress-fill" style={{ width: `${percent}%` }} />
        </div>
        <div className="flow-progress-count">
          {done} / {total} 任务{unknown > 0 ? ` · ${unknown} 个状态未记录` : ""}
        </div>
      </section>

      <div className="flow-phase-list">
        {groups.length === 0 ? <p className="flow-tasks-empty">暂无任务</p> : null}
        {groups.map((group, index) => {
          const containsSelected = group.tasks.some((task) => task.id === selectedTaskId);
          const open = !collapsed.has(group.id) || containsSelected;
          const listId = `flow-phase-list-${index}`;
          return (
            <section key={group.id} className={`flow-phase${open ? "" : " is-collapsed"}`} data-phase={group.phase ?? ""}>
              <button
                type="button"
                className="flow-phase-toggle"
                aria-expanded={open}
                aria-controls={listId}
                onClick={() => toggle(group.id)}
              >
                <span className="flow-phase-chevron" aria-hidden="true">{open ? "▾" : "▸"}</span>
                <span className="flow-phase-name">{phaseLabel(group.phase)}</span>
                <span className="flow-phase-count">
                  {group.done}/{group.known} ({pct(group.done, group.known)}%)
                </span>
              </button>
              {open ? (
                <ul className="flow-task-list" id={listId}>
                  {group.tasks.map((task) => {
                    const selected = task.id === selectedTaskId;
                    return (
                      <li key={task.id}>
                        <FlowTaskCard
                          task={task}
                          selected={selected}
                          onSelect={onSelect}
                          buttonRef={selected ? (element) => { selectedRef.current = element; } : undefined}
                        />
                      </li>
                    );
                  })}
                </ul>
              ) : null}
            </section>
          );
        })}
      </div>
    </aside>
  );
}

export interface FlowDetailProps {
  readonly model: FlowModel;
  readonly diagram: FlowDiagram;
  readonly selectedRequested: string | null;
  readonly selectedCanonical: string | null;
  readonly selectedKind: SelectionResolution["kind"];
  readonly onSelect: (id: string) => void;
  /** Reads a published run file for the inline preview. */
  readonly loadFile?: FlowFileLoader;
}

function StatusPill({ view }: { view: TaskStatusView }) {
  return <span className={`flow-pill flow-pill--${view.tone}`}>{view.text}</span>;
}

function NodeDetail({ diagram, node, model, onSelect, loadFile }: {
  readonly diagram: FlowDiagram;
  readonly node: DiagramNode;
  readonly model: FlowModel;
  readonly onSelect: (id: string) => void;
  readonly loadFile?: FlowFileLoader;
}) {
  const dependencies = useMemo(() => diagramDependencies(diagram, node.id), [diagram, node.id]);
  const taskById = useMemo(() => new Map(model.tasks.map((task) => [task.id, task] as const)), [model.tasks]);
  const files = useMemo(() => flowFilesForNode(model, node.taskIds), [model, node.taskIds]);
  return (
    <section className="flow-detail" data-detail-kind="node" data-detail-id={node.id} aria-label="节点详情" tabIndex={-1}>
      <header className="flow-detail-head">
        <div className="flow-detail-heading">
          <p className="flow-detail-eyebrow">节点</p>
          <h2 className="flow-detail-title">
            {node.label}
            <span className="flow-detail-meta">{node.meta}</span>
          </h2>
        </div>
        <span className={`flow-detail-status${node.statusKnown ? "" : " is-unknown"}`}>{node.statusText}</span>
      </header>

      <div className="flow-detail-grid">
        <div className="flow-detail-block" data-detail-block="dependencies">
          <h3 className="flow-detail-label">依赖<span className="flow-detail-count">{dependencies.length}</span></h3>
          {dependencies.length === 0 ? (
            <p className="flow-detail-empty">无依赖（起始节点）</p>
          ) : (
            <ul className="flow-detail-chips">
              {dependencies.map((dependency) => (
                <li key={dependency.id}>
                  <button
                    type="button"
                    className="flow-chip"
                    data-dependency-id={dependency.id}
                    title={dependency.condition === null ? dependency.label : `分支条件：${dependency.condition}`}
                    onClick={() => onSelect(dependency.id)}
                  >
                    <span className="flow-chip-label">{dependency.label}</span>
                    {dependency.condition === null ? null : <span className="flow-chip-note">{dependency.condition}</span>}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="flow-detail-block" data-detail-block="tasks">
          <h3 className="flow-detail-label">对应任务<span className="flow-detail-count">{node.taskIds.length}</span></h3>
          {node.taskIds.length === 0 ? (
            <p className="flow-detail-empty">暂无对应任务</p>
          ) : (
            <ul className="flow-detail-tasks">
              {node.taskIds.map((taskId) => {
                const task = taskById.get(taskId);
                const view = taskStatusView(task?.status);
                return (
                  <li key={taskId}>
                    <button type="button" className="flow-task-link" data-detail-task-id={taskId} onClick={() => onSelect(taskId)}>
                      <span className="flow-task-link-main">
                        <span className="flow-task-link-id">{taskId}</span>
                        {task === undefined ? (
                          <span className="flow-task-link-title">任务信息未记录</span>
                        ) : taskTitle(task) === taskId ? null : (
                          <span className="flow-task-link-title">{taskTitle(task)}</span>
                        )}
                      </span>
                      <span className={`flow-pill flow-pill--${view.tone}`}>{view.text}</span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </div>

      <FlowNodeFiles ownerId={node.id} files={files} loadFile={loadFile} />
    </section>
  );
}

interface TaskDocumentState {
  readonly status: "unavailable" | "loading" | "ready" | "error";
  readonly docs: readonly FlowTaskDoc[];
  readonly message: string | null;
}

function TaskDetail({ task, diagram, model, onSelect, loadFile }: {
  readonly task: FlowTask;
  readonly diagram: FlowDiagram;
  readonly model: FlowModel;
  readonly onSelect: (id: string) => void;
  readonly loadFile?: FlowFileLoader;
}) {
  const view = taskStatusView(task.status);
  const nodes = diagramNodesForTask(diagram, task.id);
  const stage = taskStageKey(task);
  const [document, setDocument] = useState<TaskDocumentState>(() => (
    loadFile === undefined
      ? { status: "unavailable", docs: [], message: null }
      : { status: "loading", docs: [], message: null }
  ));
  const [notesOpen, setNotesOpen] = useState(false);

  useEffect(() => {
    if (loadFile === undefined) {
      setDocument({ status: "unavailable", docs: [], message: null });
      return undefined;
    }
    let cancelled = false;
    setDocument({ status: "loading", docs: [], message: null });
    void loadFile(TASK_DOCUMENT_PATH).then((result) => {
      if (cancelled) return;
      if (result.ok) {
        try {
          setDocument({ status: "ready", docs: parseTaskDocument(result.content), message: null });
        } catch (error) {
          setDocument({ status: "error", docs: [], message: error instanceof Error ? error.message : String(error) });
        }
      } else {
        setDocument({ status: "error", docs: [], message: result.message });
      }
    }).catch((error: unknown) => {
      if (cancelled) return;
      setDocument({ status: "error", docs: [], message: error instanceof Error ? error.message : String(error) });
    });
    return () => { cancelled = true; };
  }, [loadFile]);

  useEffect(() => { setNotesOpen(false); }, [task.id]);

  const content = useMemo(() => taskContentFor(task, document.docs), [task, document.docs]);
  const files = useMemo(() => {
    const bound = flowFilesForNode(model, [task.id]);
    return bound.some((file) => file.path === TASK_DOCUMENT_PATH) ? bound : [taskDocumentFile(task.id), ...bound];
  }, [model, task.id]);

  const headingTitle = content.title ?? taskTitle(task);
  const hasFacts = content.scope !== null
    || content.kind !== null
    || content.playbook !== null
    || content.designSection !== null
    || content.testCases.length > 0
    || content.retryLimit !== null
    || content.allowedFiles.length > 0;
  const notesText = content.notes.join("\n\n");
  const longNotes = notesText.length > 280 || content.notes.length > 2;
  const clamped = longNotes && !notesOpen;
  const kindText = [content.kind, content.playbook].filter((part): part is string => part !== null).join(" · ");

  return (
    <section className="flow-detail" data-detail-kind="task" data-detail-id={task.id} aria-label="任务详情" tabIndex={-1}>
      <header className="flow-detail-head">
        <div className="flow-detail-heading">
          <p className="flow-detail-eyebrow">任务{stage === null ? "" : ` · ${phaseLabel(stage)}`}</p>
          <h2 className="flow-detail-title">
            <span className="flow-task-link-id">{task.id}</span>
            {headingTitle !== task.id ? <span className="flow-task-detail-title">{headingTitle}</span> : null}
          </h2>
        </div>
        <StatusPill view={view} />
      </header>
      <div className="flow-detail-block flow-task-content" data-detail-block="content">
        <h3 className="flow-detail-label">
          任务内容
          {document.status === "loading" ? <span className="flow-task-doc-state">正在读取任务文档…</span> : null}
        </h3>
        {hasFacts ? (
          <dl className="flow-task-facts">
            {content.scope !== null ? (
              <div className="flow-task-fact" data-fact="scope"><dt>范围</dt><dd>{content.scope}</dd></div>
            ) : null}
            {kindText.length > 0 ? (
              <div className="flow-task-fact" data-fact="kind"><dt>类型</dt><dd>{kindText}</dd></div>
            ) : null}
            {content.designSection !== null ? (
              <div className="flow-task-fact" data-fact="design"><dt>设计章节</dt><dd>{content.designSection}</dd></div>
            ) : null}
            {content.testCases.length > 0 ? (
              <div className="flow-task-fact" data-fact="tests">
                <dt>测试用例</dt>
                <dd className="flow-task-fact-chips">
                  {content.testCases.map((testCase) => <span key={testCase} className="flow-task-tag">{testCase}</span>)}
                </dd>
              </div>
            ) : null}
            {content.retryLimit !== null ? (
              <div className="flow-task-fact" data-fact="retry"><dt>重试上限</dt><dd>{content.retryLimit}</dd></div>
            ) : null}
            {content.allowedFiles.length > 0 ? (
              <div className="flow-task-fact" data-fact="allowed">
                <dt>允许改动</dt>
                <dd title={content.allowedFiles.join("\n")}>{content.allowedFiles.length} 个文件</dd>
              </div>
            ) : null}
          </dl>
        ) : (
          <p className="flow-detail-empty">当前运行未记录该任务的详细字段。</p>
        )}
        {notesText.length > 0 ? (
          <div className="flow-task-notes" data-task-notes="true">
            <h4 className="flow-task-notes-title">阶段说明</h4>
            <p className={`flow-task-notes-body${clamped ? " is-clamped" : ""}`}>{notesText}</p>
            {longNotes ? (
              <button
                type="button"
                className="flow-task-notes-toggle"
                aria-expanded={notesOpen}
                onClick={() => setNotesOpen((open) => !open)}
              >
                {notesOpen ? "收起说明" : "展开说明"}
              </button>
            ) : null}
          </div>
        ) : null}
        {document.status === "ready" && !content.fromDocument ? (
          <p className="flow-task-doc-note">任务拆分文档中没有「{task.id}」的条目，以上内容来自运行记录与相关文件。</p>
        ) : null}
        {document.status === "error" ? (
          <p className="flow-task-doc-note">任务文档读取失败（{document.message ?? "未知错误"}），以上内容来自运行记录。</p>
        ) : null}
      </div>
      <div className="flow-detail-grid">
        <div className="flow-detail-block" data-detail-block="dependencies">
          <h3 className="flow-detail-label">依赖<span className="flow-detail-count">{task.deps.length}</span></h3>
          {task.deps.length === 0 ? (
            <p className="flow-detail-empty">无记录依赖</p>
          ) : (
            <ul className="flow-detail-chips">
              {task.deps.map((dependency) => (
                <li key={dependency}><span className="flow-chip is-static"><span className="flow-chip-label">{dependency}</span></span></li>
              ))}
            </ul>
          )}
        </div>
        <div className="flow-detail-block" data-detail-block="nodes">
          <h3 className="flow-detail-label">执行节点<span className="flow-detail-count">{nodes.length}</span></h3>
          {nodes.length === 0 ? (
            <p className="flow-detail-empty">流程图中没有对应节点</p>
          ) : (
            <ul className="flow-detail-chips">
              {nodes.map((node) => (
                <li key={node.id}>
                  <button type="button" className="flow-chip" data-task-node-id={node.id} onClick={() => onSelect(node.id)}>
                    <span className="flow-chip-label">{node.label}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
      <FlowNodeFiles
        ownerId={task.id}
        files={files}
        loadFile={loadFile}
        hint="由任务说明、允许改动范围与执行证据关联"
        emptyText="该任务没有记录相关文件。"
        taskDocumentTaskId={task.id}
      />
    </section>
  );
}

/** Detail panel shown directly below the diagram for the selected node or task. */
export function FlowDetail({ model, diagram, selectedRequested, selectedCanonical, selectedKind, onSelect, loadFile }: FlowDetailProps) {
  if (selectedKind === "node" && selectedCanonical !== null) {
    const node = diagram.nodes.find((candidate) => candidate.id === diagram.alias[selectedCanonical] || candidate.id === selectedCanonical);
    if (node !== undefined) return <NodeDetail diagram={diagram} node={node} model={model} onSelect={onSelect} loadFile={loadFile} />;
  }
  if (selectedKind === "task" && selectedCanonical !== null) {
    const task = model.tasks.find((candidate) => candidate.id === selectedCanonical);
    if (task !== undefined) return <TaskDetail task={task} diagram={diagram} model={model} onSelect={onSelect} loadFile={loadFile} />;
  }
  if (selectedKind === "ticket" && selectedCanonical !== null) {
    const ticketId = selectedCanonical.replace(/^ticket:/, "");
    const ticket = model.tickets.find((candidate) => candidate.id === ticketId);
    if (ticket !== undefined) {
      const task = ticket.taskId === null ? undefined : model.tasks.find((candidate) => candidate.id === ticket.taskId);
      return (
        <section className="flow-detail" data-detail-kind="ticket" aria-label="票详情" tabIndex={-1}>
          <header className="flow-detail-head">
            <div className="flow-detail-heading">
              <p className="flow-detail-eyebrow">票</p>
              <h2 className="flow-detail-title">{ticket.id}</h2>
            </div>
            <StatusPill view={taskStatusView(ticket.status)} />
          </header>
          <div className="flow-detail-chips">
            {ticket.taskId !== null && task !== undefined ? (
              <button type="button" className="flow-chip" onClick={() => onSelect(ticket.taskId!)}>
                <span className="flow-chip-label">任务 {ticket.taskId}</span>
                <span className="flow-chip-note">{taskTitle(task)}</span>
              </button>
            ) : <span className="flow-detail-empty">未关联任务</span>}
          </div>
        </section>
      );
    }
  }
  if (selectedKind === "attempt" && selectedCanonical !== null) {
    const attempt = model.attempts.find((candidate) => candidate.token === selectedCanonical);
    if (attempt !== undefined) {
      const task = model.tasks.find((candidate) => candidate.id === attempt.taskId);
      return (
        <section className="flow-detail" data-detail-kind="attempt" aria-label="尝试详情" tabIndex={-1}>
          <header className="flow-detail-head">
            <div className="flow-detail-heading">
              <p className="flow-detail-eyebrow">尝试</p>
              <h2 className="flow-detail-title">
                {attempt.taskId} · 尝试 #{attempt.attemptNo ?? "未记录"}
                <span className="flow-detail-meta">{attempt.outcome ?? "结果未记录"}</span>
              </h2>
            </div>
          </header>
          {task !== undefined ? (
            <div className="flow-detail-chips">
              <button type="button" className="flow-chip" onClick={() => onSelect(task.id)}>
                <span className="flow-chip-label">任务 {task.id}</span>
                <span className="flow-chip-note">{taskTitle(task)}</span>
              </button>
            </div>
          ) : null}
        </section>
      );
    }
  }
  if (selectedRequested !== null) {
    return (
      <section className="flow-detail is-missing" data-detail-kind="missing" role="status" aria-label="节点详情">
        <p className="flow-detail-empty">未在当前流程中找到「{selectedRequested}」。</p>
      </section>
    );
  }
  return (
    <section className="flow-detail is-empty" data-detail-kind="none" aria-label="节点详情">
      <p className="flow-detail-hint">点击图中节点，查看它的依赖、对应任务与相关文件。</p>
    </section>
  );
}

export interface FlowWorkspaceProps {
  readonly model: FlowModel;
  readonly diagram: FlowDiagram;
  readonly selectedRequested: string | null;
  readonly selectedCanonical: string | null;
  readonly selectedKind: SelectionResolution["kind"];
  readonly loading: boolean;
  readonly sliceMessage: string | null;
  readonly onSelect: (id: string) => void;
  /** Reads a published run file for the inline preview. */
  readonly loadFile?: FlowFileLoader;
}

export function FlowWorkspace({
  model, diagram, selectedRequested, selectedCanonical, selectedKind, loading, sliceMessage, onSelect, loadFile,
}: FlowWorkspaceProps) {
  const selectedTaskId = selectedKind === "task" ? selectedCanonical : null;
  const fileCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const node of diagram.nodes) counts[node.id] = flowFilesForNode(model, node.taskIds).length;
    return counts;
  }, [diagram.nodes, model]);
  const selectedDiagramNodeId = useMemo(() => {
    if (selectedKind === "node" && selectedCanonical !== null) {
      const mapped = diagram.alias[selectedCanonical] ?? selectedCanonical;
      return diagram.nodes.some((node) => node.id === mapped) ? mapped : null;
    }
    if (selectedKind === "task" && selectedCanonical !== null) {
      const nodes = diagramNodesForTask(diagram, selectedCanonical);
      return nodes.length === 1 ? nodes[0]!.id : null;
    }
    if (selectedKind === "ticket" && selectedCanonical !== null) {
      const ticketId = selectedCanonical.replace(/^ticket:/, "");
      const ticket = model.tickets.find((candidate) => candidate.id === ticketId);
      if (ticket?.nodeId) {
        const mapped = diagram.alias[ticket.nodeId];
        if (mapped !== undefined && diagram.nodes.some((node) => node.id === mapped)) return mapped;
      }
    }
    return null;
  }, [diagram, model.tickets, selectedCanonical, selectedKind]);

  return (
    <div className="flow-workspace">
      <FlowTaskSidebar tasks={model.tasks} selectedTaskId={selectedTaskId} onSelect={onSelect} />
      <section className="flow-canvas-panel" aria-label="节点编排">
        {loading ? <div className="flow-state" role="status">正在读取流程数据…</div> : null}
        {!loading && sliceMessage !== null ? <p className="flow-notice" role="status">{sliceMessage}</p> : null}
        {!loading && diagram.nodes.length > 0 ? (
          <div className="flow-graph-frame">
            <GraphCanvas diagram={diagram} selectedId={selectedDiagramNodeId} onSelect={onSelect} fileCounts={fileCounts} />
          </div>
        ) : null}
        {!loading && diagram.nodes.length === 0 ? (
          <div className="flow-state flow-state-empty">
            <strong>暂无流程节点</strong>
            <span>{model.tasks.length > 0 ? "左侧可查看全部任务。" : "运行图与任务数据为空。"}</span>
          </div>
        ) : null}
        {!loading ? (
          <FlowDetail
            model={model}
            diagram={diagram}
            selectedRequested={selectedRequested}
            selectedCanonical={selectedCanonical}
            selectedKind={selectedKind}
            onSelect={onSelect}
            loadFile={loadFile}
          />
        ) : null}
      </section>
    </div>
  );
}

export { taskStatusView, groupPhases };
