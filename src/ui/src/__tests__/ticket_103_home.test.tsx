/// <reference types="vite/client" />
/**
 * #103 workbench home: model boundaries, HTTP client parsing, manifest, and the
 * public home view driven only by an injected API fake.
 */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import HomeView, { type HomeViewProps } from "../modules/home/HomeView";
import { createHomeApi, HomeContractError, type HomeApi } from "../modules/home/api";
import { homeModule } from "../modules/home/manifest";
import {
  deriveEnvironmentSummary,
  describeRunTime,
  formatClock,
  formatDateTime,
  HOME_STALE_AFTER_MS,
  resolveNoticeActions,
  sortRuns,
  summarizeAttention,
} from "../modules/home/model";
import { workbenchModules } from "../modules";
import { createCapabilityContext, validateRegistry, type ModuleContext } from "../core/registry";
import type { RunDetail, RunSummary, RunsList } from "../../../shared/app-contract";
import type { EnvironmentCheck, EnvironmentSnapshot } from "../../../shared/environment-contract";
import type {
  ResumeExistingResult,
  RuntimeCapabilities,
  SupervisorNotice,
  SupervisorOperationResult,
  SupervisorSnapshot,
  SupervisionRecord,
} from "../../../shared/supervisor-contract";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const NOW = Date.parse("2026-12-23T04:00:00.000Z");

function run(runId: string, updatedAt: string | null, extra: Partial<RunSummary> = {}): RunSummary {
  return { runId, projectName: "SE", status: "running", createdAt: "2026-12-20T00:00:00.000Z", updatedAt, pending: false, ...extra };
}

function check(extra: Partial<EnvironmentCheck>): EnvironmentCheck {
  return {
    id: "python-runtime", label: "Python", group: "required", required: true, status: "ready",
    summary: "可用", detail: "", version: null, location: null, hint: null, checkedAt: "2026-12-23T03:55:00.000Z", ...extra,
  };
}

function environment(extra: Partial<EnvironmentSnapshot> = {}): EnvironmentSnapshot {
  return {
    state: "checked", readiness: "ready", checkedAt: "2026-12-23T03:55:00.000Z", startedAt: "2026-12-23T03:54:59.000Z",
    durationMs: 1000, checks: [check({})], ...extra,
  };
}

const CAPABILITIES: RuntimeCapabilities = {
  startNewRun: true, resumeExistingRun: true, submitControlledCommand: false, terminateProcessTree: true,
};

function record(extra: Partial<SupervisionRecord> = {}): SupervisionRecord {
  return {
    version: 1, supervisionId: "sup-1", projectPath: "D:\\Project\\SE", ideaSummary: "做一个记账应用",
    argsSummary: ["--run", "run-1"], pid: 4242,
    identity: { pid: 4242, createdAt: "2026-12-23T03:00:00.000Z", commandLine: "python -m se run", kind: "windows", processGroupId: null },
    startedAt: "2026-12-23T03:00:00.000Z", runId: "run-1", attribution: "confirmed", attributionNote: null,
    processState: "alive", exit: null, formalStatus: "running", formalUpdatedAt: "2026-12-23T03:30:00.000Z", lastError: null, ...extra,
  };
}

function notice(extra: Partial<SupervisorNotice> = {}): SupervisorNotice {
  return {
    kind: "prior_run_alive", supervisionId: "sup-1", projectPath: "D:\\Project\\SE", runId: "run-1", actionable: true,
    message: "上次的运行进程仍在运行，可以继续已有运行或停止它。", ...extra,
  };
}

function supervisor(extra: Partial<SupervisorSnapshot> = {}): SupervisorSnapshot {
  return {
    capabilities: CAPABILITIES,
    evidence: { adapter: "windows-job", probedAt: "2026-12-23T03:00:00.000Z", detail: "进程树控制可用" },
    records: [record()], notices: [notice()], ...extra,
  };
}

interface FakeApi extends HomeApi {
  runs: ReturnType<typeof vi.fn<HomeApi["runs"]>>;
  runsSource: ReturnType<typeof vi.fn<HomeApi["runsSource"]>>;
  selectRunsSource: ReturnType<typeof vi.fn<HomeApi["selectRunsSource"]>>;
  resetRunsSource: ReturnType<typeof vi.fn<HomeApi["resetRunsSource"]>>;
  environment: ReturnType<typeof vi.fn<HomeApi["environment"]>>;
  checkEnvironment: ReturnType<typeof vi.fn<HomeApi["checkEnvironment"]>>;
  supervisor: ReturnType<typeof vi.fn<HomeApi["supervisor"]>>;
  resume: ReturnType<typeof vi.fn<HomeApi["resume"]>>;
  stop: ReturnType<typeof vi.fn<HomeApi["stop"]>>;
}

