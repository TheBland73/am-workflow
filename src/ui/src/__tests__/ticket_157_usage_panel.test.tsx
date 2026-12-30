/**
 * #157 usage side-ledger panel: read-only, shape-guarded, and isolated to its
 * own tab in the current capability-gated run workbench.
 */
import * as fs from "node:fs";
import * as path from "node:path";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createAppService } from "../../server/app-service.ts";
import { RunCapabilityHost } from "../workbench/RunCapabilityHost";
import { workbenchRunModules } from "../modules";
import { interventionsModule } from "../modules/interventions";
import { costLabel } from "../modules/usage/model";
import { UsageBoundary } from "../modules/usage/UsageView";
import { createStage4Run } from "../test-utils/stage4Fixture";
import type { RunDir } from "../test-utils/harness";

const cleanups: Array<() => void | Promise<void>> = [];
const RUN_NAV_LABELS = ["运行概览", "待处理", "评价档案", "流程", "证据", "用量与成本"] as const;

afterEach(async () => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
  for (const close of cleanups.splice(0).reverse()) await close();
});

interface BucketFixture {
  records: number;
  reported: number;
  unavailable: number;
  tokens: { input: number; output: number; cache_read: number; cache_write: number; total: number };
  cost_usd: number | null;
  cost_known_records: number;
  cost_complete: boolean;
  requests: number;
  requests_known_records: number;
  tool_calls: { total: number; errors: number; by_name: Record<string, number> };
  tool_calls_known_records: number;
  duration_ms: number;
}

function zeroTokens(): BucketFixture["tokens"] {
  return { input: 0, output: 0, cache_read: 0, cache_write: 0, total: 0 };
}

function makeBucket(overrides: Partial<BucketFixture> = {}): BucketFixture {
  return {
    records: 1,
    reported: 1,
    unavailable: 0,
    tokens: { input: 1100, output: 2200, cache_read: 3300, cache_write: 4100, total: 10700 },
    cost_usd: 0.123456,
    cost_known_records: 1,
    cost_complete: true,
    requests: 12,
    requests_known_records: 1,
    tool_calls: { total: 14, errors: 2, by_name: { bash: 6, read: 8 } },
    tool_calls_known_records: 1,
    duration_ms: 9876,
    ...overrides,
  };
}

function validSummary(runId: string) {
  const bucket = makeBucket();
  return {
    schema_version: "usage-summary/1",
    run_id: runId,
    generated_at: "2026-12-18T00:00:00Z",
    records: 1,
    reported_records: 1,
    unavailable_records: 0,
    totals: bucket,
    by_executor: { cli: makeBucket() },
    by_harness: { pi: makeBucket() },
    by_model: { deepseek: makeBucket() },
    by_ticket: [{
      ticket: "T7.1-ui",
      task_id: "T7.1",
      attempt: 1,
      node: "N_ui",
      kind: "coding",
      role: "coder",
      executor: "cli",
      harness: "pi",
      reporter: "pi",
      status: "reported",
      model: "deepseek",
      tokens: bucket.tokens,
      cost_usd: 0.123456,
      cost_source: "reported",
      requests: 12,
      tool_calls: 14,
      tool_call_errors: 2,
      duration_ms: 9876,
      error_code: null,
      recorded_at: "2026-12-18T00:00:00Z",
    }],
    degraded: [],
    retention: { days: 30, expires_at: "2027-01-17T00:00:00Z" },
  };
}

type UsageIntercept = (url: URL) => Response | Error | undefined;

async function openServer(run: RunDir, interceptUsage?: UsageIntercept): Promise<string[]> {
  const service = createAppService({
    appInfo: { name: "usage-test", version: "0.0.0", platform: "win32" },
    runsDir: run.runsDir,
    assetsDir: path.join(run.runsDir, "dist"),
    secureCookies: false,
  });
  const server = await service.start();
  cleanups.push(() => service.close());
  const base = server.origin;
  const realFetch = globalThis.fetch.bind(globalThis);
  const boot = await realFetch(server.bootstrapUrl, { redirect: "manual" });
  const cookie = boot.headers.get("set-cookie")?.split(";")[0];
  if (cookie === undefined) throw new Error("local app service did not issue a session cookie");
  await boot.text();
  const calls: string[] = [];
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), base);
    calls.push(url.pathname);
    if (url.pathname === `/api/runs/${run.runId}/data/usage.json`) {
      const intercepted = interceptUsage?.(url);
      if (intercepted instanceof Error) return Promise.reject(intercepted);
      if (intercepted !== undefined) return Promise.resolve(intercepted);
    }
    const { signal: _signal, ...requestInit } = init ?? {};
    const headers = new Headers(requestInit.headers);
    headers.set("Cookie", cookie);
    return realFetch(url, { ...requestInit, headers });
  });
  return calls;
}

