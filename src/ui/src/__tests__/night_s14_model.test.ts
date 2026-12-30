import { describe, expect, it } from "vitest";
import type { RunSnapshot } from "../core/run";
import { buildCommand, makeDraft, parseChanges, projectTodos, validateDraft, type Draft } from "../modules/interventions";

function snap(raw: Record<string, unknown>, extra: Record<string, unknown> = {}): RunSnapshot {
  return {
    runId: "run-1", generation: 1, visible: true, phase: "ready",
    summary: { status: "ready", data: { sealed: false } },
    state: { status: "ready", raw, data: null, source: null, error: null },
    evaluation: { status: "idle", evaluationId: null, decision: null },
    ...extra,
  } as unknown as RunSnapshot;
}
const filled = (todo: ReturnType<typeof projectTodos>[number], patch: Partial<Draft> = {}): Draft => ({ ...makeDraft(todo), ...patch });
const optionValues = (todo: ReturnType<typeof projectTodos>[number]) => todo.options.map((o) => o.value);

describe("step14 authoritative projection", () => {
  it("projects nothing for terminal, sealed or non-authoritative snapshots", () => {
    expect(projectTodos(snap({ status: "completed", tasks: [{ id: "T1", status: "NEEDS_HUMAN" }] }))).toEqual([]);
    expect(projectTodos(snap({ status: "running" }, { summary: { status: "ready", data: { sealed: true } } }))).toEqual([]);
    expect(projectTodos({ ...snap({ status: "running" }), state: { status: "stale", raw: { status: "running" } } } as unknown as RunSnapshot)).toEqual([]);
  });
  it("offers only pause or resume in matching runtime states, and failed is read-only", () => {
    const running = projectTodos(snap({ status: "running" }));
    expect(running.map((t) => t.id)).toEqual(["runtime:running"]);
    expect(optionValues(running[0])).toEqual(["pause"]);
    expect(optionValues(projectTodos(snap({ status: "paused" }))[0])).toEqual(["resume"]);
    expect(optionValues(projectTodos(snap({ status: "needs_human" }))[0])).toEqual([]);
    const failed = projectTodos(snap({ status: "failed", tasks: [{ id: "T1", status: "FAILED", attempt: 0, retry_limit: 3 }] }));
    expect(failed.map((t) => t.kind)).toEqual(["failed"]);
  });
  it("projects valid task adjudication, keeps target fixed and hides accept on drift", () => {
    const raw = { status: "needs_human", tasks: [{ id: "T1", status: "NEEDS_HUMAN", attempt: 1, retry_limit: 3, last_error: "rework", attempts: [{ outcome: "FAIL_EVAL" }] }], tickets: [{ task_id: "T1", ticket_id: "96a", status: "NEEDS_HUMAN" }] };
    const [task] = projectTodos(snap(raw));
    expect(task.kind).toBe("task"); expect(task.targetId).toBe("T1");
    expect(optionValues(task)).toEqual(["accept", "reject", "retry"]);
    expect(task.facts.join("\n")).toContain("rework");
    expect(task.options.find((o) => o.value === "accept")?.risk).toBe(true);
    const drift = projectTodos(snap({ ...raw, tasks: [{ ...raw.tasks[0], attempts: [{ outcome: "FAILED_DRIFT" }] }] }))[0];
    expect(optionValues(drift)).toEqual(["reject", "retry"]);
    expect(drift.facts.join("\n")).toContain("不允许人工接受");
    expect(buildCommand(filled(task, { choice: "reject", reason: "不接受这次结果" }), task)).toEqual({ type: "adjudicate", task_id: "T1", decision: "reject", reason: "不接受这次结果" });
  });
  it("builds one rerun card for a budgeted task from latest real ticket and respects the gate", () => {
    const raw = { status: "running", config: { run: { attempt_limit: 4 } }, tasks: [{ id: "T7", status: "FAILED", attempt: 2, attempts: [{ outcome: "FAIL_TESTS" }] }], tickets: [{ task_id: "T7", ticket_id: "old", status: "FAILED" }, { task_id: "T7", ticket_id: "new", status: "BLOCKED" }] };
    const todos = projectTodos(snap(raw));
    const reruns = todos.filter((t) => t.kind === "rerun");
    expect(reruns).toHaveLength(1); expect(reruns[0].targetId).toBe("T7");
    expect(reruns[0].facts.join("\n")).toContain("old"); expect(reruns[0].facts.join("\n")).toContain("new");
    expect(buildCommand(filled(reruns[0], { choice: "rerun-ticket" }), reruns[0])).toEqual({ type: "rerun-ticket", task_id: "T7" });
    expect(projectTodos(snap({ ...raw, tasks: [{ ...raw.tasks[0], attempt: 4 }] })).some((t) => t.kind === "rerun")).toBe(false);
    expect(projectTodos(snap({ ...raw, tasks: [{ ...raw.tasks[0], status: "DONE" }] })).some((t) => t.kind === "rerun")).toBe(false);
    expect(projectTodos(snap({ ...raw, tasks: [{ ...raw.tasks[0], status: "RUNNING" }] })).some((t) => t.kind === "rerun")).toBe(false);
    expect(projectTodos(snap({ ...raw, tasks: [{ ...raw.tasks[0], attempts: [{ outcome: "PASS" }] }] })).some((t) => t.kind === "rerun")).toBe(false);
    expect(projectTodos(snap({ ...raw, tasks: [{ ...raw.tasks[0], retry_limit: 0 }] })).some((t) => t.kind === "rerun")).toBe(false);
  });
  it("distinguishes evaluation human tradeoffs from execution failure and never duplicates P-EVALUATION", () => {
    const base = { status: "running", evaluation: { status: "waiting_human", waiting_human: { evaluation_id: "eval-0002", round_no: 2, reason: "blocking_findings" }, current_acceptance_id: "acceptance-old", budget: { max_revisions: 2, revisions_used: 1, revisions_remaining: 1 } }, tasks: [{ id: "P-EVALUATION", status: "NEEDS_HUMAN" }], tickets: [] };
    const off = snap(base);
    const unknown = projectTodos(off);
    const unknownEval = unknown.filter((t) => t.kind === "evaluation");
    expect(unknownEval).toHaveLength(1); expect(unknown.some((t) => t.id.includes("P-EVALUATION"))).toBe(false);
    expect(unknownEval[0].options.map((o) => o.value)).toEqual(["accept", "request_revision", "terminate"]);
    expect(unknownEval[0].options[0]).toMatchObject({ risk: true, requiresChanges: true });
    expect(unknownEval[0].facts.join("\n")).toContain("acceptance-old");
    const evaluated = snap(base, { evaluation: { status: "ready", evaluationId: "eval-0002", decision: { outcome: "needs_human", rule_id: "r1", open_blocking_finding_ids: ["F1", "F2"], budget: { max_revisions: 2, revisions_used: 2, revisions_remaining: 0 } } } });
    const todo = projectTodos(evaluated)[0];
    expect(todo.facts.join("\n")).toContain("F1、F2");
    const failed = projectTodos(snap({ ...base, evaluation: { status: "waiting_human", waiting_human: { evaluation_id: "eval-0002", reason: "execution_failed" } } }));
    const failedEval = failed.filter((t) => t.kind === "evaluation");
    expect(failedEval).toHaveLength(1); expect(failedEval[0].options.map((o) => o.value)).toEqual(["retry_evaluation", "terminate"]);
    expect(failedEval[0].facts.join("\n")).toContain("不消耗质量修订预算");
  });
  it("validates conditions/reasons and emits exact five command shapes", () => {
    const evalRaw = { status: "running", evaluation: { status: "waiting_human", waiting_human: { evaluation_id: "eval-0002", reason: "needs_human" } }, tasks: [] };
    const todo = projectTodos(snap(evalRaw, { evaluation: { status: "ready", evaluationId: "eval-0002", decision: { outcome: "needs_human", open_blocking_finding_ids: ["F1"], budget: {} } } }))[0];
    expect(validateDraft(filled(todo, { choice: "accept", reason: "负责人接受风险", changesText: " 第一条\n\n第二条 " }), todo)).toEqual([]);
    expect(validateDraft(filled(todo, { choice: "accept", reason: " " }), todo).map((e) => e.field)).toEqual(["reason", "changes"]);
    expect(parseChanges(" a\r\n b ")).toEqual(["a", "b"]);
    expect(buildCommand(filled(todo, { choice: "accept", reason: "  接受风险  ", changesText: "保留条件A\n保留条件B" }), todo)).toEqual({ type: "evaluation-decision", evaluation_id: "eval-0002", decision: "accept", reason: "接受风险", required_changes: ["保留条件A", "保留条件B"] });
    expect(buildCommand(filled(todo, { choice: "request_revision", reason: "补充证据", changesText: "证明A" }), todo)).toMatchObject({ decision: "request_revision", required_changes: ["证明A"] });
    // Even stale text left in the draft is removed from non-condition commands.
    expect(buildCommand(filled(todo, { choice: "terminate", reason: "停止", changesText: "不应发送" }), todo)).toMatchObject({ decision: "terminate", required_changes: [] });
    expect(validateDraft(filled(todo, { choice: "request_revision", reason: "补充" }), todo).map((e) => e.field)).toEqual(["changes"]);
    expect(validateDraft(filled(todo, { choice: "terminate", reason: "停止" }), { ...todo, fingerprint: "changed" }).map((e) => e.field)).toEqual(["stale"]);
    const runtime = projectTodos(snap({ status: "running" }))[0];
    expect(buildCommand(filled(runtime, { choice: "pause" }), runtime)).toEqual({ type: "pause", kill_running: false });
    expect(buildCommand(filled(runtime, { choice: "pause", killRunning: true }), runtime)).toEqual({ type: "pause", kill_running: true });
    expect(buildCommand(filled(projectTodos(snap({ status: "paused" }))[0], { choice: "resume" }), projectTodos(snap({ status: "paused" }))[0])).toEqual({ type: "resume" });
  });
});
