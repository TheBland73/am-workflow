import { useEffect, useMemo, useRef, useState } from "react";
import { capabilityReason, type CapabilityContext } from "../../core/registry";
import { HttpRunDataPort } from "../../core/run/http-port";
import { RunStore, useRunStore, type RunSnapshot } from "../../core/run";
import { HttpControlPort, HttpReceiptsPort, failureCode, newControlKey, readControlRejection, type ControlOutcome, type ControlPort, type InterventionCommand, type ReceiptsPort } from "../../core/control";
import type { RunDataPort } from "../../core/run/types";
import type { LocalReceiptAction } from "../../../../shared/local-receipts.ts";
import { DraftForm, buildCommand, makeDraft, validateDraft, type Draft } from "./DraftForm";
import { projectTodos, type InterventionTodo } from "./model";
import HistoryView from "./HistoryView";
import "./interventions.css";

interface Props {
  readonly context?: unknown;
  readonly runId?: string | null;
  readonly store?: RunStore;
  readonly port?: ControlPort;
  readonly dataPort?: RunDataPort;
  readonly receiptsPort?: ReceiptsPort;
  readonly rejectionReader?: (runId: string, key: string) => Promise<{ readonly code: string; readonly message: string } | null>;
}

function receiptActionFor(command: InterventionCommand): LocalReceiptAction {
  if (command.type === "pause") return { type: "pause", taskId: null, evaluationId: null, decision: "pause", killRunning: command.kill_running ?? false, reason: null, requiredChanges: [] };
  if (command.type === "resume") return { type: "resume", taskId: null, evaluationId: null, decision: "resume", killRunning: false, reason: null, requiredChanges: [] };
  if (command.type === "rerun-ticket") return { type: "rerun-ticket", taskId: command.task_id, evaluationId: null, decision: null, killRunning: null, reason: null, requiredChanges: [] };
  if (command.type === "adjudicate") return { type: "adjudicate", taskId: command.task_id, evaluationId: null, decision: command.decision, killRunning: null, reason: command.reason, requiredChanges: [] };
  return { type: "evaluation-decision", taskId: null, evaluationId: command.evaluation_id, decision: command.decision, killRunning: null, reason: command.reason, requiredChanges: [...command.required_changes] };
}

const readPanel = (): "todos" | "history" => typeof window !== "undefined" && new URLSearchParams(window.location.search).get("iv") === "history" ? "history" : "todos";

const SOURCE_LABEL: Readonly<Record<string, string>> = { tasks: "任务状态", tickets: "票状态", "state.evaluation": "当前评价", state: "运行状态" };
const STATE_LABEL: Readonly<Record<string, string>> = { running: "运行中", paused: "已暂停", needs_human: "等待人工", completed: "已完成", failed: "已失败" };

const LEAVE_WARNING = "当前有尚未安全提交的草稿。离开会清除本页草稿，仍要离开吗？";
const isPristineDraft = (draft: Draft): boolean => draft.result === null && draft.choice === null && draft.reason === "" && draft.changesText === "" && !draft.killRunning;