function setupRun(): RunDir {
  const run = createStage4Run("se-usage-ui-");
  cleanups.push(run.cleanup);
  return run;
}

function renderWorkbench(runId: string): void {
  window.history.replaceState(null, "", `/runs/${runId}?tab=usage`);
  render(
    <RunCapabilityHost
      runId={runId}
      modules={[...workbenchRunModules, interventionsModule]}
      initialTheme="light"
    />,
  );
}

function navButtons(): HTMLElement[] {
  const navigation = screen.getByRole("navigation", { name: "运行内导航" });
  return within(navigation).getAllByRole("button");
}

function runTab(label: string): HTMLElement {
  return within(screen.getByRole("navigation", { name: "运行内导航" })).getByRole("button", { name: label });
}

async function usagePanel(): Promise<HTMLElement> {
  const heading = await screen.findByRole("heading", { level: 1, name: "用量与成本" });
  await waitFor(() => expect(document.querySelector('.us-page > [role="status"].us-panel:not(.us-panel--missing)')).toBeNull());
  const panel = heading.closest(".us-page");
  if (!(panel instanceof HTMLElement)) throw new Error("usage panel root was not rendered");
  return panel;
}

describe("cost label semantics", () => {
  it("keeps unreported distinct from a reported zero and flags incomplete totals", () => {
    expect(costLabel(null, true)).toBe("未上报");
    expect(costLabel(null, false)).toBe("未上报（不完整）");
    expect(costLabel(0, true)).toBe("USD 0.000000");
    expect(costLabel(0, false)).toBe("USD 0.000000（不完整）");
    expect(costLabel(0.123456, true)).toBe("USD 0.123456");
  });
});