function fakeApi(overrides: Partial<HomeApi> = {}): FakeApi {
  return {
    runs: vi.fn(async () => ({ runs: [run("run-1", "2026-12-23T03:30:00.000Z")] })),
    runsSource: vi.fn(async () => ({
      currentPath: "D:\\Project\\SE\\runs",
      defaultPath: "D:\\Project\\SE\\runs",
      isDefault: true,
      recentPaths: [],
      notice: null,
    })),
    selectRunsSource: vi.fn(async () => ({
      currentPath: "D:\\Project\\SE\\runs",
      defaultPath: "D:\\Project\\SE\\runs",
      isDefault: true,
      recentPaths: [],
      notice: null,
    })),
    resetRunsSource: vi.fn(async () => ({
      currentPath: "D:\\Project\\SE\\runs",
      defaultPath: "D:\\Project\\SE\\runs",
      isDefault: true,
      recentPaths: [],
      notice: null,
    })),
    runDetail: vi.fn(async () => { throw new Error("unused"); }),
    environment: vi.fn(async () => environment({ checkedAt: new Date().toISOString() })),
    checkEnvironment: vi.fn(async () => environment()),
    supervisor: vi.fn(async () => supervisor()),
    resume: vi.fn(async () => ({ resumed: true, runId: "run-1", adapter: "fake", detail: "继续执行中。" })),
    stop: vi.fn(async () => ({ supervision: record({ processState: "exited" }), confirmed: true })),
    ...overrides,
  } as unknown as FakeApi;
}

function context(): ModuleContext & { navigate: ReturnType<typeof vi.fn>; notify: ReturnType<typeof vi.fn> } {
  const navigate = vi.fn();
  const notify = vi.fn();
  return {
    capabilities: createCapabilityContext(["run:read", "settings:read"]),
    location: { moduleId: "app-home", viewId: "home" },
    navigate,
    notify,
  } as unknown as ModuleContext & { navigate: ReturnType<typeof vi.fn>; notify: ReturnType<typeof vi.fn> };
}

function renderHome(api: FakeApi) {
  const ctx = context();
  const props: HomeViewProps = { context: ctx, api };
  const view = render(<HomeView {...props} />);
  return { ...view, ctx };
}

