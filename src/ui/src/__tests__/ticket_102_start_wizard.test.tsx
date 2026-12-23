/// <reference types="vite/client" />
/**
 * #102 start wizard at its public UI and HTTP-client boundaries.
 * The supervisor and preflight runtime are injected; no real process is started.
 */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppApiError } from "../shell/preferences";
import { createStartApi, RECENT_PROJECTS_KEY, type StartApi } from "../modules/start/api";
import { StartWizard } from "../modules/start/StartView";
import type { PreflightCheck, PreflightResult, ResumableRun, StartRunRequest } from "../../../shared/app-contract";
import type { ResumeExistingResult, SupervisionRecord, SupervisorSnapshot, SupervisorStartResult } from "../../../shared/supervisor-contract";

const PROJECT = "D:\\Project\\demo";
const RUN_ID = "run-20261223-001";
const READY: PreflightResult = {
  ready: true,
  projectPath: PROJECT,
  checkedAt: "2026-12-23T02:00:00.000Z",
  checks: [],
  resumableRuns: [],
};

function check(level: PreflightCheck["level"], facts: Partial<PreflightCheck> = {}): PreflightCheck {
  return { id: "project", category: "project", level, reason: `${level} reason`, hint: null, ...facts };
}

function preflight(facts: Partial<PreflightResult> = {}): PreflightResult {
  return { ...READY, ...facts };
}

function snapshot(resumeExistingRun = false, records: SupervisionRecord[] = []): SupervisorSnapshot {
  return {
    capabilities: {
      resumeExistingRun: resumeExistingRun,
      startNewRun: true,
    },
    evidence: {},
    records,
    notices: [],
  } as unknown as SupervisorSnapshot;
}

function supervision(facts: Partial<SupervisionRecord> = {}): SupervisionRecord {
  return {
    version: 1,
    supervisionId: "sup-1",
    projectPath: PROJECT,
    ideaSummary: "demo",
    argsSummary: [],
    pid: 4242,
    identity: {},
    startedAt: "2026-12-23T02:00:00.000Z",
    runId: RUN_ID,
    attribution: "pending",
    attributionNote: null,
    processState: "starting",
    exit: null,
    formalStatus: null,
    formalUpdatedAt: null,
    lastError: null,
    ...facts,
  } as unknown as SupervisionRecord;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

function makeApi() {
  const preflight = vi.fn(async (_path: string): Promise<PreflightResult> => READY);
  const start = vi.fn(async (_input: StartRunRequest, _key: string): Promise<SupervisorStartResult> => ({ supervision: supervision() }));
  const supervisor = vi.fn(async (): Promise<SupervisorSnapshot> => snapshot(false));
  const resume = vi.fn(async (runId: string): Promise<ResumeExistingResult> => ({
    resumed: true, runId, adapter: "test", detail: "ok",
  }));
  const api: StartApi = { preflight, start, supervisor, resume };
  return { api, preflight, start, supervisor, resume };
}

function setup(api: StartApi, options: { readonly pollIntervalMs?: number } = {}) {
  const navigate = vi.fn();
  let guard: (() => boolean) | null = null;
  const registerLeaveGuard = vi.fn((next: (() => boolean) | null) => {
    guard = next;
  });
  const view = render(
    <StartWizard api={api} navigateToRun={navigate} pollIntervalMs={options.pollIntervalMs ?? 5} context={{ registerLeaveGuard }} />,
  );
  return { ...view, navigate, registerLeaveGuard, guard: () => guard };
}

async function fillReady(idea = "让现有测试全部通过") {
  fireEvent.change(screen.getByLabelText("项目目录"), { target: { value: PROJECT } });
  fireEvent.click(screen.getByRole("button", { name: "检查项目" }));
  await screen.findByText("检查通过，可以开始");
  fireEvent.change(screen.getByLabelText("这次想做什么"), { target: { value: idea } });
}

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  delete (window as unknown as { seDesktop?: { pickFolder?: unknown } }).seDesktop;
});

