// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RunStore, type RunCapabilities, type RunDataPort, type RunDataResult, type RunDetail } from "../core/run";
import InterventionsView, { type ControlPort } from "../modules/interventions";

const ok = <T,>(data: T): RunDataResult<T> => ({ ok: true, data });
const tick = (ms = 15): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));
interface Gate<T> { readonly promise: Promise<T>; readonly resolve: (value: T) => void }
function gate<T>(): Gate<T> {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}
const waitingState = (seq: number) => ({
  run_id: "run-view", seq, status: "needs_human", tasks: [], tickets: [],
  evaluation: { status: "waiting_human", current_evaluation_id: "eval-0102", current_acceptance_id: null, waiting_human: { evaluation_id: "eval-0102", reason: "needs_human", round_no: 1 } },
});
const decision = (blockers: readonly string[]) => ({ evaluation_id: "eval-0102", outcome: "needs_human", rule_id: "rule-0102", open_blocking_finding_ids: blockers, budget: { max_revisions: 3, revisions_used: 1, revisions_remaining: 2 } });

function makeHarness(initialBlockers: readonly string[]) {
  const control = { state: waitingState(1) as unknown, decision: decision(initialBlockers) as unknown, holdDecision: null as Promise<RunDataResult<unknown>> | null };
  const port = {
    listRuns: vi.fn(async () => ok([])),
    getRun: vi.fn(async (runId: string) => ok({ runId, title: runId } as unknown as RunDetail)),
    getCapabilities: vi.fn(async () => ok({ flags: {} } as RunCapabilities)),
    readText: vi.fn(async () => ok("")),
    readJson: vi.fn(async (_runId: string, path: string): Promise<RunDataResult<unknown>> => {
      if (path === "state.json") return ok(control.state);
      if (path === "graph.json") return ok({ workflow: { nodes: [], edges: [], playbooks: {} }, tasks: [] });
      if (path === "layout.json") return ok({ viewport: { x: 1, y: 2, zoom: 1 }, nodes: {} });
      if (path === "evaluations/eval-0102/decision.json") return control.holdDecision ?? ok(control.decision);
      if (path === "targets/goal.json" || path.startsWith("evaluations/eval-0102/")) return ok({});
      return Promise.reject(new Error(`unexpected read ${path}`));
    }),
    listDirectory: vi.fn(async () => ok({ path: "", entries: [] })),
    readEvents: vi.fn(async () => ok({ text: "", nextCursor: { offset: 0 }, reset: true })),
  } satisfies RunDataPort;
  const controlPort: ControlPort = { submit: vi.fn(async () => ({ kind: "submitted" as const, status: 202 as const, file: "control/key.json" })) };
  const store = new RunStore(port, { autoStart: false });
  return { control, port, controlPort, store };
}

afterEach(cleanup);