describe("#103 home model", () => {
  it("sorts newest first, keeps ties stable, and pushes missing or invalid times to the end in original order", () => {
    const input = [
      run("missing-a", null), run("old", "2026-12-20T00:00:00Z"), run("bad", "not-a-date"),
      run("new", "2026-12-22T00:00:00Z"), run("tie-1", "2026-12-21T00:00:00Z"), run("tie-2", "2026-12-21T00:00:00+00:00"), run("missing-b", null),
    ];
    const snapshot = [...input];
    expect(sortRuns(input).map((item) => item.runId)).toEqual(["new", "tie-1", "tie-2", "old", "missing-a", "bad", "missing-b"]);
    expect(input).toEqual(snapshot);
  });

  it("describes missing, invalid and valid timestamps without inventing a time", () => {
    expect(describeRunTime(null)).toMatchObject({ kind: "missing" });
    expect(describeRunTime("garbage").kind).toBe("invalid");
    const valid = describeRunTime("2026-12-23T04:00:00Z");
    expect(valid).toEqual({ kind: "valid", text: formatDateTime("2026-12-23T04:00:00Z") });
    expect(formatDateTime("2026-12-23T04:00:00Z")).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/);
    expect(formatClock(NOW)).toMatch(/^\d{2}:\d{2}:\d{2}$/);
  });

  it("keeps unchecked and checking states distinct from a fresh ready result", () => {
    const unchecked = deriveEnvironmentSummary({ state: "unchecked", readiness: "unchecked", checkedAt: null, startedAt: null, durationMs: null, checks: [] }, NOW);
    expect(unchecked).toMatchObject({ freshness: "unchecked", blocked: 0, warnings: 0, unknowns: 0 });
    expect(unchecked.nextStep).not.toContain("就绪");
    const checking = deriveEnvironmentSummary(environment({ state: "checking", readiness: "unknown", checkedAt: null }), NOW);
    expect(checking.freshness).toBe("checking");
    const fresh = deriveEnvironmentSummary(environment(), NOW);
    expect(fresh).toMatchObject({ freshness: "fresh", readiness: "ready", blocked: 0, warnings: 0, staleReason: null });
    expect(fresh.nextStep).toContain("满足启动条件");
  });

  it("marks results stale once 30 minutes have elapsed, and when the completion time is missing or invalid", () => {
    const checkedAtMs = NOW - HOME_STALE_AFTER_MS;
    const boundary = deriveEnvironmentSummary(environment({ checkedAt: new Date(checkedAtMs).toISOString() }), NOW);
    expect(boundary.freshness).toBe("stale");
    expect(boundary.staleReason).toContain("超过 30 分钟");
    expect(boundary.nextStep).not.toContain("就绪");
    const almost = deriveEnvironmentSummary(environment({ checkedAt: new Date(checkedAtMs + 1).toISOString() }), NOW);
    expect(almost.freshness).toBe("fresh");
    const missing = deriveEnvironmentSummary(environment({ checkedAt: null }), NOW);
    expect(missing.freshness).toBe("stale");
    expect(missing.staleReason).toContain("缺少");
    const invalid = deriveEnvironmentSummary(environment({ checkedAt: "???" }), NOW);
    expect(invalid.freshness).toBe("stale");
    expect(invalid.staleReason).toContain("解析");
  });

  it("counts blocked, warnings and unknowns from the live check list", () => {
    const summary = deriveEnvironmentSummary(environment({
      readiness: "blocked",
      checks: [
        check({ id: "python-runtime", status: "fail" }),
        check({ id: "git", label: "Git", status: "warning" }),
        check({ id: "model-credential", label: "模型凭据", group: "credentials", status: "unknown" }),
        check({ id: "uv", label: "uv", status: "ready" }),
      ],
    }), NOW);
    expect(summary).toMatchObject({ freshness: "fresh", readiness: "blocked", blocked: 1, warnings: 1, unknowns: 1 });
    expect(summary.nextStep).not.toContain("就绪");
  });

  it("offers resume and stop only for actionable alive-run notices and respects runtime capabilities", () => {
    expect(resolveNoticeActions(notice(), CAPABILITIES)).toMatchObject({ showResume: true, showStop: true });
    expect(resolveNoticeActions(notice(), { ...CAPABILITIES, resumeExistingRun: false, terminateProcessTree: false })).toMatchObject({ showResume: false, showStop: false });
    expect(resolveNoticeActions(notice({ runId: null }), CAPABILITIES)).toMatchObject({ showResume: false, showStop: true });
    for (const kind of ["prior_run_interrupted", "ownership_unconfirmed"] as const) {
      expect(resolveNoticeActions(notice({ kind }), CAPABILITIES)).toMatchObject({ showResume: false, showStop: false });
    }
    expect(resolveNoticeActions(notice({ actionable: false }), CAPABILITIES)).toMatchObject({ showResume: false, showStop: false });
  });

  it("counts needs_human and authoritative pending runs as waiting and keeps only unmarked unknown runs uncertain", () => {
    const runs = [
      run("waiting", "2026-12-23T03:00:00Z", { status: "needs_human" }),
      run("pending-waiting", "2026-12-23T03:00:00Z", { status: "needs_human", pending: true }),
      run("pending-task", "2026-12-23T03:00:00Z", { status: "running", pending: true }),
      run("pending-unknown", "2026-12-23T03:00:00Z", { status: "unknown", pending: true }),
      run("unknown", "2026-12-23T03:00:00Z", { status: "unknown" }),
      run("running", "2026-12-23T03:00:00Z", { status: "running" }),
      run("paused", "2026-12-23T03:00:00Z", { status: "paused" }),
      run("failed", "2026-12-23T03:00:00Z", { status: "failed" }),
      run("completed", "2026-12-23T03:00:00Z", { status: "completed", pending: true }),
    ];
    const summary = summarizeAttention(runs);
    expect(summary.waiting.map((item) => item.runId)).toEqual(["waiting", "pending-waiting", "pending-task", "pending-unknown", "completed"]);
    expect(summary.uncertain.map((item) => item.runId)).toEqual(["unknown"]);
    expect(summarizeAttention([])).toEqual({ waiting: [], uncertain: [] });
  });
});