describe("#102 project input and preflight truth", () => {
  it("fills a picked folder, keeps it on cancel and exposes pass, warn, block and hints with truthful gating", async () => {
    const { api, preflight: probe } = makeApi();
    const pickFolder = vi.fn()
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce(PROJECT);
    (window as unknown as { seDesktop?: { pickFolder: typeof pickFolder } }).seDesktop = { pickFolder };
    probe
      .mockResolvedValueOnce(preflight({
        ready: false,
        checks: [
          check("pass", { id: "project", reason: "项目目录可访问" }),
          check("warn", { id: "git", category: "tools", reason: "没有 git", hint: "安装 git" }),
          check("block", { id: "runtime", category: "runtime", reason: "运行时缺失", hint: "先安装运行层" }),
        ],
      }))
      .mockResolvedValueOnce(preflight());
    setup(api);

    expect(screen.getByRole("button", { name: "开始运行" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "检查项目" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("项目目录"), { target: { value: PROJECT } });
    fireEvent.click(screen.getByRole("button", { name: "选择目录" }));
    await waitFor(() => expect(pickFolder).toHaveBeenCalledTimes(1));
    expect(screen.getByLabelText("项目目录")).toHaveValue(PROJECT);
    fireEvent.click(screen.getByRole("button", { name: "选择目录" }));
    await waitFor(() => expect(pickFolder).toHaveBeenCalledTimes(2));
    expect(screen.getByLabelText("项目目录")).toHaveValue(PROJECT);

    fireEvent.click(screen.getByRole("button", { name: "检查项目" }));
    await screen.findByText("暂时不能开始");
    expect(screen.getByText("通过")).toBeInTheDocument();
    expect(screen.getByText("注意")).toBeInTheDocument();
    expect(screen.getByText("阻塞")).toBeInTheDocument();
    expect(screen.getByText(/运行时缺失/)).toBeInTheDocument();
    expect(screen.getByText(/怎么处理：先安装运行层/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "开始运行" })).toBeDisabled();

    fireEvent.change(screen.getByLabelText("这次想做什么"), { target: { value: "做一件事" } });
    expect(screen.getByRole("button", { name: "开始运行" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "重新检查" }));
    await screen.findByText("检查通过，可以开始");
    expect(screen.getByRole("button", { name: "开始运行" })).toBeEnabled();
  });

  it("clears results on edits and ignores an old response that arrives after the project changed", async () => {
    const { api, preflight: probe } = makeApi();
    const first = deferred<PreflightResult>();
    probe
      .mockReturnValueOnce(first.promise)
      .mockResolvedValueOnce(preflight({ projectPath: "D:\\Project\\new" }));
    setup(api);
    const input = screen.getByLabelText("项目目录");
    fireEvent.change(input, { target: { value: "D:\\Project\\old" } });
    fireEvent.click(screen.getByRole("button", { name: "检查项目" }));
    await waitFor(() => expect(probe).toHaveBeenCalledWith("D:\\Project\\old"));
    fireEvent.change(input, { target: { value: "D:\\Project\\new" } });
    await act(async () => { first.resolve(preflight({ projectPath: "D:\\Project\\old" })); await first.promise; });
    expect(screen.queryByText("检查通过，可以开始")).not.toBeInTheDocument();
    expect(screen.queryByText("D:\\Project\\old")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "检查项目" }));
    expect(await screen.findByText("检查通过，可以开始")).toBeInTheDocument();
    expect(probe).toHaveBeenLastCalledWith("D:\\Project\\new");
  });

  it("reports a failed preflight and recovers with a retry of the same project", async () => {
    const { api, preflight: probe } = makeApi();
    probe
      .mockRejectedValueOnce(new Error("检查进程没响应"))
      .mockResolvedValueOnce(preflight());
    setup(api);
    fireEvent.change(screen.getByLabelText("项目目录"), { target: { value: PROJECT } });
    fireEvent.click(screen.getByRole("button", { name: "检查项目" }));
    expect(await screen.findByText("检查进程没响应")).toBeInTheDocument();
    expect(screen.queryByText("检查通过，可以开始")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "重试检查" }));
    expect(await screen.findByText("检查通过，可以开始")).toBeInTheDocument();
    expect(probe).toHaveBeenCalledTimes(2);
    expect(probe).toHaveBeenLastCalledWith(PROJECT);
  });

  it("enforces the idea requirement and the 32000-character limit", async () => {
    const { api, start } = makeApi();
    setup(api);
    await fillReady("   ");
    const button = screen.getByRole("button", { name: "开始运行" });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText("这次想做什么"), { target: { value: "a".repeat(32001) } });
    expect(screen.getByText(/已经超出 1 个字符/)).toBeInTheDocument();
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText("这次想做什么"), { target: { value: "b".repeat(32000) } });
    expect(screen.getByText(/32,000 \/ 32,000/)).toBeInTheDocument();
    expect(button).toBeEnabled();
    expect(start).not.toHaveBeenCalled();
  });

  it("traps Tab inside the confirmation, closes with Escape, and restores focus to the opener", async () => {
    const { api, start } = makeApi();
    setup(api);
    await fillReady("只用键盘确认");
    const opener = screen.getByRole("button", { name: "开始运行" });
    opener.focus();
    fireEvent.click(opener);
    const dialog = screen.getByRole("dialog", { name: "现在开始这次新的运行？" });
    expect(dialog).toHaveFocus();
    fireEvent.keyDown(dialog, { key: "Tab" });
    expect(within(dialog).getByRole("button", { name: "返回修改" })).toHaveFocus();
    fireEvent.keyDown(dialog, { key: "Tab" });
    expect(within(dialog).getByRole("button", { name: "确认开始" })).toHaveFocus();
    fireEvent.keyDown(dialog, { key: "Tab" });
    expect(within(dialog).getByRole("button", { name: "返回修改" })).toHaveFocus();
    fireEvent.keyDown(dialog, { key: "Tab", shiftKey: true });
    expect(within(dialog).getByRole("button", { name: "确认开始" })).toHaveFocus();
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
    expect(start).not.toHaveBeenCalled();
  });
});

