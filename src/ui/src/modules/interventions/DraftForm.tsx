import { useEffect, useMemo, useRef, useState } from "react";
import { newControlKey, type ControlOutcome, type InterventionCommand } from "../../core/control";
import type { InterventionTodo, OptionValue, TodoOption } from "./model";

export interface Draft {
  readonly todoId: string;
  readonly label: string;
  readonly fingerprint: string;
  readonly choice: OptionValue | null;
  readonly reason: string;
  readonly changesText: string;
  readonly killRunning: boolean;
  readonly key: string;
  readonly result: ControlOutcome | null;
}

export function makeDraft(todo: InterventionTodo): Draft {
  return { todoId: todo.id, label: todo.title, fingerprint: todo.fingerprint, choice: null, reason: "", changesText: "", killRunning: false, key: newControlKey(), result: null };
}

export function parseChanges(value: string): string[] {
  return value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
}

function selectedOption(draft: Draft, todo: InterventionTodo): TodoOption | null {
  if (draft.choice !== null) return todo.options.find((option) => option.value === draft.choice) ?? null;
  return todo.options.length === 1 ? todo.options[0] : null;
}

export function buildCommand(draft: Draft, todo: InterventionTodo): InterventionCommand | null {
  const reason = draft.reason.trim();
  const option = selectedOption(draft, todo);
  if (!option) return null;
  const choice = option.value;
  if ((todo.kind === "task" || todo.kind === "evaluation") && !reason) return null;
  if (todo.kind === "task" && (choice === "accept" || choice === "reject" || choice === "retry")) {
    return { type: "adjudicate", task_id: todo.targetId, decision: choice, reason };
  }
  if (todo.kind === "evaluation" && (choice === "accept" || choice === "request_revision" || choice === "terminate" || choice === "retry_evaluation")) {
    const keepsConditions = choice === "accept" || choice === "request_revision";
    return { type: "evaluation-decision", evaluation_id: todo.evaluationId ?? todo.targetId, decision: choice, reason, required_changes: keepsConditions ? parseChanges(draft.changesText) : [] };
  }
  if (todo.kind === "rerun" && choice === "rerun-ticket") return { type: "rerun-ticket", task_id: todo.targetId };
  if (todo.kind === "runtime" && choice === "pause") return { type: "pause", kill_running: draft.killRunning };
  if (todo.kind === "runtime" && choice === "resume") return { type: "resume" };
  return null;
}

export type Field = "choice" | "reason" | "changes" | "stale";
export interface FieldError { readonly field: Field; readonly message: string; }

export function validateDraft(draft: Draft, live: InterventionTodo | null): FieldError[] {
  const errors: FieldError[] = [];
  if (!live || live.fingerprint !== draft.fingerprint) {
    errors.push({ field: "stale", message: live ? "目标状态已经变化。这份草稿依据旧状态，不能继续提交；请核对新状态后丢弃旧草稿再操作。" : "目标已经失效或离开当前待办。这份草稿不能提交；回执仅用于核对，正式结果以状态与记录为准。" });
    return errors;
  }
  if (live.options.length === 0) {
    errors.push({ field: "stale", message: "当前没有经验证的可用操作，不发送命令。" });
    return errors;
  }
  const option = selectedOption(draft, live);
  if (!option) {
    errors.push({ field: "choice", message: "请先选择要怎么处理，并读完对应后果。" });
    return errors;
  }
  if ((live.kind === "task" || live.kind === "evaluation") && draft.reason.trim() === "") {
    errors.push({ field: "reason", message: "请写明判断理由；不会替你预填套话。" });
  }
  if (option.requiresChanges && parseChanges(draft.changesText).length === 0) {
    errors.push({ field: "changes", message: option.risk ? "带风险接受必须逐条写下要坚守的下游条件，每行一条。" : "要求修订必须写出具体修改要求，每行一条。" });
  }
  return errors;
}

const OUTCOME_TEXT: Readonly<Record<string, string>> = {
  kill: "已勾选终止运行中票：编排器处理暂停时可能中断当前票，请确认这是你要的后果。",
};