describe("#103 home HTTP client", () => {
  function jsonResponse(body: unknown, status = 200): Response {
    return new Response(JSON.stringify({ ok: true, data: body }), { status, headers: { "Content-Type": "application/json" } });
  }

  it("sends the expected routes and payloads and parses returned contracts", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/runs")) return jsonResponse({ runs: [run("run-1", "2026-12-23T03:30:00.000Z")] } satisfies RunsList);
      if (url.endsWith("/api/environment/check")) return jsonResponse(environment({ state: "checking", readiness: "unknown", checkedAt: null }));
      if (url.endsWith("/api/supervisor/processes/sup-1/stop")) return jsonResponse({ supervision: record(), confirmed: true } satisfies SupervisorOperationResult);
    if (url.endsWith("/api/supervisor/runs/run-1/resume")) return jsonResponse({ resumed: true, runId: "run-1", adapter: "fake", detail: "ok" } satisfies ResumeExistingResult);
      if (url.endsWith("/api/supervisor")) return jsonResponse(supervisor());
      if (url.endsWith("/api/environment")) return jsonResponse(environment());
      if (url.endsWith("/api/runs/run-1")) return jsonResponse({} as Partial<RunDetail>);
      return new Response(JSON.stringify({ ok: false, error: { code: "NOT_FOUND", message: "没有这个接口" } }), { status: 404, headers: { "Content-Type": "application/json" } });
    });
    vi.stubGlobal("fetch", fetchMock);
    const api = createHomeApi();
    const list = await api.runs();
    expect(list.runs[0]?.runId).toBe("run-1");
    await api.environment();
    expect((await api.checkEnvironment()).state).toBe("checking");
    expect((await api.supervisor())?.records[0]?.supervisionId).toBe("sup-1");
    expect((await api.resume("run-1")).resumed).toBe(true);
    expect((await api.stop("sup-1", false)).confirmed).toBe(true);
    const calls = fetchMock.mock.calls.map(([url, init]) => `${init?.method ?? "GET"} ${String(url).replace(/^https?:\/\/[^/]+/, "")}`);
    expect(calls).toEqual([
      "GET /api/runs", "GET /api/environment", "POST /api/environment/check", "GET /api/supervisor",
      "POST /api/supervisor/runs/run-1/resume", "POST /api/supervisor/processes/sup-1/stop",
    ]);
    const resumeInit = fetchMock.mock.calls[4]?.[1];
    expect(JSON.parse(String(resumeInit?.body))).toEqual({});
    const stopInit = fetchMock.mock.calls[5]?.[1];
    expect(JSON.parse(String(stopInit?.body))).toEqual({ force: false });
  });

  it("maps a missing supervisor endpoint to null and rejects malformed payloads", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ ok: false, error: { code: "NOT_FOUND", message: "没有这个接口" } }), { status: 404, headers: { "Content-Type": "application/json" } })));
    expect(await createHomeApi().supervisor()).toBeNull();
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ runs: "nope" })));
    await expect(createHomeApi().runs()).rejects.toBeInstanceOf(HomeContractError);
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ runs: [{ projectName: "SE", runId: "run-1", status: "mystery" }] })));
    await expect(createHomeApi().runs()).rejects.toBeInstanceOf(HomeContractError);
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ runs: [{ ...run("run-1", null), pending: "yes" }] })));
    await expect(createHomeApi().runs()).rejects.toBeInstanceOf(HomeContractError);
  });
});

describe("#103 home manifest and registry", () => {
  it("registers the home view, navigation and command as an always-available app entry", () => {
    expect(homeModule).toMatchObject({ id: "app-home", scope: "app", requires: [], nav: { viewId: "home", group: "library" } });
    const result = validateRegistry({ modules: workbenchModules, capabilities: createCapabilityContext(["run:read", "settings:read"]).active });
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.registry.modules.some((item) => item.id === "app-home")).toBe(true);
    const minimal = validateRegistry({ modules: workbenchModules, capabilities: ["settings:read"] });
    expect(minimal.ok).toBe(true);
    const navigate = vi.fn();
    homeModule.commands?.[0]?.run({ navigate } as never);
    expect(navigate).toHaveBeenCalledWith({ moduleId: "app-home", viewId: "home" });
  });
});

