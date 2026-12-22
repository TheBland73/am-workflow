/** Five human intervention forms (spec-ui §5, PLAN §4). */
import { useState, type ReactNode } from "react";
import { newIdempotencyKey, postControl, type ControlCommand, type ControlResult } from "../../api";
import { useApiBase } from "../../state";

type ResultKind = "submitted" | "processed" | "duplicate_pending" | "rejected" | "failed" | "error";
interface ResultView { kind: ResultKind; status: string; code: string; text: string; }

function toResultView(result: ControlResult): ResultView {
  const status = result.status !== null ? String(result.status) : "";
  const code = result.code ?? "";
  if (result.kind === "submitted") {
    return { kind: "submitted", status, code, text: `已提交（${result.file ?? "control"}），等待编排器消费，尚未生效` };
  }
  if (result.kind === "processed") {
    return { kind: "processed", status, code, text: "已处理（已生效）：该命令此前已被消费" };
  }
  if (result.kind === "duplicate_pending") {
    return { kind: "duplicate_pending", status, code, text: "命令尚未被消费（DUPLICATE_PENDING），请等待编排器处理" };
  }
  if (result.kind === "sealed") {
    return { kind: "rejected", status, code, text: "run 已封存（RUN_SEALED），命令被拒绝" };
  }
  if (result.kind === "rejected") {
    return { kind: "rejected", status, code, text: `命令被拒绝：${code || "400"}` };
  }
  if (result.kind === "failed") {
    return { kind: "failed", status, code, text: `提交失败：${code || "500"}` };
  }
  return { kind: "error", status, code, text: `请求出错：${result.message ?? code ?? "network error"}` };
}

function splitLines(value: string): string[] {
  return value.split("\n").map((line) => line.trim()).filter((line) => line !== "");
}

interface FormState {
  pending: boolean;
  result: ResultView | null;
  submit: (command: ControlCommand) => Promise<void>;
}

function useControlForm(onSubmitted?: () => void): FormState {
  const apiBase = useApiBase();
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState<ResultView | null>(null);
  const submit = async (command: ControlCommand) => {
    if (pending) return;
    setPending(true);
    try {
      const options = {
        ...(apiBase ? { baseUrl: apiBase } : {}),
        idempotencyKey: newIdempotencyKey(),
      };
      const response = await postControl(command, options);
      setResult(toResultView(response));
      onSubmitted?.();
    } finally {
      setPending(false);
    }
  };
  return { pending, result, submit };
}

function ResultBox({ id, result }: { id: string; result: ResultView | null }) {
  return (
    <div
      data-testid={id}
      data-kind={result?.kind ?? ""}
      data-status={result?.status ?? ""}
      data-code={result?.code ?? ""}
      className="se-muted"
    >
      {result?.text ?? ""}
    </div>
  );
}

function FormPanel({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section data-testid={id} className="se-panel se-control-form">
      <h3 className="se-panel-title">{title}</h3>
      {children}
    </section>
  );
}