function resultMessage(result: ControlOutcome, key: string): { tone: "pending" | "observed" | "error"; title: string; detail: string } {
  switch (result.kind) {
    case "submitted": return { tone: "pending", title: "已提交，等待编排器处理，尚未生效", detail: `队列回执：control/${result.file}。这不代表已暂停、已通过或已执行；请刷新并核对正式状态与记录。` };
    case "processed": return { tone: "observed", title: "服务返回：此前已处理", detail: "该幂等键的结果已由服务确认，但这不替代正式 state 与接受记录；当前待办是否已解除，以刷新后的权威结果为准。" };
    case "duplicate_pending": return { tone: "error", title: "命令尚未被消费（DUPLICATE_PENDING）", detail: `服务保留了幂等键 ${key} 的原命令，尚未生效。草稿与幂等键已锁定；请等待编排器处理并刷新观察，不更换幂等键重提。` };
    case "sealed": return { tone: "error", title: "运行已封存，服务拒绝写入（RUN_SEALED）", detail: "没有新增待处理命令。封存边界由服务端强制；请只读核对正式记录。" };
    case "rejected": return { tone: "error", title: `命令未提交（HTTP ${result.status} · ${result.code}）`, detail: `${result.message || "服务拒绝了请求。"} 输入仍保留；修正后可重新提交，若内容未改则沿用这次草稿的幂等键。` };
    case "failed": return { tone: "error", title: `服务未能完成提交（HTTP ${result.status} · ${result.code}）`, detail: `${result.message || "写入失败。"} 当前没有成功证据；输入已保留，可用同一内容、同一幂等键重试。` };
    case "network": return { tone: "error", title: "请求异常，结果尚未知", detail: `${result.message}。若内容不改，重试会复用同一幂等键；修改内容才会生成新键。` };
  }
}

interface Props {
  readonly todo: InterventionTodo | null;
  readonly draft: Draft;
  readonly onChange: (patch: Partial<Pick<Draft, "choice" | "reason" | "changesText" | "killRunning">>) => void;
  readonly onDiscard: () => void;
  readonly onSubmit: (command: InterventionCommand) => Promise<void>;
  readonly pending: boolean;
  readonly onCheckOutcome: () => void;
  readonly rejectionNote: { readonly code: string; readonly message: string } | null;
  readonly checked: boolean;
  readonly readonlyReason?: string | null;
}

