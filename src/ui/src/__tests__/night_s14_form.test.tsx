// @vitest-environment jsdom
import { useState } from "react";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { RunSnapshot } from "../core/run";
import type { InterventionCommand } from "../core/control";
import { DraftForm, makeDraft, projectTodos, type Draft } from "../modules/interventions";

function snap(raw: Record<string, unknown>, evaluation: Record<string, unknown> = {}): RunSnapshot {
  return { runId: "run-1", generation: 1, visible: true, phase: "ready", summary: { status: "ready", data: { sealed: false } }, state: { status: "ready", raw }, evaluation } as unknown as RunSnapshot;
}
const taskTodo = projectTodos(snap({ status: "needs_human", tasks: [{ id: "T1", status: "NEEDS_HUMAN", attempt: 1, retry_limit: 3, attempts: [{ outcome: "FAIL_EVAL" }] }], tickets: [] })).find((t) => t.kind === "task")!;
const evalTodo = projectTodos(snap({ status: "paused", evaluation: { status: "waiting_human", waiting_human: { evaluation_id: "eval-0002", reason: "needs_human" } } }, { status: "ready", evaluationId: "eval-0002", decision: { outcome: "needs_human", open_blocking_finding_ids: ["F1"] } })).find((t) => t.kind === "evaluation")!;
function radio(container: HTMLElement, value: string): HTMLInputElement { return container.querySelector(`input[type="radio"][value="${value}"]`)!; }

function Harness({ todo, onSubmit, initialResult }: { todo: typeof taskTodo; onSubmit: (c: InterventionCommand, k: string) => Promise<void>; initialResult?: Draft["result"] }) {
  const [draft, setDraft] = useState<Draft>(() => ({ ...makeDraft(todo), ...(initialResult ? { result: initialResult } : {}) }));
  const [pending, setPending] = useState(false);
  return <DraftForm todo={todo} draft={draft} pending={pending} onChange={(patch) => { if (pending) return; setDraft((old) => ({ ...old, ...patch, result: null })); }} onDiscard={() => setDraft(makeDraft(todo))} onSubmit={async (c) => { setPending(true); await onSubmit(c, draft.key); setPending(false); }} onCheckOutcome={() => {}} rejectionNote={null} checked={false} />;
}