describe("usage panel in the real run workbench", () => {
  it("renders a whitelisted usage.json read-only through the session-gated page service and keeps every run tab", async () => {
    const run = setupRun();
    fs.writeFileSync(path.join(run.runDir, "usage.json"), JSON.stringify(validSummary(run.runId)), "utf8");
    const calls = await openServer(run);
    renderWorkbench(run.runId);

    await waitFor(() => expect(navButtons().map((button) => button.textContent)).toEqual([...RUN_NAV_LABELS]));
    const panel = await usagePanel();
    expect(within(panel).getByRole("heading", { level: 1, name: "用量与成本" })).toBeInTheDocument();
    expect(runTab("用量与成本")).toHaveAttribute("aria-current", "page");

    const tokensCard = within(panel).getByRole("article", { name: "token 汇总" });
    expect(tokensCard).toHaveTextContent("Token 用量");
    expect(tokensCard).toHaveTextContent("10700");
    expect(tokensCard).toHaveTextContent("input1100");
    expect(tokensCard).toHaveTextContent("output2200");
    expect(tokensCard).toHaveTextContent("cache_read3300");
    expect(tokensCard).toHaveTextContent("cache_write4100");

    const costCard = within(panel).getByRole("article", { name: "成本" });
    expect(costCard).toHaveTextContent("USD 0.123456");
    expect(costCard).toHaveTextContent("cost_complete: true");
    expect(costCard).toHaveTextContent("仅展示执行器上报值，不估算");

    const requestsCard = within(panel).getByRole("article", { name: "请求与工具" });
    expect(requestsCard).toHaveTextContent("requests12");
    expect(requestsCard).toHaveTextContent("tool_calls14");
    expect(requestsCard).toHaveTextContent("tool_errors2");
    expect(requestsCard).toHaveTextContent("duration_ms9876");

    const strip = panel.querySelector(".us-strip");
    expect(strip).not.toBeNull();
    expect(strip).toHaveTextContent("records 1");
    expect(strip).toHaveTextContent("reported 1");
    expect(strip).toHaveTextContent("unavailable 0");
    expect(strip).toHaveTextContent("retention 30 天");
    expect(strip).toHaveTextContent("expires_at 2027-01-17T00:00:00Z");

    const degradedSection = within(panel).getByRole("heading", { level: 2, name: /degraded/ }).closest("section") as HTMLElement;
    expect(within(degradedSection).getByText("无降级记录")).toBeInTheDocument();

    const executorSection = within(panel).getByRole("heading", { level: 2, name: "by_executor" }).closest("section") as HTMLElement;
    const executorRow = within(executorSection).getByRole("cell", { name: "cli" }).closest("tr") as HTMLElement;
    expect(executorRow).toHaveTextContent("USD 0.123456");
    expect(executorRow).toHaveTextContent("14（errors 2）");
    expect(executorRow).toHaveTextContent("9876");

    const ticketSection = within(panel).getByRole("heading", { level: 2, name: "by_ticket" }).closest("section") as HTMLElement;
    const ticketRow = within(ticketSection).getByRole("cell", { name: "T7.1-ui" }).closest("tr") as HTMLElement;
    expect(ticketRow).toHaveTextContent("coder");
    expect(ticketRow).toHaveTextContent("reported");
    expect(ticketRow).toHaveTextContent("USD 0.123456");
    expect(ticketRow).toHaveTextContent("9876");

    // Read-only panel: no write controls, and only the whitelisted envelope route is requested.
    expect(within(panel).queryByRole("button")).toBeNull();
    expect(within(panel).queryByRole("textbox")).toBeNull();
    expect(panel.querySelector("form, input, textarea, select, button")).toBeNull();
    const usageCalls = calls.filter((pathname) => pathname.includes("/usage"));
    expect(usageCalls).toEqual([`/api/runs/${run.runId}/data/usage.json`]);
    expect(calls.some((pathname) => pathname.endsWith("/data/usage.jsonl"))).toBe(false);
    expect(calls).not.toContain("/data/usage.json");

    // The relocated overview page still works after leaving the usage panel.
    fireEvent.click(runTab("运行概览"));
    await waitFor(() => expect(runTab("运行概览")).toHaveAttribute("aria-current", "page"));
    await waitFor(() => expect(document.querySelector(".us-page")).toBeNull());
    expect(runTab("用量与成本")).not.toHaveAttribute("aria-current");
  });

  it("treats HTTP 404 for a missing usage.json as an explicit empty state and keeps it on retry", async () => {
    const run = setupRun();
    const calls = await openServer(run);
    renderWorkbench(run.runId);

    let panel = await usagePanel();
    expect(within(panel).getByText("无 usage 记录")).toBeInTheDocument();
    expect(within(panel).getByText(/不影响 run 状态与判定/)).toBeInTheDocument();
    expect(within(panel).queryByRole("alert")).toBeNull();
    expect(calls.filter((pathname) => pathname.endsWith("/data/usage.json"))).toEqual([`/api/runs/${run.runId}/data/usage.json`]);

    fireEvent.click(runTab("运行概览"));
    await waitFor(() => expect(document.querySelector(".us-page")).toBeNull());
    fireEvent.click(runTab("用量与成本"));
    panel = await usagePanel();
    await waitFor(() => expect(calls.filter((pathname) => pathname.endsWith("/data/usage.json"))).toHaveLength(2));
    expect(within(panel).getByText("无 usage 记录")).toBeInTheDocument();
    expect(within(panel).queryByRole("alert")).toBeNull();
  });

  it("degrades malformed JSON, future versions and contradictory shapes inside the panel only, then recovers on retry", async () => {
    const run = setupRun();
    const usagePath = path.join(run.runDir, "usage.json");
    fs.writeFileSync(usagePath, JSON.stringify({ schema_version: "usage-summary/1", run_id: run.runId, records: 1 }), "utf8");
    const calls = await openServer(run);
    renderWorkbench(run.runId);

    let panel = await usagePanel();
    expect(await within(panel).findByRole("alert")).toHaveTextContent("usage 面板已降级显示");
    expect(within(panel).getByText(/字段缺失或类型异常，已拒绝渲染/)).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "运行内导航" })).toBeInTheDocument();

    fs.writeFileSync(usagePath, JSON.stringify({ ...validSummary(run.runId), schema_version: "usage-summary/2" }), "utf8");
    fireEvent.click(within(panel).getByRole("button", { name: "重试读取" }));
    await waitFor(() => expect(calls.filter((pathname) => pathname.endsWith("/data/usage.json"))).toHaveLength(2));
    await waitFor(() => expect(within(panel).getByRole("alert")).toHaveTextContent("字段缺失或类型异常，已拒绝渲染"));
    expect(within(panel).queryByText("Token 用量")).toBeNull();

    const contradictory = validSummary(run.runId);
    contradictory.totals.tokens.total += 1;
    fs.writeFileSync(usagePath, JSON.stringify(contradictory), "utf8");
    fireEvent.click(within(panel).getByRole("button", { name: "重试读取" }));
    await waitFor(() => expect(calls.filter((pathname) => pathname.endsWith("/data/usage.json"))).toHaveLength(3));
    await waitFor(() => expect(within(panel).getByRole("alert")).toHaveTextContent("字段缺失或类型异常，已拒绝渲染"));
    expect(within(panel).queryByText("Token 用量")).toBeNull();

    fs.writeFileSync(usagePath, "{broken", "utf8");
    fireEvent.click(within(panel).getByRole("button", { name: "重试读取" }));
    await waitFor(() => expect(within(panel).getByRole("alert")).toHaveTextContent("读取 usage.json 失败（malformed）"));
    expect(within(panel).queryByText("Token 用量")).toBeNull();

    fs.writeFileSync(usagePath, JSON.stringify(validSummary(run.runId)), "utf8");
    fireEvent.click(within(panel).getByRole("button", { name: "重试读取" }));
    await waitFor(() => expect(within(panel).getByRole("article", { name: "token 汇总" })).toBeInTheDocument());
    expect(within(panel).queryByRole("alert")).toBeNull();
    expect(within(panel).getByText("Token 用量")).toBeInTheDocument();
    panel = await usagePanel();
    expect(within(panel).getByText("10700", { selector: ".us-total" })).toBeInTheDocument();
  });

  it("isolates a network failure to the usage panel, keeps other tabs usable, and recovers without refreshing the app", async () => {
    const run = setupRun();
    fs.writeFileSync(path.join(run.runDir, "usage.json"), JSON.stringify(validSummary(run.runId)), "utf8");
    let networkDown = true;
    const calls = await openServer(run, () => (networkDown ? new TypeError("socket dropped") : undefined));
    renderWorkbench(run.runId);

    let panel = await usagePanel();
    expect(await within(panel).findByRole("alert")).toHaveTextContent("读取 usage.json 失败（network）：socket dropped");
    expect(within(panel).getByText(/run 状态与判定不受影响/)).toBeInTheDocument();
    expect(navButtons().map((button) => button.textContent)).toEqual([...RUN_NAV_LABELS]);

    fireEvent.click(runTab("运行概览"));
    await waitFor(() => expect(runTab("运行概览")).toHaveAttribute("aria-current", "page"));
    await waitFor(() => expect(document.querySelector(".us-page")).toBeNull());
    expect(screen.getByRole("navigation", { name: "运行内导航" })).toBeInTheDocument();

    fireEvent.click(runTab("用量与成本"));
    panel = await usagePanel();
    expect(await within(panel).findByRole("alert")).toHaveTextContent("读取 usage.json 失败（network）：socket dropped");
    expect(calls.filter((pathname) => pathname.endsWith("/data/usage.json"))).toHaveLength(2);

    networkDown = false;
    fireEvent.click(within(panel).getByRole("button", { name: "重试读取" }));
    await waitFor(() => expect(within(panel).getByRole("article", { name: "token 汇总" })).toBeInTheDocument());
    expect(within(panel).queryByRole("alert")).toBeNull();
    expect(within(panel).getByRole("article", { name: "成本" })).toHaveTextContent("USD 0.123456");
  });

  it("degrades a non-404 HTTP failure to the usage panel only and recovers on retry", async () => {
    const run = setupRun();
    fs.writeFileSync(path.join(run.runDir, "usage.json"), JSON.stringify(validSummary(run.runId)), "utf8");
    let serverUnavailable = true;
    const calls = await openServer(run, () => (serverUnavailable
      ? new Response(JSON.stringify({ ok: false, error: { code: "INTERNAL", message: "ledger temporarily unavailable" } }), {
        status: 503,
        headers: { "Content-Type": "application/json" },
      })
      : undefined));
    renderWorkbench(run.runId);

    let panel = await usagePanel();
    let alert = await within(panel).findByRole("alert");
    expect(alert).toHaveTextContent("读取 usage.json 失败（http）：ledger temporarily unavailable");
    expect(alert).toHaveTextContent("run 状态与判定不受影响");
    expect(within(panel).queryByText("Token 用量")).toBeNull();
    expect(navButtons().map((button) => button.textContent)).toEqual([...RUN_NAV_LABELS]);

    fireEvent.click(runTab("运行概览"));
    await waitFor(() => expect(runTab("运行概览")).toHaveAttribute("aria-current", "page"));
    await waitFor(() => expect(document.querySelector(".us-page")).toBeNull());
    expect(screen.getByRole("navigation", { name: "运行内导航" })).toBeInTheDocument();

    fireEvent.click(runTab("用量与成本"));
    panel = await usagePanel();
    alert = await within(panel).findByRole("alert");
    expect(alert).toHaveTextContent("读取 usage.json 失败（http）：ledger temporarily unavailable");
    expect(calls.filter((pathname) => pathname.endsWith("/data/usage.json"))).toHaveLength(2);

    serverUnavailable = false;
    fireEvent.click(within(panel).getByRole("button", { name: "重试读取" }));
    await waitFor(() => expect(within(panel).getByRole("article", { name: "token 汇总" })).toBeInTheDocument());
    expect(within(panel).queryByRole("alert")).toBeNull();
    expect(within(panel).getByRole("article", { name: "成本" })).toHaveTextContent("USD 0.123456");
    expect(calls.filter((pathname) => pathname.endsWith("/data/usage.json"))).toHaveLength(3);
  });

  it("shows unreported and incomplete costs truthfully without treating missing reports as zero", async () => {
    const run = setupRun();
    const summary = validSummary(run.runId);
    const reportedBucket = makeBucket({ cost_usd: null, cost_known_records: 0, cost_complete: false });
    const unavailableBucket = makeBucket({
      records: 1,
      reported: 0,
      unavailable: 1,
      tokens: zeroTokens(),
      cost_usd: null,
      cost_known_records: 0,
      cost_complete: false,
      requests: 0,
      requests_known_records: 0,
      tool_calls: { total: 0, errors: 0, by_name: {} },
      tool_calls_known_records: 0,
      duration_ms: 0,
    });
    const unreported = {
      ...summary,
      records: 2,
      reported_records: 1,
      unavailable_records: 1,
      totals: makeBucket({
        records: 2,
        reported: 1,
        unavailable: 1,
        cost_usd: null,
        cost_known_records: 0,
        cost_complete: false,
      }),
      by_executor: { cli: reportedBucket, other: unavailableBucket },
      by_harness: { pi: reportedBucket, none: unavailableBucket },
      by_model: { "deepseek-flash": reportedBucket, unknown: unavailableBucket },
      by_ticket: [
        {
          ...summary.by_ticket[0],
          cost_usd: null,
          cost_source: "none",
        },
        {
          ...summary.by_ticket[0],
          ticket: "T-unknown",
          harness: null,
          reporter: "none",
          status: "unavailable",
          model: null,
          tokens: zeroTokens(),
          cost_usd: null,
          cost_source: "none",
          requests: null,
          tool_calls: null,
          tool_call_errors: null,
          duration_ms: 0,
        },
      ],
      degraded: ["T-unknown"],
    };
    fs.writeFileSync(path.join(run.runDir, "usage.json"), JSON.stringify(unreported), "utf8");
    await openServer(run);
    renderWorkbench(run.runId);

    const panel = await usagePanel();
    const costCard = within(panel).getByRole("article", { name: "成本" });
    expect(costCard).toHaveTextContent("未上报（不完整）");
    expect(costCard).toHaveTextContent("cost_complete: false");
    expect(costCard).not.toHaveTextContent("USD 0.000000");

    const executorSection = within(panel).getByRole("heading", { level: 2, name: "by_executor" }).closest("section") as HTMLElement;
    const reportedExecutor = within(executorSection).getByRole("cell", { name: "cli" }).closest("tr") as HTMLElement;
    expect(reportedExecutor).toHaveTextContent("未上报（不完整）");
    expect(reportedExecutor).not.toHaveTextContent("USD 0.000000");
    const missingExecutor = within(executorSection).getByRole("cell", { name: "other" }).closest("tr") as HTMLElement;
    expect(missingExecutor).toHaveTextContent("未上报（不完整）");
    expect(missingExecutor).not.toHaveTextContent("USD 0.000000");

    const ticketSection = within(panel).getByRole("heading", { level: 2, name: "by_ticket" }).closest("section") as HTMLElement;
    const reportedRow = within(ticketSection).getByRole("cell", { name: "T7.1-ui" }).closest("tr") as HTMLElement;
    expect(reportedRow).toHaveTextContent("未上报");
    expect(reportedRow).not.toHaveTextContent("USD 0.000000");
    const unknownRow = within(ticketSection).getByRole("cell", { name: "T-unknown" }).closest("tr") as HTMLElement;
    const unknownCells = within(unknownRow).getAllByRole("cell").map((cell) => cell.textContent);
    expect(unknownCells).toEqual(["T-unknown", "coder", "cli", "—", "unavailable", "0", "未上报", "—", "—", "0"]);

    const degradedSection = within(panel).getByRole("heading", { level: 2, name: /degraded/ }).closest("section") as HTMLElement;
    expect(within(degradedSection).getByText("T-unknown")).toBeInTheDocument();
  });

  it("preserves a reported zero cost and zero counters as complete instead of showing unreported", async () => {
    const run = setupRun();
    const summary = validSummary(run.runId);
    const zeroCostBucket = makeBucket({
      cost_usd: 0,
      cost_known_records: 1,
      cost_complete: true,
      requests: 0,
      tool_calls: { total: 0, errors: 0, by_name: {} },
      duration_ms: 0,
    });
    const zeroCostSummary = {
      ...summary,
      totals: zeroCostBucket,
      by_executor: { cli: zeroCostBucket },
      by_harness: { pi: zeroCostBucket },
      by_model: { deepseek: zeroCostBucket },
      by_ticket: [{
        ...summary.by_ticket[0],
        ticket: "T-zero",
        cost_usd: 0,
        cost_source: "reported",
        requests: 0,
        tool_calls: 0,
        tool_call_errors: 0,
        duration_ms: 0,
      }],
      degraded: [],
    };
    fs.writeFileSync(path.join(run.runDir, "usage.json"), JSON.stringify(zeroCostSummary), "utf8");
    await openServer(run);
    renderWorkbench(run.runId);

    const panel = await usagePanel();
    const costCard = within(panel).getByRole("article", { name: "成本" });
    expect(costCard).toHaveTextContent("USD 0.000000");
    expect(costCard).toHaveTextContent("cost_complete: true");
    expect(costCard).not.toHaveTextContent("未上报");
    expect(within(panel).getByRole("article", { name: "token 汇总" })).toHaveTextContent("10700");
    expect(within(panel).getByRole("article", { name: "请求与工具" })).toHaveTextContent("requests0");

    const executorSection = within(panel).getByRole("heading", { level: 2, name: "by_executor" }).closest("section") as HTMLElement;
    const executorRow = within(executorSection).getByRole("cell", { name: "cli" }).closest("tr") as HTMLElement;
    expect(executorRow).toHaveTextContent("USD 0.000000");
    expect(executorRow).not.toHaveTextContent("未上报");

    const ticketSection = within(panel).getByRole("heading", { level: 2, name: "by_ticket" }).closest("section") as HTMLElement;
    const zeroRow = within(ticketSection).getByRole("cell", { name: "T-zero" }).closest("tr") as HTMLElement;
    expect(within(zeroRow).getByText("USD 0.000000")).toBeInTheDocument();
    expect(zeroRow).not.toHaveTextContent("未上报");
    expect(within(zeroRow).getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
      "T-zero", "coder", "cli", "pi", "reported", "10700", "USD 0.000000", "0", "0", "0",
    ]);
    const degradedSection = within(panel).getByRole("heading", { level: 2, name: /degraded/ }).closest("section") as HTMLElement;
    expect(within(degradedSection).getByText("无降级记录")).toBeInTheDocument();
  });
});

describe("panel-local error boundary", () => {
  function Explode(): JSX.Element {
    throw new Error("simulated usage render failure");
  }

  it("replaces only the failing usage subtree while sibling UI stays mounted", () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    render(
      <div>
        <button type="button">外部操作</button>
        <UsageBoundary><Explode /></UsageBoundary>
      </div>,
    );
    expect(screen.getByRole("button", { name: "外部操作" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("usage 面板已降级显示");
    expect(screen.getByRole("alert")).toHaveTextContent("数据异常导致面板渲染失败，run 状态与判定不受影响");
    expect(consoleError).toHaveBeenCalled();
  });
});