describe("#102 confirmation, idempotent start and post-start truth", () => {
  it("confirms project and idea, cancels without a request and reuses the request key for an uncertain retry", async () => {
    const { api, start } = makeApi();
    api.supervisor = vi.fn(async () => snapshot(false, [supervision()]));
    const first = deferred<SupervisorStartResult>();
    const second = deferred<SupervisorStartResult>();
    start.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    const { navigate } = setup(api);
    await fillReady("只改界面，不改运行层");
    fireEvent.click(screen.getByRole("button", { name: "开始运行" }));
    let dialog = screen.getByRole("dialog", { name: "现在开始这次新的运行？" });
    expect(within(dialog).getByText(PROJECT)).toBeInTheDocument();
    expect(within(dialog).getByText("只改界面，不改运行层")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "返回修改" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(start).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "开始运行" }));
    dialog = screen.getByRole("dialog", { name: "现在开始这次新的运行？" });
    const confirm = within(dialog).getByRole("button", { name: "确认开始" });
    fireEvent.click(confirm);
    fireEvent.click(confirm);
    expect(start).toHaveBeenCalledTimes(1);
    const firstKey = start.mock.calls[0]?.[1];
    expect(firstKey).toMatch(/^[A-Za-z0-9._:-]{8,128}$/);
    expect(start.mock.calls[0]?.[0]).toEqual({ projectPath: PROJECT, idea: "只改界面，不改运行层" });

    await act(async () => { first.reject(new AppApiError("响应超时，结果不确定", 0, "TIMEOUT")); await first.promise.catch(() => undefined); });
    expect(await screen.findByText(/这次请求的结果还没确定/)).toBeInTheDocument();
    expect(localStorage.getItem(RECENT_PROJECTS_KEY)).toBeNull();
    expect(navigate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "重试本次启动" }));
    await waitFor(() => expect(start).toHaveBeenCalledTimes(2));
    expect(start.mock.calls[1]?.[1]).toBe(firstKey);

    await act(async () => { second.resolve({ supervision: supervision() }); await second.promise; });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.getByRole("heading", { name: "正在确认这次运行" })).toBeInTheDocument();
    expect(JSON.parse(localStorage.getItem(RECENT_PROJECTS_KEY) ?? "[]")[0]).toMatchObject({ path: PROJECT });
  });

  it("waits through pending records, then navigates exactly once only after confirmed attribution and a run id", async () => {
    const { api, start, supervisor } = makeApi();
    const accepted = deferred<SupervisorStartResult>();
    start.mockReturnValueOnce(accepted.promise);
    const pending = supervision();
    const confirmed = supervision({ attribution: "confirmed", processState: "alive", formalStatus: "running" });
    let current = pending;
    supervisor.mockImplementation(async () => snapshot(false, [current]));
    const { navigate, guard } = setup(api);
    await fillReady();
    expect(navigate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "开始运行" }));
    fireEvent.click(screen.getByRole("button", { name: "确认开始" }));
    await act(async () => { accepted.resolve({ supervision: pending }); await accepted.promise; });
    expect(await screen.findByRole("heading", { name: "正在确认这次运行" })).toBeInTheDocument();
    expect(screen.getByText("尚未生成")).toBeInTheDocument();
    expect(screen.getByText("pending")).toBeInTheDocument();
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 25)); });
    expect(navigate).not.toHaveBeenCalled();
    // Still dirty until the run owner is confirmed: a premature guard call would ask.
    expect(typeof guard()).toBe("function");

    current = confirmed;
    await waitFor(() => expect(navigate).toHaveBeenCalledWith(RUN_ID));
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
    expect(navigate).toHaveBeenCalledTimes(1);
    expect(guard()?.()).toBe(true);
  });

  it("does not treat a missing run id or a pending attribution as success", async () => {
    const { api, start, supervisor } = makeApi();
    const record = supervision({ attribution: "confirmed", runId: null, formalStatus: "running" });
    start.mockResolvedValue({ supervision: record });
    supervisor.mockResolvedValue(snapshot(false, [record]));
    const { navigate } = setup(api);
    await fillReady();
    fireEvent.click(screen.getByRole("button", { name: "开始运行" }));
    fireEvent.click(screen.getByRole("button", { name: "确认开始" }));
    expect(await screen.findByRole("heading", { name: "正在确认这次运行" })).toBeInTheDocument();
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
    expect(navigate).not.toHaveBeenCalled();
  });

  it("auto-retries a transient status failure, then completes after the supervisor confirms", async () => {
    const { api, start, supervisor } = makeApi();
    const confirmed = supervision({ attribution: "confirmed", processState: "alive", formalStatus: "running" });
    const accepted = deferred<SupervisorStartResult>();
    let fail = false;
    let retryArmed = false;
    const reachable = deferred<SupervisorSnapshot>();
    start.mockReturnValueOnce(accepted.promise);
    supervisor.mockImplementation(async () => {
      if (fail) { fail = false; retryArmed = true; throw new AppApiError("连接短暂中断", 0, "NETWORK"); }
      if (!retryArmed) return snapshot(false, [confirmed]);
      // Keep the retry response pending until this test has observed the error state.
      return reachable.promise;
    });
    const { navigate } = setup(api);
    await fillReady();
    fireEvent.click(screen.getByRole("button", { name: "开始运行" }));
    fireEvent.click(screen.getByRole("button", { name: "确认开始" }));
    fail = true;
    await act(async () => { accepted.resolve({ supervision: supervision() }); await accepted.promise; });
    expect(await screen.findByRole("heading", { name: "状态还没确认，正在重试" })).toBeInTheDocument();
    expect(screen.getByText(/连接短暂中断/)).toBeInTheDocument();
    expect(navigate).not.toHaveBeenCalled();
    reachable.resolve(snapshot(false, [confirmed]));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith(RUN_ID));
  });

  it("stops polling on an authentication failure and allows one manual requery", async () => {
    const { api, start, supervisor } = makeApi();
    const confirmed = supervision({ attribution: "confirmed", processState: "alive", formalStatus: "running" });
    let blocked = true;
    start.mockResolvedValue({ supervision: supervision() });
    supervisor.mockImplementation(async () => {
      if (blocked) throw new AppApiError("访问被挡住，请重新连接", 403, "FORBIDDEN");
      return snapshot(false, [confirmed]);
    });
    const { navigate } = setup(api);
    await fillReady();
    fireEvent.click(screen.getByRole("button", { name: "开始运行" }));
    fireEvent.click(screen.getByRole("button", { name: "确认开始" }));
    expect(await screen.findByRole("heading", { name: "读取运行状态时被挡住了" })).toBeInTheDocument();
    const calls = supervisor.mock.calls.length;
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 25)); });
    expect(supervisor.mock.calls.length).toBe(calls);
    expect(navigate).not.toHaveBeenCalled();
    blocked = false;
    fireEvent.click(screen.getByRole("button", { name: "重新查询" }));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith(RUN_ID));
  });

  it("stops truthfully on an unconfirmed launch and stops after three missing records", async () => {
    const first = makeApi();
    first.start.mockResolvedValue({ supervision: supervision({ attribution: "unconfirmed", attributionNote: "目录里已有另一个运行" }) });
    const unconfirmed = setup(first.api);
    await fillReady();
    fireEvent.click(screen.getByRole("button", { name: "开始运行" }));
    fireEvent.click(screen.getByRole("button", { name: "确认开始" }));
    expect(await screen.findByRole("heading", { name: "运行层没能确认这次启动的归属" })).toBeInTheDocument();
    expect(screen.getByText(/目录里已有另一个运行/)).toBeInTheDocument();
    const initialCalls = first.supervisor.mock.calls.length;
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
    expect(first.supervisor.mock.calls.length).toBe(initialCalls);
    expect(unconfirmed.navigate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "知道了，关闭提示" }));
    expect(screen.queryByRole("heading", { name: "运行层没能确认这次启动的归属" })).not.toBeInTheDocument();
    unconfirmed.unmount();

    const second = makeApi();
    second.start.mockResolvedValue({ supervision: supervision() });
    second.supervisor.mockResolvedValue(snapshot(false, []));
    const missing = setup(second.api);
    await fillReady();
    fireEvent.click(screen.getByRole("button", { name: "开始运行" }));
    fireEvent.click(screen.getByRole("button", { name: "确认开始" }));
    expect(await screen.findByRole("heading", { name: "暂时找不到这次启动的记录" })).toBeInTheDocument();
    expect(missing.navigate).not.toHaveBeenCalled();
    const calls = second.supervisor.mock.calls.length;
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 25)); });
    expect(second.supervisor.mock.calls.length).toBe(calls);
    expect(screen.getByRole("button", { name: "重新查询" })).toBeInTheDocument();
  });
});