export function InterventionsPanel({ onSubmitted }: { onSubmitted?: () => void }) {
  const [pauseKill, setPauseKill] = useState(false);
  const [rerunTaskId, setRerunTaskId] = useState("");
  const [adjTaskId, setAdjTaskId] = useState("");
  const [adjDecision, setAdjDecision] = useState<"accept" | "reject" | "retry">("accept");
  const [adjReason, setAdjReason] = useState("");
  const [evalId, setEvalId] = useState("");
  const [evalChoice, setEvalChoice] = useState<"accept" | "request_revision" | "terminate" | "retry_evaluation">("accept");
  const [evalReason, setEvalReason] = useState("");
  const [evalChanges, setEvalChanges] = useState("");
  const pause = useControlForm(onSubmitted);
  const resume = useControlForm(onSubmitted);
  const rerun = useControlForm(onSubmitted);
  const adjudicate = useControlForm(onSubmitted);
  const evalDecision = useControlForm(onSubmitted);
  return (
    <div className="se-interventions">
      <FormPanel id="control-pause" title="暂停运行">
        <label>
          <input
            type="checkbox"
            data-testid="pause-kill-running"
            checked={pauseKill}
            onChange={(event) => setPauseKill(event.target.checked)}
          />
          终止运行中的票（kill_running）
        </label>
        <button
          type="button"
          data-testid="submit-pause"
          disabled={pause.pending}
          onClick={() => void pause.submit({ type: "pause", kill_running: pauseKill })}
        >
          提交暂停
        </button>
        <ResultBox id="pause-result" result={pause.result} />
      </FormPanel>
      <FormPanel id="control-resume" title="恢复运行">
        <button
          type="button"
          data-testid="submit-resume"
          disabled={resume.pending}
          onClick={() => void resume.submit({ type: "resume" })}
        >
          提交恢复
        </button>
        <ResultBox id="resume-result" result={resume.result} />
      </FormPanel>
      <FormPanel id="control-rerun" title="重跑任务项">
        <input
          data-testid="rerun-task-id"
          value={rerunTaskId}
          onChange={(event) => setRerunTaskId(event.target.value)}
          placeholder="task_id"
        />
        <button
          type="button"
          data-testid="submit-rerun"
          disabled={rerun.pending}
          onClick={() => void rerun.submit({ type: "rerun-ticket", task_id: rerunTaskId })}
        >
          提交重跑
        </button>
        <ResultBox id="rerun-result" result={rerun.result} />
      </FormPanel>
      <FormPanel id="control-adjudicate" title="人工裁决">
        <input
          data-testid="adjudicate-task-id"
          value={adjTaskId}
          onChange={(event) => setAdjTaskId(event.target.value)}
          placeholder="task_id"
        />
        <select
          data-testid="adjudicate-decision"
          value={adjDecision}
          onChange={(event) => setAdjDecision(event.target.value as "accept" | "reject" | "retry")}
        >
          <option value="accept">accept</option>
          <option value="reject">reject</option>
          <option value="retry">retry</option>
        </select>
        <input
          data-testid="adjudicate-reason"
          value={adjReason}
          onChange={(event) => setAdjReason(event.target.value)}
          placeholder="reason"
        />
        <button
          type="button"
          data-testid="submit-adjudicate"
          disabled={adjudicate.pending}
          onClick={() => void adjudicate.submit({
            type: "adjudicate", task_id: adjTaskId, decision: adjDecision, reason: adjReason,
          })}
        >
          提交裁决
        </button>
        <ResultBox id="adjudicate-result" result={adjudicate.result} />
      </FormPanel>
      <FormPanel id="control-eval-decision" title="评价人工决定">
        <input
          data-testid="eval-decision-evaluation-id"
          value={evalId}
          onChange={(event) => setEvalId(event.target.value)}
          placeholder="evaluation_id"
        />
        <select
          data-testid="eval-decision-choice"
          value={evalChoice}
          onChange={(event) => setEvalChoice(event.target.value as typeof evalChoice)}
        >
          <option value="accept">accept</option>
          <option value="request_revision">request_revision</option>
          <option value="terminate">terminate</option>
          <option value="retry_evaluation">retry_evaluation</option>
        </select>
        <input
          data-testid="eval-decision-reason"
          value={evalReason}
          onChange={(event) => setEvalReason(event.target.value)}
          placeholder="reason"
        />
        <textarea
          data-testid="eval-decision-required-changes"
          value={evalChanges}
          onChange={(event) => setEvalChanges(event.target.value)}
          placeholder="每行一条 required_changes"
        />
        <button
          type="button"
          data-testid="submit-eval-decision"
          disabled={evalDecision.pending}
          onClick={() => void evalDecision.submit({
            type: "evaluation-decision",
            evaluation_id: evalId,
            decision: evalChoice,
            reason: evalReason,
            required_changes: splitLines(evalChanges),
          })}
        >
          提交评价决定
        </button>
        <ResultBox id="eval-decision-result" result={evalDecision.result} />
      </FormPanel>
    </div>
  );
}