describe("step14 interventions view authority", () => {
  it("projects no todo and creates no draft until the evaluation decision read settles", async () => {
    const harness = makeHarness(["F-102"]);
    const held = gate<RunDataResult<unknown>>();
    harness.control.holdDecision = held.promise;
    const view = render(<InterventionsView runId="run-view" store={harness.store} port={harness.controlPort} />);
    act(() => { void harness.store.refresh(); });
    await act(async () => { await tick(); });
    expect(harness.store.getSnapshot().state.status).toBe("ready");
    expect(harness.store.getSnapshot().evaluation.status).toBe("loading");
    expect(harness.store.getSnapshot().phase).toBe("loading");
    expect(view.container.querySelectorAll(".iv-todo")).toHaveLength(0);
    expect(view.container.querySelector(".iv-empty")).toBeNull();
    expect(view.container.querySelector(".iv-draft-meta")).toBeNull();
    expect(view.container.querySelector(".iv-loading")?.textContent).toContain("完整权威状态");

    harness.control.holdDecision = null;
    await act(async () => { held.resolve(ok(harness.control.decision)); await tick(); });
    expect(harness.store.getSnapshot().phase).toBe("ready");
    expect(view.container.querySelectorAll(".iv-todo")).toHaveLength(1);
    expect(view.container.querySelector(".iv-draft-meta .iv-badge")?.textContent).toBe("草稿暂存在本页 · 尚未提交");
    const accept = view.container.querySelector('input[name="intervention-choice"][value="accept"]') as HTMLInputElement;
    expect(accept).not.toBeNull();
    expect(view.container.textContent).toContain("F-102");
  });

  it("lets an unedited draft follow authority, but keeps an edited draft stale until explicit discard", async () => {
    const harness = makeHarness(["F-102"]);
    const view = render(<InterventionsView runId="run-view" store={harness.store} port={harness.controlPort} />);
    await act(async () => { void harness.store.refresh(); await tick(); });
    const badge = () => view.container.querySelector(".iv-draft-meta .iv-badge")?.textContent;
    const key = () => view.container.querySelector(".iv-key")?.getAttribute("title");
    expect(badge()).toBe("草稿暂存在本页 · 尚未提交");
    const firstKey = key();
    expect(firstKey).toMatch(/^[0-9a-f-]{36}$/);

    harness.control.decision = decision(["F-102", "F-202"]);
    await act(async () => { await harness.store.refresh(); await tick(); });
    expect(badge()).toBe("草稿暂存在本页 · 尚未提交");
    expect(key()).not.toBe(firstKey);
    expect((view.container.querySelector(".iv-primary") as HTMLButtonElement).disabled).toBe(false);

    fireEvent.click(view.container.querySelector('input[name="intervention-choice"][value="accept"]')!);
    fireEvent.change(screen.getByLabelText(/判断理由/), { target: { value: "负责人决定带风险接受" } });
    const editedKey = key();
    expect(view.container.textContent).toContain("F-202");

    harness.control.decision = decision(["F-102", "F-202", "F-303"]);
    await act(async () => { await harness.store.refresh(); await tick(); });
    expect(badge()).toBe("草稿基于旧状态");
    expect((view.container.querySelector("fieldset") as HTMLFieldSetElement).disabled).toBe(true);
    expect((view.container.querySelector(".iv-primary") as HTMLButtonElement).disabled).toBe(true);
    expect(key()).toBe(editedKey);
    expect((screen.getByLabelText(/判断理由/) as HTMLTextAreaElement).value).toBe("负责人决定带风险接受");
    expect((screen.getByRole("button", { name: "丢弃草稿" }) as HTMLButtonElement).disabled).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "丢弃草稿" }));
    expect(badge()).toBe("草稿暂存在本页 · 尚未提交");
    expect(key()).not.toBe(editedKey);
    expect(view.container.querySelector("#iv-reason")).toBeNull();
    expect((view.container.querySelector("fieldset") as HTMLFieldSetElement).disabled).toBe(false);
    expect(screen.queryByRole("button", { name: "丢弃草稿" })).toBeNull();
  });

  it("drops an untouched orphan draft and shows the authoritative empty state", async () => {
    const harness = makeHarness(["F-102"]);
    const view = render(<InterventionsView runId="run-view" store={harness.store} port={harness.controlPort} />);
    await act(async () => { void harness.store.refresh(); await tick(); });
    expect(view.container.querySelector(".iv-draft-meta")).not.toBeNull();

    harness.control.state = { run_id: "run-view", seq: 2, status: "completed", tasks: [], tickets: [], evaluation: { current_evaluation_id: null, current_acceptance_id: null } };
    await act(async () => { await harness.store.refresh(); await tick(); });
    expect(view.container.querySelector(".iv-draft-meta")).toBeNull();
    expect(view.container.querySelector(".iv-context-orphan")).toBeNull();
    expect(view.container.querySelector(".iv-empty")?.textContent).toContain("当前没有需要你处理的事项");
    expect(view.container.querySelectorAll(".iv-todo")).toHaveLength(0);
  });

  it("retains an edited orphan draft and every entered field without allowing submission", async () => {
    const harness = makeHarness(["F-102"]);
    const view = render(<InterventionsView runId="run-view" store={harness.store} port={harness.controlPort} />);
    await act(async () => { void harness.store.refresh(); await tick(); });
    fireEvent.click(view.container.querySelector('input[name="intervention-choice"][value="accept"]')!);
    fireEvent.change(screen.getByLabelText(/判断理由/), { target: { value: "保留的人工判断" } });
    fireEvent.change(view.container.querySelector("#iv-changes")!, { target: { value: "保留条件甲\n保留条件乙" } });
    const key = view.container.querySelector(".iv-key")?.getAttribute("title");

    harness.control.state = { run_id: "run-view", seq: 3, status: "completed", tasks: [], tickets: [], evaluation: { current_evaluation_id: null, current_acceptance_id: null } };
    await act(async () => { await harness.store.refresh(); await tick(); });
    expect(view.container.querySelector(".iv-context-orphan")).not.toBeNull();
    expect(view.container.querySelector(".iv-draft-meta .iv-badge")?.textContent).toBe("草稿基于旧状态");
    expect(view.container.querySelector(".iv-key")?.getAttribute("title")).toBe(key);
    expect((screen.getByLabelText(/判断理由/) as HTMLTextAreaElement).value).toBe("保留的人工判断");
    expect((view.container.querySelector("#iv-changes") as HTMLTextAreaElement).value).toBe("保留条件甲\n保留条件乙");
    expect((view.container.querySelector("fieldset") as HTMLFieldSetElement).disabled).toBe(true);
    const submit = view.container.querySelector(".iv-primary") as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    fireEvent.click(submit);
    expect(harness.controlPort.submit).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "丢弃草稿" }));
    expect(view.container.querySelector(".iv-context-orphan")).toBeNull();
    expect(view.container.querySelector(".iv-draft-meta")).toBeNull();
    expect(view.container.querySelector(".iv-empty")?.textContent).toContain("当前没有需要你处理的事项");
  });

  it("preselects the only available option without treating it as a user edit", async () => {
    const harness = makeHarness(["F-102"]);
    harness.control.state = { run_id: "run-view", seq: 4, status: "running", tasks: [], tickets: [] };
    const view = render(<InterventionsView runId="run-view" store={harness.store} port={harness.controlPort} />);
    await act(async () => { void harness.store.refresh(); await tick(); });
    const pause = view.container.querySelector('input[name="intervention-choice"][value="pause"]') as HTMLInputElement;
    expect(pause).not.toBeNull();
    expect(pause.checked).toBe(true);
    expect(view.container.querySelector(".iv-draft-meta .iv-badge")?.textContent).toBe("草稿暂存在本页 · 尚未提交");
    expect(view.container.querySelector(".iv-kill input")?.hasAttribute("disabled")).toBe(false);
    fireEvent.click(view.container.querySelector(".iv-kill input")!);
    fireEvent.click(view.container.querySelector(".iv-primary")!);
    const dialog = screen.getByRole("alertdialog");
    expect(dialog.textContent).toContain("请求暂停运行");
    expect(dialog.textContent).toContain("中断当前票");
    expect(harness.controlPort.submit).not.toHaveBeenCalled();
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(view.container.querySelector(".iv-draft-meta .iv-badge")?.textContent).toBe("草稿暂存在本页 · 尚未提交");
  });

  it("retains a checked kill_running choice on an orphaned runtime draft", async () => {
    const harness = makeHarness(["F-102"]);
    harness.control.state = { run_id: "run-view", seq: 5, status: "running", tasks: [], tickets: [] };
    const view = render(<InterventionsView runId="run-view" store={harness.store} port={harness.controlPort} />);
    await act(async () => { void harness.store.refresh(); await tick(); });
    fireEvent.click(view.container.querySelector(".iv-kill input")!);
    const key = view.container.querySelector(".iv-key")?.getAttribute("title");

    harness.control.state = { run_id: "run-view", seq: 6, status: "completed", tasks: [], tickets: [], evaluation: { current_evaluation_id: null, current_acceptance_id: null } };
    await act(async () => { await harness.store.refresh(); await tick(); });
    const retained = view.container.querySelector(".iv-kill input") as HTMLInputElement;
    expect(view.container.querySelector(".iv-context-orphan")).not.toBeNull();
    expect(view.container.querySelector(".iv-key")?.getAttribute("title")).toBe(key);
    expect(retained).not.toBeNull();
    expect(retained.checked).toBe(true);
    expect(retained.disabled).toBe(true);
    expect(view.container.textContent).toContain("原草稿勾选了中断运行中的票");
    expect((view.container.querySelector(".iv-primary") as HTMLButtonElement).disabled).toBe(true);
    expect(harness.controlPort.submit).not.toHaveBeenCalled();
  });

  it("omits the boundary and procedural footer copy from the pending view", async () => {
    const harness = makeHarness(["F-102"]);
    const view = render(<InterventionsView runId="run-view" store={harness.store} port={harness.controlPort} />);
    await act(async () => { void harness.store.refresh(); await tick(); });

    const text = view.container.textContent ?? "";
    expect(view.container.querySelector(".iv-boundary")).toBeNull();
    expect(view.container.querySelector(".iv-footer")).toBeNull();
    expect(text).not.toContain("边界先说清");
    expect(text).not.toContain("提交成功 ≠ 已暂停 / 已通过");
    expect(text).not.toContain("只检查形状并排队");
    expect(text).not.toContain("语义规则由编排器裁决");
    expect(text).not.toContain("形状与必填只是第一道门");
    expect(text).not.toContain("语义拒绝码");
    expect(text).not.toContain("失败记录与最终结果");
    expect(text).not.toContain("不手填目标 ID");
    expect(text).not.toContain("不直写运行文件");
    expect(text).not.toContain("不重算规则");
    expect(view.container.querySelector(".iv-header h1")?.textContent).toBe("现在，需要你作决定");
    expect(view.container.querySelectorAll(".iv-todo")).toHaveLength(1);
    expect(view.container.querySelector(".iv-draft-meta")).not.toBeNull();
  });
});