describe("#102 capability-gated resume and leave protection", () => {
  it("hides every resume entry while the runtime lacks the capability, even when preflight lists runs", async () => {
    const { api, resume } = makeApi();
    const runs: ResumableRun[] = [{ runId: "run-resume-1", status: "paused", updatedAt: "2026-12-23T02:00:00.000Z" }];
    api.preflight = vi.fn(async () => preflight({ resumableRuns: runs }));
    setup(api);
    await fillReady();
    expect(screen.getByText(/当前运行层还没有提供「继续已有运行」的能力/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "继续运行" })).not.toBeInTheDocument();
    expect(screen.queryByText("run-resume-1")).not.toBeInTheDocument();
    expect(resume).not.toHaveBeenCalled();
  });

  it("lists resumable runs only after a ready check, confirms once, retries an uncertain failure and navigates", async () => {
    const { api, resume, supervisor } = makeApi();
    const runs: ResumableRun[] = [
      { runId: "run-resume-1", status: "paused", updatedAt: "2026-12-23T02:00:00.000Z" },
      { runId: "run-resume-2", status: "needs_human", updatedAt: "2026-12-23T01:00:00.000Z" },
    ];
    supervisor.mockResolvedValue(snapshot(true));
    api.preflight = vi.fn(async () => preflight({ resumableRuns: runs }));
    const first = deferred<ResumeExistingResult>();
    resume.mockReturnValueOnce(first.promise).mockResolvedValueOnce({ resumed: true, runId: "run-resume-1", adapter: "test", detail: "ok" });
    const { navigate } = setup(api);
    await screen.findByText(/先在上方检查一个项目/);
    expect(screen.queryByRole("button", { name: "继续运行" })).not.toBeInTheDocument();
    await fillReady();
    expect(await screen.findByText("run-resume-1")).toBeInTheDocument();
    expect(screen.getByText("run-resume-2")).toBeInTheDocument();
    const buttons = screen.getAllByRole("button", { name: "继续运行" });
    expect(buttons).toHaveLength(2);
    fireEvent.click(buttons[0]!);
    let dialog = screen.getByRole("dialog", { name: "继续这次已有的运行？" });
    expect(within(dialog).getByText("run-resume-1")).toBeInTheDocument();
    expect(within(dialog).getByText(PROJECT)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "先不继续" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(resume).not.toHaveBeenCalled();

    fireEvent.click(screen.getAllByRole("button", { name: "继续运行" })[0]!);
    dialog = screen.getByRole("dialog", { name: "继续这次已有的运行？" });
    const confirm = within(dialog).getByRole("button", { name: "确认继续" });
    fireEvent.click(confirm);
    fireEvent.click(confirm);
    expect(resume).toHaveBeenCalledTimes(1);
    expect(resume).toHaveBeenCalledWith("run-resume-1");
    await act(async () => { first.reject(new AppApiError("续跑响应超时", 0, "TIMEOUT")); await first.promise.catch(() => undefined); });
    expect(await screen.findByText(/结果还没确定/)).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(navigate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "重试继续运行" }));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith("run-resume-1"));
    expect(resume).toHaveBeenCalledTimes(2);
    expect(resume.mock.calls[1]?.[0]).toBe("run-resume-1");
  });

  it("shows an explicit empty state when no unfinished runs remain", async () => {
    const { api, supervisor } = makeApi();
    supervisor.mockResolvedValue(snapshot(true));
    setup(api);
    await fillReady();
    expect(await screen.findByText("这个项目目前没有可以继续的未完成运行。")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "继续运行" })).not.toBeInTheDocument();
  });

  it("guards dirty navigation and tab unload, then releases the guard after confirmed navigation", async () => {
    const { api, start, supervisor } = makeApi();
    start.mockResolvedValue({ supervision: supervision() });
    supervisor.mockResolvedValue(snapshot(false, [supervision({ attribution: "confirmed", processState: "alive", formalStatus: "running" })]));
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    const { guard, navigate, unmount } = setup(api);
    fireEvent.change(screen.getByLabelText("项目目录"), { target: { value: PROJECT } });
    expect(guard()).toEqual(expect.any(Function));
    expect(guard()?.()).toBe(false);
    expect(confirmSpy).toHaveBeenCalledWith(expect.stringContaining("未提交的输入"));
    const unload = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(unload);
    expect(unload.defaultPrevented).toBe(true);
    confirmSpy.mockReturnValue(true);
    expect(guard()?.()).toBe(true);
    fireEvent.change(screen.getByLabelText("项目目录"), { target: { value: PROJECT } });
    fireEvent.click(screen.getByRole("button", { name: "检查项目" }));
    await screen.findByText("检查通过，可以开始");
    fireEvent.change(screen.getByLabelText("这次想做什么"), { target: { value: "确认并继续" } });
    fireEvent.click(screen.getByRole("button", { name: "开始运行" }));
    fireEvent.click(screen.getByRole("button", { name: "确认开始" }));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith(RUN_ID));
    const cleaned = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(cleaned);
    expect(cleaned.defaultPrevented).toBe(false);
    expect(guard()?.()).toBe(true);
    unmount();
    expect(guard()).toBeNull();
  });
});