describe("#103 home view", () => {
  it("renders sorted run records and navigates to existing run detail and new-run entry points", async () => {
    const api = fakeApi({
      runs: vi.fn(async () => ({
        runs: [
          run("run-old", "2026-12-21T00:00:00Z", { status: "completed" }), run("run-new", "2026-12-23T03:30:00Z", { status: "running" }),
          run("run-none", null, { status: "unknown" }), run("run-bad", "???", { status: "failed" }),
        ],
      })),
    });
    const { ctx } = renderHome(api);
    const section = await screen.findByTestId("home-runs");
    const rows = await within(section).findAllByTestId("home-run-row");
    expect(rows.map((row) => row.getAttribute("data-run-id"))).toEqual(["run-new", "run-old", "run-none", "run-bad"]);
    expect(rows[2]?.querySelector('[data-testid="home-run-time"]')).toHaveAttribute("data-time-kind", "missing");
    expect(rows[3]?.querySelector('[data-testid="home-run-time"]')).toHaveAttribute("data-time-kind", "invalid");
    fireEvent.click(within(rows[0] as HTMLElement).getByRole("button", { name: "查看详情" }));
    expect(ctx.navigate).toHaveBeenCalledWith({ moduleId: "run-overview", viewId: "run-overview.overview", runId: "run-new" });
  });

  it("shows an honest empty state and a retryable error for runs", async () => {
    const empty = fakeApi({ runs: vi.fn(async () => ({ runs: [] })) });
    const first = renderHome(empty);
    expect(await screen.findByText("还没有运行记录")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "前往新建运行" }));
    expect(first.ctx.navigate).toHaveBeenCalledWith({ moduleId: "app-start", viewId: "new" });
    first.unmount();

    const failing = fakeApi({ runs: vi.fn().mockRejectedValueOnce(new Error("服务暂时离线")).mockResolvedValueOnce({ runs: [run("run-1", "2026-12-23T03:30:00Z")] }) });
    renderHome(failing);
    const error = await screen.findByTestId("home-runs-error");
    expect(error).toHaveTextContent("服务暂时离线");
    fireEvent.click(within(error).getByRole("button", { name: "重试" }));
    expect(await within(screen.getByTestId("home-runs")).findByText("run-1")).toBeInTheDocument();
  });

  it("never presents a stale checked result as ready and re-checks through polling until settled", async () => {
    const stale = environment({ checkedAt: new Date(Date.now() - HOME_STALE_AFTER_MS - 60_000).toISOString() });
    const checking: EnvironmentSnapshot = { state: "checking", readiness: "unknown", checkedAt: null, startedAt: null, durationMs: null, checks: [] };
    const ready = environment({ checkedAt: new Date().toISOString() });
    const api = fakeApi({
      environment: vi.fn(async () => stale),
      checkEnvironment: vi.fn(async () => checking),
    });
    renderHome(api);
    const env = await screen.findByTestId("home-environment");
    expect(await within(env).findByTestId("home-env-stale")).toBeInTheDocument();
    expect(within(env).getByTestId("home-env-freshness")).toHaveAttribute("data-tone", "warning");
    expect(within(env).queryByTestId("home-env-readiness")).toBeNull();
    expect(env.textContent).not.toMatch(/环境就绪/);
    api.environment.mockImplementation(async () => {
      if (api.checkEnvironment.mock.calls.length === 0) return stale;
      return api.environment.mock.calls.length > 2 ? ready : checking;
    });
    fireEvent.click(within(env).getByRole("button", { name: "检查环境" }));
    await waitFor(() => expect(env.querySelector('[data-testid="home-env-freshness"]')).toHaveAttribute("data-freshness", "fresh"), { timeout: 4000 });
    expect(within(env).queryByTestId("home-env-stale")).toBeNull();
    expect(within(env).getByTestId("home-env-readiness")).toBeInTheDocument();
    expect(api.checkEnvironment).toHaveBeenCalledTimes(1);
    expect(api.environment.mock.calls.length).toBeGreaterThanOrEqual(3);
  });

  it("keeps the old environment result when the check request fails and reports the error", async () => {
    const api = fakeApi({ checkEnvironment: vi.fn(async () => { throw new Error("端口被占用"); }) });
    renderHome(api);
    const env = await screen.findByTestId("home-environment");
    await within(env).findByTestId("home-env-readiness");
    fireEvent.click(within(env).getByRole("button", { name: "检查环境" }));
    expect(await within(env).findByTestId("home-env-error")).toHaveTextContent("端口被占用");
    expect(within(env).getByTestId("home-env-readiness")).toBeInTheDocument();
    expect(api.environment).toHaveBeenCalledTimes(1);
  });

  it("renders supervisor notices read-only when no action applies", async () => {
    const api = fakeApi({
      supervisor: vi.fn(async () => supervisor({
        capabilities: { ...CAPABILITIES, resumeExistingRun: false, terminateProcessTree: false },
        notices: [notice(), notice({ kind: "ownership_unconfirmed", supervisionId: "sup-2", runId: null, actionable: false, message: "无法确认这个进程属于本工作台。" })],
      })),
    });
    renderHome(api);
    const section = await screen.findByTestId("home-supervisor");
    const notices = await within(section).findAllByTestId("home-notice");
    expect(notices).toHaveLength(2);
    expect(notices[0]).toHaveAttribute("data-kind", "prior_run_alive");
    expect(notices[1]).toHaveAttribute("data-kind", "ownership_unconfirmed");
    expect(within(section).queryByRole("button", { name: "继续运行" })).toBeNull();
    expect(within(section).queryByRole("button", { name: "停止进程" })).toBeNull();
    expect(within(notices[0] as HTMLElement).getByRole("button", { name: "查看运行" })).toBeInTheDocument();
    expect(within(notices[1] as HTMLElement).queryByRole("button", { name: "查看运行" })).toBeNull();
    expect(within(section).getByText(/继续已有运行：未开放/)).toBeInTheDocument();
    expect(api.resume).not.toHaveBeenCalled();
    expect(api.stop).not.toHaveBeenCalled();
  });

  it("resumes an alive run through the confirmed entry, then refreshes supervisor and runs", async () => {
    const api = fakeApi();
    renderHome(api);
    const section = await screen.findByTestId("home-supervisor");
    fireEvent.click(await within(section).findByRole("button", { name: "继续运行" }));
    await waitFor(() => expect(within(section).getByTestId("home-action-message")).toHaveTextContent("已继续运行 run-1"));
    expect(api.resume).toHaveBeenCalledWith("run-1");
    expect(api.runs.mock.calls.length).toBeGreaterThanOrEqual(2);
    expect(api.supervisor.mock.calls.length).toBeGreaterThanOrEqual(2);
    expect(api.stop).not.toHaveBeenCalled();
  });

  it("reports a failed resume without claiming the run continued", async () => {
    const api = fakeApi({ resume: vi.fn(async () => { throw new Error("运行进程已经退出"); }) });
    renderHome(api);
    const section = await screen.findByTestId("home-supervisor");
    fireEvent.click(await within(section).findByRole("button", { name: "继续运行" }));
    const message = await within(section).findByTestId("home-action-message");
    expect(message).toHaveTextContent("继续运行没有成功");
    expect(message).toHaveTextContent("运行进程已经退出");
    expect(message.textContent).not.toContain("已继续运行");
  });

  it("asks for a non-forced stop and distinguishes confirmed exit from a merely dispatched stop request", async () => {
    const api = fakeApi();
    renderHome(api);
    let section = await screen.findByTestId("home-supervisor");
    fireEvent.click(await within(section).findByRole("button", { name: "停止进程" }));
    await waitFor(() => expect(within(section).getByTestId("home-action-message")).toHaveTextContent("确认它已退出"));
    expect(api.stop).toHaveBeenCalledWith("sup-1", false);

    api.stop.mockResolvedValueOnce({ supervision: record({ processState: "stopping" }), confirmed: false });
    fireEvent.click(within(section).getByRole("button", { name: "停止进程" }));
    await waitFor(() => expect(within(section).getByTestId("home-action-message")).toHaveTextContent("还没有确认它已退出"));
    expect(within(section).getByTestId("home-action-message").textContent).not.toContain("已停止进程");
  });

  it("shows a failed stop truthfully and disables both actions while one is in flight", async () => {
    let rejectStop: (reason?: unknown) => void = () => undefined;
    const api = fakeApi({ stop: vi.fn(() => new Promise<SupervisorOperationResult>((_, reject) => { rejectStop = reject; })) });
    renderHome(api);
    const section = await screen.findByTestId("home-supervisor");
    const stopButton = await within(section).findByRole("button", { name: "停止进程" });
    const resumeButton = within(section).getByRole("button", { name: "继续运行" });
    fireEvent.click(stopButton);
    expect(resumeButton).toBeDisabled();
    expect(stopButton).toBeDisabled();
    await act(async () => { rejectStop(new Error("进程拒绝退出")); });
    const message = await within(section).findByTestId("home-action-message");
    expect(message).toHaveTextContent("停止进程没有成功");
    expect(message).toHaveTextContent("进程拒绝退出");
    expect(within(section).getByRole("button", { name: "继续运行" })).not.toBeDisabled();
  });

  it("shows an empty supervisor explanation when monitoring is not connected", async () => {
    const api = fakeApi({ supervisor: vi.fn(async () => null) });
    renderHome(api);
    expect(await screen.findByTestId("home-supervisor-empty")).toHaveTextContent("当前没有接入后台进程监控");
    expect(screen.queryByTestId("home-notice")).toBeNull();
  });

  it("starts a new run from the primary action and explains a fresh blocked environment next to it", async () => {
    const api = fakeApi({
      environment: vi.fn(async () => environment({
        checkedAt: new Date().toISOString(),
        readiness: "blocked",
        checks: [check({ id: "python-runtime", status: "fail" }), check({ id: "git", label: "Git", status: "ready" })],
      })),
    });
    const { ctx } = renderHome(api);
    const note = await screen.findByTestId("home-new-run-note");
    expect(note).toHaveTextContent("环境有 1 项阻断");
    const env = await screen.findByTestId("home-environment");
    expect(within(env).getByTestId("home-env-freshness")).toHaveAttribute("data-tone", "danger");
    expect(within(env).getByTestId("home-env-readiness")).toHaveAttribute("data-tone", "danger");
    expect(within(env).getByTestId("home-env-readiness")).toHaveTextContent("被阻断");
    expect(within(env).getByTestId("home-env-stats")).toHaveTextContent("阻断项 1 · 提醒 0 · 待确认 0");
    const link = within(note).getByRole("link", { name: "查看检查入口" });
    expect(link).toHaveAttribute("href", "#home-environment");
    expect(document.getElementById("home-environment")).not.toBeNull();
    expect(note.textContent).not.toContain("可开始");
    fireEvent.click(screen.getByTestId("home-new-run"));
    expect(ctx.navigate).toHaveBeenCalledWith({ moduleId: "app-start", viewId: "new" });
  });

  it("tells the user beside the primary action that a stale environment is unconfirmed", async () => {
    const api = fakeApi({
      environment: vi.fn(async () => environment({ checkedAt: new Date(Date.now() - HOME_STALE_AFTER_MS - 60_000).toISOString() })),
    });
    const { ctx } = renderHome(api);
    const note = await screen.findByTestId("home-new-run-note");
    expect(note).toHaveTextContent("环境结果已过时");
    expect(note).not.toHaveTextContent("阻断");
    expect(within(note).getByRole("link", { name: "去检查环境" })).toHaveAttribute("href", "#home-environment");
    fireEvent.click(within(note).getByRole("link", { name: "去检查环境" }));
    expect(screen.getByTestId("home-new-run")).not.toBeDisabled();
    fireEvent.click(screen.getByTestId("home-new-run"));
    expect(ctx.navigate).toHaveBeenCalledWith({ moduleId: "app-start", viewId: "new" });
  });

  it("shows an unchecked environment as not yet checked with no readiness badge and a real check entry", async () => {
    const api = fakeApi({
      environment: vi.fn(async () => ({
        state: "unchecked", readiness: "unchecked", checkedAt: null, startedAt: null, durationMs: null, checks: [],
      } satisfies EnvironmentSnapshot)),
    });
    renderHome(api);
    const env = await screen.findByTestId("home-environment");
    const freshness = await within(env).findByTestId("home-env-freshness");
    expect(freshness).toHaveAttribute("data-freshness", "unchecked");
    expect(freshness).toHaveAttribute("data-tone", "neutral");
    expect(freshness).toHaveTextContent("尚未检查");
    expect(within(env).queryByTestId("home-env-readiness")).toBeNull();
    expect(within(env).getByTestId("home-env-next-step")).toHaveTextContent("还没有检查过环境");
    expect(within(env).getByRole("button", { name: "检查环境" })).not.toBeDisabled();
    expect(screen.queryByTestId("home-new-run-note")).toBeNull();
  });

  it("summarizes needs_human and pending runs as waiting and routes to run detail for both waiting and unknown rows", async () => {
    const api = fakeApi({
      runs: vi.fn(async () => ({
        runs: [
          run("run-waiting", "2026-12-23T03:30:00Z", { status: "needs_human" }),
          run("run-pending", "2026-12-23T03:20:00Z", { status: "needs_human", pending: true }),
          run("run-task", "2026-12-23T03:15:00Z", { status: "running", pending: true }),
          run("run-unknown", "2026-12-23T03:10:00Z", { status: "unknown" }),
          run("run-done", "2026-12-23T03:00:00Z", { status: "completed" }),
        ],
      })),
    });
    const { ctx } = renderHome(api);
    const section = await screen.findByTestId("home-attention");
    const count = await within(section).findByTestId("home-attention-count");
    expect(count).toHaveTextContent("3 项待处理 · 1 项待确认");
    const confirmed = Array.from(section.querySelectorAll<HTMLElement>('[data-testid="home-attention-row"]:not([data-uncertain])'));
    expect(confirmed.map((row) => row.getAttribute("data-run-id"))).toEqual(["run-waiting", "run-pending", "run-task"]);
    expect(within(section).getByTestId("home-attention-uncertain")).toHaveTextContent("状态待确认");
    const uncertain = Array.from(section.querySelectorAll<HTMLElement>('[data-testid="home-attention-row"][data-uncertain="true"]'));
    expect(uncertain.map((row) => row.getAttribute("data-run-id"))).toEqual(["run-unknown"]);
    expect(section.textContent).not.toContain("run-done");
    // A pending task inside a running run gets one explicit waiting badge, not a "to be confirmed" badge.
    expect(within(confirmed[2] as HTMLElement).getAllByText("等待人工处理").length).toBeGreaterThanOrEqual(1);
    // The formal needs_human row already carries its status badge, so the waiting badge is not duplicated.
    expect(within(confirmed[1] as HTMLElement).getAllByText("等待人工处理")).toHaveLength(1);
    fireEvent.click(within(confirmed[0] as HTMLElement).getByRole("button", { name: "进入运行查看" }));
    expect(ctx.navigate).toHaveBeenLastCalledWith({ moduleId: "run-overview", viewId: "run-overview.overview", runId: "run-waiting" });
    fireEvent.click(within(confirmed[2] as HTMLElement).getByRole("button", { name: "进入运行查看" }));
    expect(ctx.navigate).toHaveBeenLastCalledWith({ moduleId: "run-overview", viewId: "run-overview.overview", runId: "run-task" });
    fireEvent.click(within(uncertain[0] as HTMLElement).getByRole("button", { name: "进入运行查看" }));
    expect(ctx.navigate).toHaveBeenLastCalledWith({ moduleId: "run-overview", viewId: "run-overview.overview", runId: "run-unknown" });
  });

  it("does not claim zero items while runs are loading, unavailable, or genuinely empty", async () => {
    let resolveRuns: (value: RunsList) => void = () => undefined;
    const pending = new Promise<RunsList>((resolve) => { resolveRuns = resolve; });
    const loading = fakeApi({ runs: vi.fn(() => pending) });
    const first = renderHome(loading);
    const loadingSection = screen.getByTestId("home-attention");
    expect(within(loadingSection).getByText(/正在汇总需要你处理的事项/)).toBeInTheDocument();
    expect(within(loadingSection).queryByTestId("home-attention-count")).toBeNull();
    expect(loadingSection.textContent).not.toMatch(/0 项待处理/);
    await act(async () => { resolveRuns({ runs: [] }); });
    expect(await within(loadingSection).findByTestId("home-attention-none")).toHaveTextContent("还没有运行记录");
    expect(within(loadingSection).getByTestId("home-attention-count")).toHaveTextContent("0 项待处理");
    first.unmount();

    const failing = fakeApi({ runs: vi.fn(async () => { throw new Error("离线"); }) });
    renderHome(failing);
    const errorSection = await screen.findByTestId("home-attention");
    expect(await within(errorSection).findByTestId("home-attention-unknown")).toHaveTextContent("运行记录没有取回");
    expect(within(errorSection).queryByTestId("home-attention-count")).toBeNull();
    expect(errorSection.textContent).not.toMatch(/0 项待处理/);
    expect(within(errorSection).queryByTestId("home-attention-none")).toBeNull();
  });

  it("closes a notice only for this page session while keeping the process records and showing it again on a fresh mount", async () => {
    const api = fakeApi();
    const first = renderHome(api);
    const section = await screen.findByTestId("home-supervisor");
    const noticeRow = await within(section).findByTestId("home-notice");
    fireEvent.click(within(noticeRow).getByRole("button", { name: "查看运行" }));
    expect(first.ctx.navigate).toHaveBeenLastCalledWith({ moduleId: "run-overview", viewId: "run-overview.overview", runId: "run-1" });

    fireEvent.click(within(noticeRow).getByRole("button", { name: "关闭提示" }));
    expect(within(section).queryByTestId("home-notice")).toBeNull();
    expect(within(section).getAllByTestId("home-process-row")).toHaveLength(1);
    expect(api.stop).not.toHaveBeenCalled();
    expect(api.resume).not.toHaveBeenCalled();
    const callsBefore = api.supervisor.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: /刷新/ }));
    await waitFor(() => expect(api.supervisor.mock.calls.length).toBeGreaterThan(callsBefore));
    await waitFor(() => expect(within(section).getByTestId("home-capabilities")).toBeInTheDocument());
    expect(within(section).queryByTestId("home-notice")).toBeNull();
    expect(within(section).getAllByTestId("home-process-row")).toHaveLength(1);
    first.unmount();

    renderHome(api);
    const secondSection = await screen.findByTestId("home-supervisor");
    expect(await within(secondSection).findByTestId("home-notice")).toBeInTheDocument();
  });
});