function goTo(tab: string, extra: Record<string, string> = {}, guard = false): void {
  if (typeof window === "undefined") return;
  if (guard && !window.confirm(LEAVE_WARNING)) return;
  const url = new URL(window.location.href);
  url.searchParams.set("tab", tab);
  for (const key of ["evaluationId", "round", "taskId", "todo"]) url.searchParams.delete(key);
  for (const [key, value] of Object.entries(extra)) url.searchParams.set(key, value);
  window.history.pushState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

function controlDenialReason(context: unknown): string | null {
  // Isolated component harnesses omit context; the real shell always provides it.
  if (context === undefined) return null;
  if (typeof context !== "object" || context === null) return "能力上下文不可识别，控制队列能力未知；草稿修改与提交已停用。";
  const candidate = (context as { capabilities?: unknown }).capabilities;
  if (typeof candidate !== "object" || candidate === null || typeof (candidate as CapabilityContext).has !== "function") {
    return "宿主没有提供可用的能力上下文，控制队列能力未知；草稿修改与提交已停用。";
  }
  const capabilities = candidate as CapabilityContext;
  if (capabilities.has("run:control")) return null;
  return `人工控制未开启（${capabilityReason(capabilities, "run:control")}）；草稿修改与提交已停用。`;
}

/** Run-scoped center. It projects todos from RunStore and submits only through the injected port. */
export default function InterventionsView({ context, runId: injectedRunId, store: injectedStore, port: injectedPort, dataPort: injectedDataPort, receiptsPort: injectedReceiptsPort, rejectionReader }: Props) {
  const pathRunId = typeof window === "undefined" ? null : decodeURIComponent(window.location.pathname.split("/").filter(Boolean).pop() ?? "");
  const runId = injectedRunId === undefined ? pathRunId : injectedRunId;
  const store = useMemo(() => injectedStore ?? new RunStore(new HttpRunDataPort({ baseUrl: "" })), [injectedStore]);
  const port = useMemo<ControlPort>(() => injectedPort ?? new HttpControlPort({ baseUrl: "" }), [injectedPort]);
  const receiptsPort = useMemo<ReceiptsPort>(() => injectedReceiptsPort ?? new HttpReceiptsPort({ baseUrl: "" }), [injectedReceiptsPort]);
  const [panel, setPanel] = useState<"todos" | "history">(readPanel);
  const [drafts, setDrafts] = useState<Readonly<Record<string, Draft>>>({});
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [checked, setChecked] = useState(false);
  const [rejectionNote, setRejectionNote] = useState<{ readonly code: string; readonly message: string } | null>(null);
  const [receiptNotice, setReceiptNotice] = useState<string | null>(null);
  const inFlight = useRef(false);
  const snapshot = useRunStore(store, (value: RunSnapshot) => value);
  // A live state slice can arrive while evaluation/decision is still loading.
  // Never project or autosave an intervention draft from that partial read.
  const authoritySettled = snapshot.phase === "ready" || snapshot.phase === "partial";
  const projectedTodos = useMemo(() => projectTodos(snapshot), [snapshot]);
  const todos = authoritySettled ? projectedTodos : [];
  const selectedTodo = selectedId === null ? null : todos.find((todo) => todo.id === selectedId) ?? null;
  const selectedDraft = selectedId === null ? undefined : drafts[selectedId];

  useEffect(() => {
    if (runId === null || runId === "") return undefined;
    store.openRun(runId);
    return () => { store.closeRun(); };
  }, [runId, store]);
  useEffect(() => {
    if (typeof window === "undefined") return undefined;
    const sync = () => setPanel(readPanel());
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, []);
  const switchPanel = (next: "todos" | "history"): void => {
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      if (next === "history") url.searchParams.set("iv", "history"); else url.searchParams.delete("iv");
      window.history.pushState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
    }
    setPanel(next);
  };
  useEffect(() => {
    if (selectedId === null && todos.length > 0) setSelectedId(todos[0].id);
  }, [selectedId, todos]);
  useEffect(() => {
    if (selectedId === null || selectedTodo !== null || selectedDraft !== undefined || todos.length === 0) return;
    setSelectedId(todos[0].id);
  }, [selectedDraft, selectedId, selectedTodo, todos]);
  useEffect(() => {
    if (pending || inFlight.current || selectedId === null) return;
    const existing = drafts[selectedId];
    if (selectedTodo === null) {
      // An unedited draft has nothing to preserve once its target disappeared.
      if (existing !== undefined && isPristineDraft(existing)) {
        setDrafts((previous) => {
          const current = previous[selectedId];
          if (!current || !isPristineDraft(current)) return previous;
          const next = { ...previous };
          delete next[selectedId];
          return next;
        });
      }
      return;
    }
    if (existing === undefined) {
      const created = makeDraft(selectedTodo);
      setDrafts((previous) => previous[selectedId] === undefined ? { ...previous, [selectedId]: created } : previous);
      return;
    }
    // Until the user edits or submits anything, follow the latest authority
    // with a fresh fingerprint and key instead of stranding a stale empty draft.
    if (existing.fingerprint !== selectedTodo.fingerprint && isPristineDraft(existing)) {
      const refreshed = makeDraft(selectedTodo);
      setDrafts((previous) => {
        const current = previous[selectedId];
        return current && isPristineDraft(current) && current.fingerprint !== selectedTodo.fingerprint
          ? { ...previous, [selectedId]: refreshed }
          : previous;
      });
    }
  }, [drafts, pending, selectedId, selectedTodo]);

  const hasUnsaved = Object.values(drafts).some((draft) => {
    if (draft.result !== null) return ["network", "failed", "rejected", "submitted", "duplicate_pending", "sealed"].includes(draft.result.kind);
    return draft.choice !== null || draft.reason !== "" || draft.changesText !== "" || draft.killRunning;
  });
  useEffect(() => {
    if (!hasUnsaved || typeof window === "undefined") return undefined;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    const guardModuleNavigation = (event: MouseEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest("[data-module-id]") && !window.confirm(LEAVE_WARNING)) {
        event.preventDefault();
        event.stopPropagation();
        event.stopImmediatePropagation();
      }
    };
    window.addEventListener("beforeunload", warn);
    window.addEventListener("click", guardModuleNavigation, true);
    return () => {
      window.removeEventListener("beforeunload", warn);
      window.removeEventListener("click", guardModuleNavigation, true);
    };
  }, [hasUnsaved]);

  const refresh = async (): Promise<void> => {
    try { await store.refresh(); } catch { /* The next snapshot carries the authoritative error. */ }
  };
  const setOutcome = (todoId: string, outcome: ControlOutcome) => {
    setDrafts((previous) => previous[todoId] ? { ...previous, [todoId]: { ...previous[todoId], result: outcome } } : previous);
    setChecked(false);
    setRejectionNote(null);
  };
  const submit = async (command: InterventionCommand) => {
    if (inFlight.current || selectedId === null || !selectedDraft || !selectedTodo || runId === null) return;
    const found = validateDraft(selectedDraft, selectedTodo);
    if (found.length > 0) return;
    const expected = buildCommand(selectedDraft, selectedTodo);
    if (expected === null || JSON.stringify(expected) !== JSON.stringify(command)) return;
    const targetId = selectedId;
    const attempt = selectedDraft;
    inFlight.current = true;
    setPending(true);
    setReceiptNotice(null);
    try {
      let outcome: ControlOutcome;
      try { outcome = await port.submit(runId, command, attempt.key); }
      catch (error) { outcome = { kind: "network", status: null, message: error instanceof Error ? error.message : "控制端口调用异常" }; }
      // The server records definite HTTP outcomes itself. Only an unconfirmed
      // browser observation is written here, using the BFF local-only endpoint.
      if (outcome.kind === "network") {
        try {
          await receiptsPort.recordClientFailure(runId, { actionKey: attempt.key, action: receiptActionFor(command), code: failureCode(outcome) });
        } catch (error) {
          setReceiptNotice(`本机回执未能保存：${error instanceof Error ? error.message : "未知错误"}；正式结果仍以刷新后的记录为准。`);
        }
      }
      // Ignore a late answer only if the draft was visibly replaced by a different key.
      if (drafts[targetId]?.key !== undefined && drafts[targetId]?.key !== attempt.key) return;
      setOutcome(targetId, outcome);
      if (outcome.kind !== "network") void refresh();
    } finally {
      inFlight.current = false;
      setPending(false);
    }
  };
  const checkOutcome = async () => {
    if (!selectedDraft || runId === null) return;
    setPending(true);
    try {
      await refresh();
      const reader = rejectionReader ?? ((id: string, key: string) => readControlRejection(id, key));
      const note = await reader(runId, selectedDraft.key);
      setRejectionNote(note);
      setChecked(true);
    } finally { setPending(false); }
  };
  const updateDraft = (patch: Partial<Pick<Draft, "choice" | "reason" | "changesText" | "killRunning">>) => {
    if (selectedId === null || !selectedDraft) return;
    // Every actual command edit is a new draft attempt. Unchanged content/retry keeps its key.
    setDrafts((previous) => previous[selectedId] ? { ...previous, [selectedId]: { ...previous[selectedId], ...patch, key: newControlKey(), result: null } } : previous);
    setChecked(false);
    setRejectionNote(null);
  };
  const discard = () => {
    if (selectedId === null) return;
    setDrafts((previous) => { const next = { ...previous }; delete next[selectedId]; return next; });
    setChecked(false);
    setRejectionNote(null);
    setSelectedId(todos.find((todo) => todo.id !== selectedId)?.id ?? null);
  };
  const rawState = snapshot.state.raw as Record<string, unknown> | null;
  const rawStatus = typeof rawState?.status === "string" ? rawState.status : "";
  const statusLabel = snapshot.state.status === "loading" || snapshot.phase === "loading" ? "正在读取权威状态" : snapshot.state.status !== "ready" ? "当前状态暂不可用" : STATE_LABEL[rawStatus] ?? "状态未识别";
  // A completed run is not automatically sealed: its old drafts stay inspectable
  // and discardable. Only the manifest-backed sealed capability locks the page.
  const sealedNow = rawStatus === "sealed" || (snapshot.summary.data as { sealed?: unknown } | null)?.sealed === true;
  const authorityReady = authoritySettled && snapshot.state.status === "ready" && rawState !== null;
  const controlDenied = controlDenialReason(context);
  const readonlyReason = controlDenied ?? (authorityReady && !sealedNow ? null
    : sealedNow ? "运行已封存：可以查看当前记录，但不能修改草稿或提交人工操作。"
    : authoritySettled ? "权威状态暂不可用：提交与草稿修改已停用，只读保留现有输入；请刷新核对后再操作。"
    : "正在读取权威状态：读取完成前不开放草稿或提交。");
  const selectedResultLocked = selectedDraft?.result?.kind === "submitted" || selectedDraft?.result?.kind === "processed" || selectedDraft?.result?.kind === "duplicate_pending" || selectedDraft?.result?.kind === "sealed";
  const subject = selectedTodo ?? (selectedDraft ? null : todos[0] ?? null);

  return <div className="iv-page">
    <header className="iv-header">
      <div><span className="iv-eyebrow">INTERVENTIONS · 人工待办</span><h1>现在，需要你作决定</h1><p>从权威状态找出真正等你处理的事。界面只写受控命令草稿；是否生效，由编排器和正式记录回答。</p></div>
      <div className="iv-header-side"><span className={`iv-status iv-status-${rawStatus || "unknown"}`}><i />{statusLabel}</span><span className="iv-run-id">运行 {runId ?? "未定位"}</span></div>
    </header>
    <div className="iv-boundary" role="note"><strong>边界先说清</strong><span>提交成功 ≠ 已暂停 / 已通过。服务只检查形状并排队；语义规则由编排器裁决。</span></div>
    {receiptNotice && <p className="iv-info iv-receipt-notice" role="alert">{receiptNotice}</p>}
    <div className="iv-tabs" role="tablist" aria-label="人工操作面板">
      <button type="button" role="tab" aria-selected={panel === "todos"} className={panel === "todos" ? "iv-tab iv-tab-on" : "iv-tab"} onClick={() => switchPanel("todos")}>待处理与操作</button>
      <button type="button" role="tab" aria-selected={panel === "history"} className={panel === "history" ? "iv-tab iv-tab-on" : "iv-tab"} onClick={() => switchPanel("history")}>历史与回执</button>
    </div>
    {panel === "history" ? <HistoryView runId={runId} store={store} dataPort={injectedDataPort} receiptsPort={receiptsPort} /> : <div className="iv-layout">
      <aside className="iv-rail" aria-label="当前运行的待办">
        <div className="iv-rail-head"><span>待处理</span><b>{todos.length}</b></div>
        {!authoritySettled ? <div className="iv-rail-empty" role="status"><strong>正在读取权威状态</strong><p>任务、票与评价读取完成前不生成草稿，避免把半份状态当成你的操作依据。</p></div> :
          todos.length === 0 ? <div className="iv-rail-empty"><strong>没有可操作待办</strong><p>只展示当前权威状态中仍有效的项；历史记录和已封存运行不会回到这里。</p></div> :
          <ul className="iv-todo-list">{todos.map((todo, index) => <li key={todo.id}>
            <button type="button" className={`iv-todo ${selectedId === todo.id ? "iv-todo-on" : ""}`} aria-current={selectedId === todo.id ? "true" : undefined} onClick={() => setSelectedId(todo.id)}>
              <span className="iv-todo-index">{String(index + 1).padStart(2, "0")}</span>
              <span className="iv-todo-copy"><small>{SOURCE_LABEL[todo.source]} · {todo.targetId}</small><strong>{todo.title}</strong><em>{todo.options.length > 0 ? `${todo.options.length} 个受控选项` : "只读线索 · 暂无直接操作"}</em></span>
              {drafts[todo.id] && (drafts[todo.id].result !== null || drafts[todo.id].choice !== null || drafts[todo.id].reason !== "" || drafts[todo.id].changesText !== "") && <i className="iv-draft-dot" title="此待办有草稿或回执" />}
            </button>
          </li>)}</ul>}
        <div className="iv-rail-foot"><button type="button" className="iv-secondary iv-wide" onClick={() => void refresh()} disabled={pending}>刷新权威状态</button><p>目标失效后，旧草稿的提交会被阻止；竞态已入队的命令交给编排器裁决。</p></div>
      </aside>
      <main className="iv-main">
        {!authoritySettled && <section className="iv-context iv-loading" role="status" aria-live="polite"><span className="iv-kind">读取中</span><h2>正在核对完整权威状态</h2><p className="iv-reason">评价决定与待办列表全部读取完成后，才会显示可操作项和首张草稿。</p></section>}
        {subject ? <>
          <div className="iv-context">
            <div className="iv-context-title"><span className="iv-kind">{SOURCE_LABEL[subject.source]}</span><h2>{subject.title}</h2><code>{subject.targetId}</code></div>
            <p className="iv-reason"><b>为什么在这里</b>{subject.reason}</p>
            <div className="iv-facts"><h3>决定前，先看这些事实</h3><ul>{subject.facts.map((fact) => <li key={fact}>{fact}</li>)}</ul></div>
            {subject.info && <p className="iv-info" role="note">{subject.info}</p>}
            <nav className="iv-links" aria-label="回到上下文核对"><span>回上下文核对</span>
              <button type="button" onClick={() => goTo("flow", subject.kind === "task" || subject.kind === "rerun" ? { taskId: subject.targetId } : {}, hasUnsaved)}>工作流</button>
              <button type="button" onClick={() => goTo("evidence.timeline", subject.kind === "task" || subject.kind === "rerun" ? { taskId: subject.targetId } : {}, hasUnsaved)}>时间线</button>
              {subject.evaluationId && (() => { const match = /^eval-(\d+)$/i.exec(subject.evaluationId); const round = match ? Number(match[1]) : 0; return <button type="button" onClick={() => goTo("evaluation", { evaluationId: subject.evaluationId!, ...(round > 0 ? { round: String(round) } : {}) }, hasUnsaved)}>评价档案</button>; })()}
              <button type="button" onClick={() => goTo("evidence.files", {}, hasUnsaved)}>证据文件</button>
              <button type="button" onClick={() => goTo("run-overview", {}, hasUnsaved)}>运行概览</button>
            </nav>
          </div>
        </> : selectedDraft ? <div className="iv-context iv-context-orphan"><span className="iv-kind">提交回执留存</span><h2>{selectedDraft.label}</h2><p className="iv-reason"><b>目标已离开当前待办</b>下面保留操作结果与幂等键供核对；不会基于已经失效的目标显示新表单。</p></div> : null}
        {selectedDraft && selectedId !== null ? <DraftForm key={selectedId} todo={selectedTodo} draft={selectedDraft}
          onChange={updateDraft} onDiscard={discard} onSubmit={submit} pending={pending} onCheckOutcome={() => void checkOutcome()}
          rejectionNote={rejectionNote} checked={checked} readonlyReason={readonlyReason} /> : null}
        {authoritySettled && !selectedDraft && !subject && <section className="iv-empty">
          <span className="iv-eyebrow">CLEAR FOR NOW</span><h2>当前没有需要你处理的事项</h2><p>{snapshot.state.status === "ready" ? "没有运行中控制、等待人工的任务或当前评价决定。这里只反映刚刚读取的权威状态。" : "权威状态尚未成功读取，因此不把空列表当成“没有待办”。请检查连接后刷新。"}</p>
          {snapshot.state.status === "ready" && rawStatus === "running" ? <button type="button" className="iv-primary" onClick={() => void refresh()}>查看运行控制</button> : <button type="button" className="iv-primary" onClick={() => void refresh()}>重新读取状态</button>}
          <div className="iv-links"><span>去核对运行</span><button type="button" onClick={() => goTo("run-overview")}>运行概览</button><button type="button" onClick={() => goTo("evidence.timeline")}>时间线</button></div>
        </section>}
        {hasUnsaved && <p className="iv-info" role="note">当前有尚未安全提交的草稿；切换页签或刷新前会先向你确认。</p>}
        {selectedResultLocked && <p className="iv-footnote">本次结果保留在当前页面；<button type="button" className="iv-quiet" data-testid="receipt-history-link" onClick={() => switchPanel("history")}>去「历史与回执」核对</button>该运行的正式记录与仅存本机的回执。</p>}
      </main>
    </div>}
    <footer className="iv-footer"><span>形状与必填只是第一道门。语义拒绝码、失败记录与最终结果以编排器及正式档案为准。</span><span>不手填目标 ID · 不直写运行文件 · 不重算规则</span></footer>
  </div>;
}