describe("#102 HTTP client contract", () => {
  it("sends preflight, idempotent start, supervisor and resume requests to their real routes", async () => {
    const replies = [
      { ok: true, data: READY },
      { ok: true, data: { supervision: supervision() } },
      { ok: true, data: snapshot(false) },
      { ok: true, data: { resumed: true, runId: "run old/1", adapter: "test", detail: "ok" } },
    ];
    const fetchMock = vi.fn(async (_input: string, _init?: RequestInit) => new Response(
      JSON.stringify(replies.shift()), { status: 200, headers: { "Content-Type": "application/json" } },
    ));
    vi.stubGlobal("fetch", fetchMock);
    const api = createStartApi();
    await api.preflight("D:\\Project\\demo");
    await api.start({ projectPath: PROJECT, idea: "hello" }, "start-key-0001");
    await api.supervisor();
    await api.resume("run old/1");
    expect(fetchMock).toHaveBeenCalledTimes(4);
    const calls = fetchMock.mock.calls as unknown as Array<[string, RequestInit]>;
    expect(calls[0]?.[0]).toBe("/api/preflight");
    expect(calls[0]?.[1]).toMatchObject({ method: "POST", credentials: "same-origin", body: JSON.stringify({ projectPath: "D:\\Project\\demo" }) });
    expect(calls[1]?.[0]).toBe("/api/supervisor/runs");
    expect(calls[1]?.[1]).toMatchObject({ method: "POST", body: JSON.stringify({ projectPath: PROJECT, idea: "hello" }) });
    expect((calls[1]?.[1].headers as Record<string, string>)["Idempotency-Key"]).toBe("start-key-0001");
    expect(calls[2]?.[0]).toBe("/api/supervisor");
    expect(calls[3]?.[0]).toBe("/api/supervisor/runs/run%20old%2F1/resume");
    expect(calls[3]?.[1].body).toBe("{}");
  });
});