describe("step14 accessible draft form", () => {
  afterEach(cleanup);
  it("validates before submit, focuses the summary, confirms with target and consequence using the same key", async () => {
    const submit = vi.fn(async (_command: InterventionCommand, _key: string) => {});
    const { container } = render(<Harness todo={taskTodo} onSubmit={submit} />);
    fireEvent.click(screen.getByRole("button", { name: "核对并提交" }));
    const alert = screen.getByRole("alert"); expect(document.activeElement).toBe(alert); expect(alert.textContent).toContain("请先选择");
    expect(submit).not.toHaveBeenCalled();
    fireEvent.click(radio(container, "accept"));
    expect(screen.getByLabelText(/判断理由/).tagName).toBe("TEXTAREA");
    fireEvent.click(screen.getByRole("button", { name: "核对并提交" }));
    expect(screen.getByRole("alert").textContent).toContain("请写明判断理由");
    fireEvent.change(screen.getByLabelText(/判断理由/), { target: { value: "已核对失败尝试与隔离区" } });
    fireEvent.click(screen.getByRole("button", { name: "核对并提交" }));
    const dialog = screen.getByRole("alertdialog");
    expect(dialog.textContent).toContain("T1"); expect(dialog.textContent).toContain("人工接受任务结果"); expect(dialog.textContent).toContain("已核对失败尝试与隔离区");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "确认后果并提交" }));
    expect(submit).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确认后果并提交" }));
    expect(submit).toHaveBeenCalledTimes(1); expect(submit.mock.calls[0][0]).toEqual({ type: "adjudicate", task_id: "T1", decision: "accept", reason: "已核对失败尝试与隔离区" });
    expect(submit.mock.calls[0][1]).toMatch(/^[0-9a-f-]{36}$/);
  });
  it("requires risk conditions for accept and includes each condition in the plain-language confirmation", async () => {
    const submit = vi.fn(async (_command: InterventionCommand, _key: string) => {});
    const { container } = render(<Harness todo={evalTodo} onSubmit={submit} />);
    fireEvent.click(radio(container, "accept"));
    expect(screen.getByText(/未解决阻断项仍会被保留/).textContent).toContain("未解决阻断项仍会被保留");
    fireEvent.change(screen.getByLabelText(/判断理由/), { target: { value: "负责人决定带风险接受" } });
    fireEvent.click(screen.getByRole("button", { name: "核对并提交" }));
    expect(screen.getByRole("alert").textContent).toContain("必须逐条写下要坚守的下游条件");
    const changes = container.querySelector("#iv-changes") as HTMLTextAreaElement;
    expect(changes.getAttribute("aria-invalid")).toBe("true");
    fireEvent.change(changes, { target: { value: "保留条件A\n\n保留条件B" } });
    fireEvent.click(screen.getByRole("button", { name: "核对并提交" }));
    const dialog = screen.getByRole("alertdialog"); expect(dialog.textContent).toContain("eval-0002"); expect(dialog.textContent).toContain("保留条件A；保留条件B");
    fireEvent.click(within(dialog).getByRole("button", { name: "确认后果并提交" }));
    expect(submit.mock.calls[0][0]).toEqual({ type: "evaluation-decision", evaluation_id: "eval-0002", decision: "accept", reason: "负责人决定带风险接受", required_changes: ["保留条件A", "保留条件B"] });
  });
  it("disables while pending and a 202 receipt stays pending, keeps input, and locks the key", () => {
    const submit = vi.fn(() => new Promise<void>(() => {}));
    const { container, unmount } = render(<Harness todo={taskTodo} onSubmit={submit} />);
    fireEvent.click(radio(container, "retry")); fireEvent.change(screen.getByLabelText(/判断理由/), { target: { value: "再试一次" } });
    fireEvent.click(screen.getByRole("button", { name: "核对并提交" }));
    const pending = screen.getByRole("button", { name: "提交中…" }) as HTMLButtonElement;
    expect(pending.disabled).toBe(true); expect((screen.getByLabelText(/判断理由/).closest("fieldset") as HTMLFieldSetElement).disabled).toBe(true);
    fireEvent.click(pending); expect(submit).toHaveBeenCalledTimes(1);
    unmount();
    const second = render(<Harness todo={taskTodo} onSubmit={vi.fn(async () => {})} initialResult={{ kind: "submitted", status: 202, file: "key.json" }} />);
    const receipt = second.container.querySelector('[data-kind="submitted"]')!;
    expect(receipt.textContent).toContain("已提交，等待编排器处理，尚未生效"); expect(receipt.querySelector("strong")!.textContent).not.toContain("已暂停");
    expect(screen.getByRole("button", { name: "刷新并核对结果" })).toBeTruthy(); expect(screen.queryByRole("button", { name: "丢弃草稿" })).toBeNull();
    expect((second.container.querySelector('input[type="radio"]')!.closest("fieldset") as HTMLFieldSetElement).disabled).toBe(true);
  });
  it("explains kill_running is off by default and sends pause without confirmation when unchecked", () => {
    const runtime = projectTodos(snap({ status: "running" }))[0];
    const submit = vi.fn(async (_command: InterventionCommand, _key: string) => {});
    const { container } = render(<Harness todo={runtime} onSubmit={submit} />);
    fireEvent.click(radio(container, "pause"));
    const kill = container.querySelector('input[type="checkbox"]') as HTMLInputElement; expect(kill.checked).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "核对并提交" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(submit.mock.calls[0][0]).toEqual({ type: "pause", kill_running: false });
  });
  it("retains input after rejection and shows duplicate-pending without unlocking", () => {
    const base = { ...makeDraft(taskTodo), choice: "retry" as const, reason: "再试" };
    const props = { todo: taskTodo, pending: false, onChange: () => {}, onDiscard: () => {}, onSubmit: async () => {}, onCheckOutcome: () => {}, rejectionNote: null, checked: false };
    const { rerender, container } = render(<DraftForm {...props} draft={{ ...base, result: { kind: "rejected", status: 400, code: "INVALID_COMMAND", message: "形状不正确" } }} rejectionNote={{ code: "ORCH_REJECTED", message: "语义不允许" }} checked />);
    expect(container.querySelector('[data-kind="rejected"]')!.textContent).toContain("INVALID_COMMAND"); expect(screen.getByText(/ORCH_REJECTED/).textContent).toContain("语义不允许");
    expect((screen.getByLabelText(/判断理由/) as HTMLTextAreaElement).value).toBe("再试"); expect((screen.getByRole("button", { name: "沿用同键重新提交" }) as HTMLButtonElement).disabled).toBe(false);
    rerender(<DraftForm {...props} draft={{ ...base, result: { kind: "duplicate_pending", status: 409, code: "DUPLICATE_PENDING", message: "pending" } }} />);
    const pending = container.querySelector('[data-kind="duplicate_pending"]')!;
    expect(pending.textContent).toContain("尚未被消费"); expect(screen.getByRole("button", { name: "刷新并核对结果" })).toBeTruthy(); expect((screen.getByLabelText(/判断理由/).closest("fieldset") as HTMLFieldSetElement).disabled).toBe(true);
  });
  it("keeps submit disabled for read-only clues with no controlled options", () => {
    const submit = vi.fn(async (_command: InterventionCommand, _key: string) => {});
    const clue = { ...taskTodo, options: [] };
    render(<Harness todo={clue} onSubmit={submit} />);
    const button = screen.getByRole("button", { name: "核对并提交" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    fireEvent.click(button);
    expect(submit).not.toHaveBeenCalled();
  });
});