export function DraftForm({ todo, draft, onChange, onDiscard, onSubmit, pending, onCheckOutcome, rejectionNote, checked, readonlyReason = null }: Props) {
  const [errors, setErrors] = useState<FieldError[]>([]);
  const [confirming, setConfirming] = useState<{ command: InterventionCommand; option: TodoOption } | null>(null);
  const summaryRef = useRef<HTMLDivElement>(null);
  const statusRef = useRef<HTMLDivElement>(null);
  const confirmRef = useRef<HTMLButtonElement>(null);
  const option = useMemo(() => todo ? selectedOption(draft, todo) : null, [draft, todo]);
  const result = draft.result;
  const locked = result !== null && (result.kind === "submitted" || result.kind === "processed" || result.kind === "duplicate_pending" || result.kind === "sealed");
  const liveStale = !todo || todo.fingerprint !== draft.fingerprint;
  const resultView = result ? resultMessage(result, draft.key) : null;
  const orphanReason = !todo && (draft.reason !== "" || draft.choice === "accept" || draft.choice === "reject" || draft.choice === "retry" || draft.choice === "request_revision" || draft.choice === "terminate" || draft.choice === "retry_evaluation");
  const orphanChanges = !todo && (draft.changesText !== "" || draft.choice === "request_revision" || draft.choice === "accept");
  const orphanPause = !todo && (draft.choice === "pause" || draft.killRunning);

  useEffect(() => { if (errors.length > 0) summaryRef.current?.focus(); }, [errors]);
  useEffect(() => { if (result) statusRef.current?.focus(); }, [result]);
  useEffect(() => { if (confirming) confirmRef.current?.focus(); }, [confirming]);

  const change = (patch: Partial<Pick<Draft, "choice" | "reason" | "changesText" | "killRunning">>) => {
    setErrors([]);
    setConfirming(null);
    onChange(patch);
  };
  const attempt = () => {
    const found = validateDraft(draft, todo);
    setErrors(found);
    if (found.length > 0 || !todo || !option) return;
    const command = buildCommand(draft, todo);
    if (!command) return;
    if (option.risk || (command.type === "pause" && command.kill_running === true)) setConfirming({ command, option });
    else void onSubmit(command);
  };
  const errorFor = (field: Field) => errors.some((entry) => entry.field === field);
  const describedBy = (field: Field, hint?: string) => [hint, errorFor(field) ? "iv-field-error" : ""].filter(Boolean).join(" ") || undefined;
  const fieldError = errors.find((entry) => entry.field !== "stale");

  return <section className="iv-form-card" aria-label="受控命令草稿">
    <div className="iv-draft-meta"><span className={`iv-badge ${liveStale ? "iv-badge-warn" : ""}`}>{liveStale ? "草稿基于旧状态" : result && locked ? "草稿已锁定" : "草稿暂存在本页 · 尚未提交"}</span><code className="iv-key" title={draft.key}>幂等键 {draft.key.slice(0, 8)}…</code></div>
    {errors.length > 0 && <div className="iv-error-summary" role="alert" tabIndex={-1} ref={summaryRef}><strong>还不能提交，请先核对：</strong><ul>{errors.map((entry) => <li key={entry.field}><span id={entry.field === "stale" ? undefined : "iv-field-error"}>{entry.message}</span></li>)}</ul></div>}
    {readonlyReason && <p className="iv-info iv-readonly" role="note" data-testid="intervention-readonly"><strong>只读查看</strong>{readonlyReason}</p>}
    {liveStale && readonlyReason === null && <p className="iv-info iv-readonly" role="note" data-testid="intervention-stale-readonly"><strong>目标状态已变化</strong>当前目标已离开待办或已更新；旧草稿仅供核对，修改与提交已停用。请刷新后从当前待办重新操作。</p>}
    <fieldset disabled={pending || readonlyReason !== null || locked || staleLocked(liveStale, result)}>
      <legend>你要怎么处理？</legend>
      <div className="iv-options" role="radiogroup" aria-label="处理选项" aria-describedby={describedBy("choice")}>
        {todo?.options.map((candidate) => <label className={`iv-option ${option?.value === candidate.value ? "iv-option-on" : ""}`} key={candidate.value}>
          <input type="radio" name="intervention-choice" value={candidate.value} checked={option?.value === candidate.value} onChange={() => change({ choice: candidate.value })} aria-invalid={errorFor("choice") || undefined} />
          <span><strong>{candidate.label}</strong><small>{candidate.risk ? "需二次确认 · " : ""}{candidate.consequence}</small></span>
        </label>)}
      </div>
      {!todo && <p className="iv-muted">没有可提交的当前目标。</p>}
      {((option && (todo?.kind === "task" || todo?.kind === "evaluation")) || orphanReason) && <div className="iv-field">
        <label htmlFor="iv-reason">判断理由 <span>必填 · 写你自己的依据</span></label>
        <textarea id="iv-reason" value={draft.reason} rows={3} maxLength={2000} placeholder="例如：已核对失败尝试与隔离项，确认……" onChange={(event) => change({ reason: event.target.value })} aria-invalid={errorFor("reason") || undefined} aria-describedby={describedBy("reason")} />
      </div>}
      {(option?.requiresChanges || orphanChanges) && <div className="iv-field">
        <label htmlFor="iv-changes">{option?.changesLabel ?? "具体变更要求"} <span>每行一条，非空</span></label>
        <textarea id="iv-changes" value={draft.changesText} rows={4} placeholder={option?.risk ? "写下必须坚持的下游条件；每行一条" : "写明作者需要具体修改什么；每行一条"} onChange={(event) => change({ changesText: event.target.value })} aria-invalid={errorFor("changes") || undefined} aria-describedby={describedBy("changes")} />
        <small className="iv-hint">{option?.risk ? "未解决阻断项仍会被保留；这些条件将约束后续下游工作。" : "提交修订请求会追加修订预算；请写清可核验的修改要求。"}</small>
      </div>}
      {option?.value === "pause" && <label className="iv-kill"><input type="checkbox" checked={draft.killRunning} onChange={(event) => change({ killRunning: event.target.checked })} /><span><strong>同时终止运行中的票（kill_running）</strong><small>默认关闭。勾选会中断正在执行的票；只暂停调度时不要勾选。该选项需要二次确认。</small></span></label>}
      {orphanPause && <label className="iv-kill"><input type="checkbox" checked={draft.killRunning} disabled readOnly /><span><strong>同时终止运行中的票（kill_running）</strong><small>{draft.killRunning ? "原草稿勾选了中断运行中的票；目标已失效，仅保留所填内容供核对。" : "原草稿未勾选中断运行中的票；目标已失效，仅保留所填内容供核对。"}</small></span></label>}
    </fieldset>
    {fieldError && errors.length > 1 && <p className="iv-inline-error" role="alert">{fieldError.message}</p>}
    {resultView && <div className={`iv-receipt iv-receipt-${resultView.tone}`} role={resultView.tone === "error" ? "alert" : "status"} tabIndex={-1} ref={statusRef} data-kind={result?.kind}>
      <strong>{resultView.title}</strong><p>{resultView.detail}</p>
      {rejectionNote && <p className="iv-rejection"><b>编排器语义拒绝：</b>{rejectionNote.code} — {rejectionNote.message}。正式状态未因此改变，可核对后决定是否新建草稿重提。</p>}
      {checked && !rejectionNote && <p className="iv-muted">尚未读到该键的编排器拒绝记录；这不代表已生效，也不代表以后不会被拒绝。</p>}
      <small>核对办法：查看上方权威状态是否刷新、本待办是否消失及对应评价/接受记录；提交回执可在「历史与回执」核对，仅存本机、不等于正式决定。</small>
      {locked && <button type="button" className="iv-secondary" onClick={onCheckOutcome} disabled={pending}>刷新并核对结果</button>}
    </div>}
    <div className="iv-actions">
      <button type="button" className="iv-primary" onClick={attempt} disabled={readonlyReason !== null || locked || pending || liveStale || result?.kind === "sealed" || !todo?.options.length}>{pending ? "提交中…" : result?.kind === "network" || result?.kind === "failed" || result?.kind === "rejected" ? "沿用同键重新提交" : "核对并提交"}</button>
      {!locked && readonlyReason === null && (draft.choice !== null || draft.reason !== "" || draft.changesText !== "" || draft.killRunning) ? <button type="button" className="iv-quiet" onClick={() => { setConfirming(null); setErrors([]); onDiscard(); }} disabled={pending}>丢弃草稿</button> : null}
    </div>
    {confirming && todo && <div className="iv-confirm-backdrop"><div className="iv-confirm" role="alertdialog" aria-modal="true" aria-labelledby="iv-confirm-title" aria-describedby="iv-confirm-detail" onKeyDown={(event) => { if (event.key === "Escape" && !pending) setConfirming(null); }}>
      <span className="iv-eyebrow">受控命令 · 二次确认</span><h3 id="iv-confirm-title">确认要对「{todo.title}」执行此操作？</h3>
      <dl id="iv-confirm-detail">
        <div><dt>目标</dt><dd>{todo.targetId}</dd></div>
        <div><dt>选项</dt><dd>{confirming.option.label}</dd></div>
        <div><dt>后果</dt><dd>{confirming.option.consequence}</dd></div>
        {todo.kind === "evaluation" && <div><dt>必填条件摘要</dt><dd>{parseChanges(draft.changesText).length > 0 ? parseChanges(draft.changesText).join("；") : draft.changesText.trim() ? draft.changesText.trim() : "本选项不要求补充条件"}</dd></div>}
        {confirming.command.type === "pause" && confirming.command.kill_running ? <div><dt>中断选项</dt><dd>{OUTCOME_TEXT.kill}</dd></div> : null}
        <div><dt>理由摘要</dt><dd>{draft.reason.trim() || "此命令不要求理由"}</dd></div>
      </dl>
      <p className="iv-muted">确认后仍只通过受控队列提交；回执不等于生效。此确认不会更换幂等键。</p>
      <div className="iv-actions"><button type="button" className="iv-danger" ref={confirmRef} disabled={pending} onClick={() => { const chosen = confirming; setConfirming(null); void onSubmit(chosen.command); }}>{pending ? "提交中…" : "确认后果并提交"}</button><button type="button" className="iv-quiet" onClick={() => setConfirming(null)} disabled={pending}>返回检查</button></div>
    </div></div>}
  </section>;
}

function staleLocked(stale: boolean, result: ControlOutcome | null): boolean {
  return stale && result?.kind !== "network" && result?.kind !== "rejected" && result?.kind !== "failed";
}
