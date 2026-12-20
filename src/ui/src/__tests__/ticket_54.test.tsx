/**
 * #54 stage4-e2e 集成验收：一次性临时 run 夹具 + 真实 createPageServer + 公共 App 入口。
 * 只经公共入口与 DOM/HTTP/磁盘可观察结果断言，不改生产代码。
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import * as fs from "node:fs";
import * as path from "node:path";

import {
  fireDrag,
  renderApp,
  startServer,
  type RunDir,
  type StartedServer,
} from "../test-utils/harness";
import {
  STAGE4_FINDINGS,
  STAGE4_HASHES,
  STAGE4_IDS,
  STAGE4_NODE_IDS,
  STAGE4_TOKENS,
  createStage4Run,
  writeStage4State,
} from "../test-utils/stage4Fixture";

type Disposer = () => void | Promise<void>;
let disposers: Disposer[] = [];

function track<T extends Disposer>(dispose: T): T {
  disposers.push(dispose);
  return dispose;
}

function setupRun(prefix: string): RunDir {
  const run = createStage4Run(prefix);
  track(run.cleanup);
  return run;
}

async function startTrackedServer(run: RunDir): Promise<StartedServer> {
  const server = await startServer(run.runsDir, run.runId);
  track(() => server.close());
  return server;
}

afterEach(async () => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  const pending = disposers;
  disposers = [];
  for (const dispose of pending.reverse()) {
    try {
      await dispose();
    } catch {
      // 清理尽力而为，不掩盖测试断言。
    }
  }
});

const POLL = 20;
const WAIT = 5000;
const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function findTestId(id: string, timeout = WAIT): Promise<HTMLElement> {
  return screen.findByTestId(id, {}, { timeout });
}

async function waitAttr(id: string, attr: string, expected: string, timeout = WAIT): Promise<HTMLElement> {
  let matched: HTMLElement | undefined;
  await waitFor(() => {
    matched = screen.getByTestId(id);
    expect(matched.getAttribute(attr), `${id} ${attr}`).toBe(expected);
  }, { timeout });
  return matched as HTMLElement;
}

async function waitText(id: string, text: string, timeout = WAIT): Promise<HTMLElement> {
  let matched: HTMLElement | undefined;
  await waitFor(() => {
    matched = screen.getByTestId(id);
    expect(matched.textContent ?? "", id).toContain(text);
  }, { timeout });
  return matched as HTMLElement;
}

async function waitForNodeAt(id: string, x: number, y: number, timeout = WAIT): Promise<HTMLElement> {
  let matched: HTMLElement | undefined;
  await waitFor(() => {
    matched = screen.getByTestId(`graph-node-${id}`);
    expect(Number(matched.getAttribute("data-x")), `${id} data-x`).toBeCloseTo(x, 5);
    expect(Number(matched.getAttribute("data-y")), `${id} data-y`).toBeCloseTo(y, 5);
  }, { timeout });
  return matched as HTMLElement;
}

function snapshotRunDir(root: string): Record<string, string> {
  const out: Record<string, string> = {};
  const walk = (dir: string, rel: string) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      const next = rel ? `${rel}/${entry.name}` : entry.name;
      if (entry.isDirectory()) walk(full, next);
      else out[next] = fs.readFileSync(full, "utf8");
    }
  };
  walk(root, "");
  return out;
}

interface SnapshotDiff {
  added: string[];
  removed: string[];
  changed: string[];
}

function diffSnapshots(before: Record<string, string>, after: Record<string, string>): SnapshotDiff {
  return {
    added: Object.keys(after).filter((key) => !(key in before)).sort(),
    removed: Object.keys(before).filter((key) => !(key in after)).sort(),
    changed: Object.keys(before).filter((key) => key in after && before[key] !== after[key]).sort(),
  };
}

interface CapturedRequest {
  url: string;
  method: string;
  contentType: string | null;
  idempotencyKey: string | null;
  body: string;
}

function headerValue(headers: HeadersInit | undefined, name: string): string | null {
  if (!headers) return null;
  const wanted = name.toLowerCase();
  if (typeof Headers !== "undefined" && headers instanceof Headers) return headers.get(name);
  if (Array.isArray(headers)) {
    const pair = headers.find(([key]) => key.toLowerCase() === wanted);
    return pair ? pair[1] : null;
  }
  for (const [key, value] of Object.entries(headers as Record<string, string>)) {
    if (key.toLowerCase() === wanted) return value;
  }
  return null;
}

function installFetchSpy(): CapturedRequest[] {
  const requests: CapturedRequest[] = [];
  const realFetch = globalThis.fetch.bind(globalThis);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : (input as Request).url;
    const method = (init?.method ?? "GET").toUpperCase();
    requests.push({
      url,
      method,
      contentType: headerValue(init?.headers, "content-type"),
      idempotencyKey: headerValue(init?.headers, "idempotency-key"),
      body: typeof init?.body === "string" ? init.body : "",
    });
    return realFetch(input as RequestInfo, init);
  });
  return requests;
}

const DATA_FILES = new Set(["state.json", "graph.json", "events.jsonl", "layout.json", "manifest.json"]);
const DATA_DIRS = ["artifacts", "logs", "quarantine", "control/rejected", "targets", "evaluations", "acceptances"];

function assertWhitelisted(requests: CapturedRequest[]): void {
  expect(requests.length, "fetch must be called").toBeGreaterThan(0);
  for (const request of requests) {
    const pathname = new URL(request.url).pathname;
    if (pathname === "/control") {
      expect(request.method).toBe("POST");
      continue;
    }
    if (pathname === "/layout") {
      expect(request.method).toBe("PUT");
      continue;
    }
    expect(pathname.startsWith("/data/"), `outside /data: ${request.url}`).toBe(true);
    const rel = decodeURIComponent(pathname.slice("/data/".length)).replace(/\/+$/, "");
    expect(rel, request.url).not.toContain("\\");
    expect(rel.split("/").every((segment) => segment !== "" && !segment.startsWith(".")), request.url).toBe(true);
    const allowed = DATA_FILES.has(rel) || DATA_DIRS.some((dir) => rel === dir || rel.startsWith(`${dir}/`));
    expect(allowed, `request outside whitelist: ${request.url}`).toBe(true);
  }
}

async function dragNode(
  nodeId: string,
  start: { clientX: number; clientY: number },
  moves: Array<{ clientX: number; clientY: number }>,
): Promise<void> {
  await act(async () => {
    fireDrag(screen.getByTestId(`graph-node-${nodeId}`), "mousedown", start);
  });
  for (const point of moves) {
    await act(async () => {
      fireDrag(screen.getByTestId(`graph-node-${nodeId}`), "mousemove", point);
    });
  }
  const last = moves[moves.length - 1];
  await act(async () => {
    fireDrag(screen.getByTestId(`graph-node-${nodeId}`), "mouseup", last);
  });
}

function setField(id: string, value: string): void {
  const element = screen.getByTestId(id);
  fireEvent.change(element, { target: { value } });
  if (element instanceof HTMLSelectElement || element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement) {
    expect(element.value, id).toBe(value);
  }
}

async function waitForResult(id: string, kind: string, status: string): Promise<HTMLElement> {
  let matched: HTMLElement | undefined;
  await waitFor(() => {
    matched = screen.getByTestId(id);
    expect(matched.getAttribute("data-kind"), id).toBe(kind);
    expect(matched.getAttribute("data-status"), id).toBe(status);
  }, { timeout: WAIT });
  return matched as HTMLElement;
}

describe("stage 4 end-to-end integration on one rich run fixture", () => {
  it("renders core views, timeline counters, panels, and the five forms without writes or off-whitelist requests", async () => {
    const run = setupRun("se-ui-54-core-");
    const before = snapshotRunDir(run.runDir);
    const requests = installFetchSpy();
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("app");
    const banner = await waitAttr("run-banner", "data-status", "running");
    expect(banner.textContent ?? "").toContain(run.runId);
    expect(banner.textContent ?? "").toContain("status: running");
    await findTestId("banner-reconciled");
    expect(screen.queryByTestId("banner-sealed")).toBeNull();

    // 左树：phase 进度、7 种任务状态、7 种票状态与历史折叠。
    await findTestId("tree");
    expect((await waitAttr("phase-progress-planning", "data-done", "1")).getAttribute("data-total")).toBe("2");
    expect((await waitAttr("phase-progress-coding", "data-done", "1")).getAttribute("data-total")).toBe("6");
    const taskStatuses: Record<string, string> = {
      "T1.1": "DONE", "T1.2": "NEEDS_HUMAN", "T2.1": "DONE", "T2.2": "RUNNING",
      "T2.3": "READY", "T2.4": "FAILED", "T2.5": "BLOCKED", "T2.6": "TODO",
    };
    for (const [taskId, status] of Object.entries(taskStatuses)) {
      await waitAttr(`task-${taskId}`, "data-status", status);
    }
    const ticketStatuses: Record<string, string> = {
      "T2.1-a1-N_code": "DONE", "T2.2-a1-N_code": "RUNNING", "T2.3-a1-N_code": "QUEUED",
      "T2.4-a1-N_code": "FAILED_DRIFT", "T2.5-a1-N_code": "INTERRUPTED",
      "T1.2-a2-N_code": "NEEDS_HUMAN", "T1.2-a1-N_code": "FAILED",
    };
    for (const [ticketId, status] of Object.entries(ticketStatuses)) {
      if (ticketId === "T1.2-a1-N_code") continue;
      await waitAttr(`ticket-${ticketId}`, "data-status", status);
    }
    await waitAttr("ticket-T2.1-a1-N_code", "data-attempt", "1");
    expect(screen.queryByTestId("attempt-history-T1.2")).toBeNull();
    fireEvent.click(await findTestId("history-toggle-T1.2"));
    await findTestId("attempt-history-T1.2");
    await waitAttr("ticket-T1.2-a1-N_code", "data-status", "FAILED");

    // 右图：布局加载、节点状态徽章、多类型节点、多入边折叠与自环。
    await findTestId("graph-panel");
    await waitAttr("viewport", "data-viewport-x", "12");
    await waitAttr("viewport", "data-viewport-y", "-8");
    await waitAttr("viewport", "data-viewport-zoom", "1.25");
    const nodeStatuses: Record<string, string> = {
      N_plan: "DONE", N_code: "DONE", N_gate: "RUNNING", N_review: "READY",
      N_dec: "FAILED", N_fix: "NEEDS_HUMAN",
    };
    for (const [nodeId, status] of Object.entries(nodeStatuses)) {
      await waitAttr(`graph-node-${nodeId}`, "data-status", status);
    }
    const nodeTypes: Record<string, string> = {
      N_start: "start", N_plan: "execute", N_gate: "gate", N_review: "review",
      N_dec: "decision", N_eval: "evaluation", N_end: "end",
    };
    for (const [nodeId, type] of Object.entries(nodeTypes)) {
      expect((await findTestId(`graph-node-${nodeId}`)).getAttribute("data-node-type")).toBe(type);
    }
    await waitForNodeAt("N_code", 140, 280);
    await waitForNodeAt("N_eval", 560, 220);
    expect((await findTestId("converge-N_gate-left")).getAttribute("data-x")).toBe("276");
    expect(screen.getByTestId("converge-N_gate-left").getAttribute("data-y")).toBe("200");
    expect(screen.getByTestId("port-N_gate-left").getAttribute("data-x")).toBe("300");
    const solid = screen.getByTestId("solid-N_gate-left");
    expect(solid.getAttribute("data-to")).toBe("N_gate");
    expect(solid.getAttribute("data-style")).toBe("solid");
    expect(solid.getAttribute("data-shared")).toBe("true");
    for (const edgeId of ["edge-N_plan->N_gate", "edge-N_code->N_gate"]) {
      const edge = screen.getByTestId(edgeId);
      expect(edge.getAttribute("data-style")).toBe("dashed");
      expect(edge.getAttribute("data-shared")).toBe("true");
    }
    expect(screen.getByTestId("self-loop-N_code").getAttribute("data-kind")).toBe("self-loop");
    expect(screen.getByTestId("layout-status").getAttribute("data-status")).toBe("idle");

    // 时间线：12 条确认事件（1 条折叠）、1 条未确认、坏行/未知/不匹配/重复各 1。
    await waitAttr("events-offset", "data-offset", String(Buffer.byteLength(
      fs.readFileSync(path.join(run.runDir, "events.jsonl"), "utf8"), "utf8",
    )));
    for (const counterId of ["events-bad", "events-unknown", "events-run-mismatch", "events-duplicate", "events-unconfirmed"]) {
      await waitAttr(counterId, "data-count", "1");
    }
    expect((await findTestId("events-unconfirmed")).textContent ?? "").toContain("未确认");
    await findTestId("events-folded");
    await findTestId("folded-event-12");
    expect(screen.queryByTestId("events-waiting")).toBeNull();
    expect(screen.queryByTestId("timeline-disabled")).toBeNull();
    expect(screen.getAllByTestId(/^event-\d+$/)).toHaveLength(13);
    expect((await findTestId("event-1")).getAttribute("data-event")).toBe("run_started");
    expect((await findTestId("event-13")).getAttribute("data-event")).toBe("startup_reconciled");

    // changelog、九类产物 + review、manifest 八角色、quarantine、rejected。
    expect((await waitText("changelog-row-1", "T1.1")).textContent ?? "").toContain(STAGE4_TOKENS.changelogCommit1);
    expect((await waitText("changelog-row-2", "T2.1")).textContent ?? "").toContain(STAGE4_TOKENS.changelogCommit2);
    await findTestId("artifact-CHANGELOG.md");
    await waitAttr("artifact-CHANGELOG.md", "data-status", "produced");
    const expectedArtifacts: Record<string, string> = {
      "proposal.md": "draft", "requirement.md": "approved", "spec.md": "frozen",
      "design.md": "unknown", "task.md": "approved", "test.md": "frozen",
      "discussion.md": "approved", "changelog.ndjson": "unknown", "CHANGELOG.md": "frozen",
    };
    for (const [name, docStatus] of Object.entries(expectedArtifacts)) {
      expect((await waitAttr(`artifact-${name}`, "data-status", "produced")).getAttribute("data-doc-status")).toBe(docStatus);
    }
    expect((await findTestId("artifact-design.md")).textContent ?? "").toContain("未知状态值");
    await waitAttr("artifact-review-T2.1", "data-doc-status", "approved");
    expect(screen.getByTestId("artifact-review-T2.1").getAttribute("data-status")).toBe("produced");

    const roles: Array<[string, string, string]> = [
      ["pm", "deepseek-v4.1-flash", "direct"],
      ["architect", "deepseek-v4.1-flash", "direct"],
      ["planner", "deepseek-v4.1-flash", "direct"],
      ["coder", "deepseek-v4.1-flash", "cli"],
      ["tester", "deepseek-v4.1-flash", "direct"],
      ["reviewer", "deepseek-v4.1-flash", "direct"],
      ["fixer", "deepseek-v4.1-flash", "cli"],
      ["evaluator", "claude-opus-5-5", "direct"],
    ];
    for (const [role, model, executor] of roles) {
      const row = await findTestId(`role-${role}`);
      expect(row.getAttribute("data-model"), role).toBe(model);
      expect(row.getAttribute("data-executor"), role).toBe(executor);
    }
    await waitText("version-harness", "claude 2.1.341");
    await waitText("version-git", "2.52.0");
    await waitText("manifest-evaluation-cycle_id", STAGE4_IDS.cycle);
    await waitText("manifest-evaluation-policy_version", STAGE4_TOKENS.policy);
    await waitText("manifest-evaluation-template_version", STAGE4_TOKENS.template);
    await waitText("manifest-evaluation-checklist_version", STAGE4_TOKENS.checklist);
    await waitText("manifest-evaluation-max_revisions", "2");

    await findTestId("quarantine-panel");
    await waitText("quarantine-T1.2", "leak.txt");
    await waitText("needs-human-T1.2", "NEEDS_HUMAN");
    const rejected = await findTestId(`rejected-${STAGE4_IDS.rejectedUuid}`);
    await waitFor(() => expect(rejected.getAttribute("data-reason")).toBe("ok"), { timeout: WAIT });
    expect(rejected.textContent ?? "").toContain("TASK_RUNNING");
    expect(rejected.textContent ?? "").toContain("rerun-ticket");
    expect(rejected.textContent ?? "").toContain(STAGE4_IDS.runningTask);

    for (const [containerId, buttonId] of [
      ["control-pause", "submit-pause"],
      ["control-resume", "submit-resume"],
      ["control-rerun", "submit-rerun"],
      ["control-adjudicate", "submit-adjudicate"],
      ["control-eval-decision", "submit-eval-decision"],
    ]) {
      expect(await findTestId(containerId)).toBeTruthy();
      expect(screen.getByTestId(buttonId)).toBeTruthy();
    }

    await sleep(80);
    expect(snapshotRunDir(run.runDir), "read-only UI must not rewrite run dir").toEqual(before);
    assertWhitelisted(requests);
    expect(requests.some((request) => new URL(request.url).pathname === "/data/state.json")).toBe(true);
  });

  it("renders evaluation overview, reviews, decision, retrospective, cycle previews, package, reports and acceptances", async () => {
    const run = setupRun("se-ui-54-eval-");
    const before = snapshotRunDir(run.runDir);
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("evaluation-panel");
    await waitAttr("evaluation-overview", "data-status", "accepted");
    await waitFor(() => {
      const text = screen.getByTestId("evaluation-overview").textContent ?? "";
      expect(text).toContain(STAGE4_IDS.r2);
      expect(text).toContain("第 2 轮");
      expect(text).toContain("1 / 2");
      expect(text).toContain("等待人工决定");
      expect(text).toContain("需要人工决定处理方式");
    }, { timeout: WAIT });
    const overviewText = screen.getByTestId("evaluation-overview").textContent ?? "";
    expect(overviewText).not.toContain("%");
    expect(overviewText).not.toContain("评分");
    await waitText("evaluation-advisory", STAGE4_FINDINGS.delivery);
    expect(screen.getByTestId("evaluation-advisory").textContent ?? "").toContain(STAGE4_TOKENS.advisoryClaim);
    await waitText("evaluation-warnings", "无");

    await waitAttr("evaluation-detail", "data-evaluation-id", STAGE4_IDS.eval2);
    await findTestId("eval-round-eval-0002");
    await waitText("fact-goal", STAGE4_IDS.goalVersion);
    await waitText("fact-goal", STAGE4_HASHES.goal);
    await waitText("fact-proposal", STAGE4_IDS.r2);
    await waitText("fact-proposal", STAGE4_HASHES.r2);
    await waitText("fact-versions", STAGE4_IDS.planId);
    await waitText("fact-versions", STAGE4_TOKENS.template);
    await waitText("fact-round", "第 2 轮");
    await waitText("fact-remaining", "剩余修改次数：1");

    await findTestId("review-card-requirement");
    const reviewCards = screen.getAllByTestId(/^review-card-/);
    expect(reviewCards.map((card) => card.getAttribute("data-testid"))).toEqual([
      "review-card-requirement", "review-card-feasibility", "review-card-delivery",
    ]);
    for (const seat of ["requirement", "feasibility", "delivery"]) {
      expect(screen.getByTestId(`review-card-${seat}`).getAttribute("data-state")).toBe("ok");
      expect(screen.getByTestId(`review-count-${seat}`).textContent ?? "").toContain("意见数：1");
    }
    const reqFinding = await findTestId(`finding-${STAGE4_FINDINGS.req}`);
    expect(reqFinding.getAttribute("data-severity")).toBe("blocking");
    expect(reqFinding.getAttribute("data-kind")).toBe("owner_decision");
    expect(reqFinding.getAttribute("data-status")).toBe("open");
    expect(reqFinding.textContent ?? "").toContain(STAGE4_TOKENS.currentClaim);
    expect(reqFinding.textContent ?? "").toContain(STAGE4_TOKENS.missingMaterial);
    expect(reqFinding.querySelectorAll("a")).toHaveLength(0);
    await waitText(`missing-material-${STAGE4_FINDINGS.req}`, "需要补充");
    expect(screen.getByTestId(`finding-${STAGE4_FINDINGS.feas}`).getAttribute("data-severity")).toBe("blocking");
    expect(screen.getByTestId(`finding-${STAGE4_FINDINGS.delivery}`).getAttribute("data-severity")).toBe("advisory");

    const decisionCard = await waitAttr("decision-card", "data-outcome", "needs_human");
    expect(decisionCard.getAttribute("data-rule-id")).toBe(STAGE4_TOKENS.ruleId);
    const decisionText = decisionCard.textContent ?? "";
    expect(decisionText).toContain("等待人工决定");
    expect(decisionText).toContain(STAGE4_TOKENS.reasonCode);
    expect(decisionText).toContain("BLOCKING_OPEN");
    const openBlocking = screen.getByTestId("decision-open-blocking").textContent ?? "";
    expect(openBlocking).toContain(STAGE4_FINDINGS.req);
    expect(openBlocking).toContain(STAGE4_FINDINGS.feas);
    const counts = screen.getByTestId("decision-counts").textContent ?? "";
    expect(counts).toContain("1 条需求意见");
    expect(counts).toContain("1 条技术意见");
    const panelText = screen.getByTestId("evaluation-panel").textContent ?? "";
    expect(panelText).not.toContain("%");
    expect(panelText).not.toContain("评分");
    expect(panelText).not.toContain("票数");
    expect(panelText).not.toContain("共识");

    await waitText(`retro-result-${STAGE4_FINDINGS.oldReq}`, "已解决");
    await waitText(`retro-result-${STAGE4_FINDINGS.oldFeas}`, "仍未解决");
    await waitText(`retro-result-${STAGE4_FINDINGS.oldDelivery}`, "撤回");
    await waitText(`retro-new-${STAGE4_FINDINGS.req}`, STAGE4_TOKENS.currentClaim);
    await waitFor(() => {
      const budget = screen.getByTestId("retro-budget").textContent ?? "";
      expect(budget).toContain("上限 2");
      expect(budget).toContain("已用 1");
      expect(budget).toContain("剩余 1");
      expect(budget).toContain("人工追加：无");
    }, { timeout: WAIT });

    await findTestId("cycle-item-0");
    await waitFor(() => expect(screen.getAllByTestId(/^cycle-item-\d+$/)).toHaveLength(9), { timeout: WAIT });
    const cycleMeta = screen.getAllByTestId(/^cycle-item-\d+$/).map((item) => [
      item.getAttribute("data-kind"), item.getAttribute("data-ref"),
    ]);
    expect(cycleMeta).toEqual([
      ["proposal", STAGE4_IDS.r1],
      ["evaluation", STAGE4_IDS.eval1],
      ["revision-request", "evaluations/eval-0001/revision-request.json"],
      ["author-response", "evaluations/eval-0001/author-response.json"],
      ["proposal", STAGE4_IDS.r2],
      ["evaluation", STAGE4_IDS.eval2],
      ["human-decision", STAGE4_IDS.hd1],
      ["acceptance", STAGE4_IDS.acceptanceValid],
      ["acceptance", STAGE4_IDS.acceptanceInvalid],
    ]);
    const selectCycle = async (index: number, token: string) => {
      fireEvent.click(screen.getByTestId(`cycle-item-${index}`));
      await waitFor(() => {
        expect(screen.getByTestId(`cycle-item-${index}`).getAttribute("data-selected")).toBe("true");
        expect(screen.getByTestId("cycle-preview").textContent ?? "").toContain(token);
      }, { timeout: WAIT });
    };
    await selectCycle(0, STAGE4_TOKENS.r1);
    expect(screen.getByTestId("cycle-preview").textContent ?? "").not.toContain(STAGE4_TOKENS.r2);
    await selectCycle(4, STAGE4_TOKENS.r2);
    expect(screen.getByTestId("cycle-preview").textContent ?? "").not.toContain(STAGE4_TOKENS.r1);
    await selectCycle(1, STAGE4_TOKENS.e1Report);
    await selectCycle(5, STAGE4_TOKENS.e2Report);
    await selectCycle(2, STAGE4_TOKENS.revReq);
    await selectCycle(3, STAGE4_TOKENS.author);
    await selectCycle(6, STAGE4_TOKENS.hdReport);
    expect(screen.getByTestId("cycle-item-3").getAttribute("data-selected")).toBe("false");

    await waitFor(() => {
      const pkg = screen.getByTestId("decision-package");
      expect(pkg.querySelector("[data-outcome]")?.getAttribute("data-outcome")).toBe("needs_human");
      expect(pkg.querySelector("[data-rule-id]")?.getAttribute("data-rule-id")).toBe(STAGE4_TOKENS.ruleId);
    }, { timeout: WAIT });
    await waitText("decision-package", "等待人工决定");
    const humanDecision = await findTestId(`human-decision-${STAGE4_IDS.hd1}`);
    expect(humanDecision.getAttribute("data-decision")).toBe("accept");
    const humanDecisionText = humanDecision.textContent ?? "";
    for (const token of [
      STAGE4_TOKENS.hdReason, STAGE4_TOKENS.hdRequired, STAGE4_TOKENS.hdWaiverCondition,
      "evaldec-0002", "22222222-2222-4222-8222-222222222222.json",
    ]) {
      expect(humanDecisionText, `human decision missing ${token}`).toContain(token);
    }
    await waitText(`waiver-${STAGE4_FINDINGS.req}`, STAGE4_TOKENS.hdWaiverRisk);
    await waitText("downstream-constraints", STAGE4_TOKENS.hdRequired);
    await waitText("downstream-constraints", STAGE4_TOKENS.hdWaiverCondition);

    await waitAttr("evaluation-report", "data-state", "ok");
    expect(screen.queryByTestId("report-version-error")).toBeNull();
    const reportText = await waitText("evaluation-report-text", STAGE4_TOKENS.e2Report);
    expect(reportText.textContent ?? "").toContain(STAGE4_TOKENS.template);
    expect((await waitText(`hd-report-${STAGE4_IDS.hd1}`, STAGE4_TOKENS.hdReport)).textContent ?? "")
      .toContain(STAGE4_TOKENS.hdReason);
    expect(screen.queryByTestId(`hd-report-error-${STAGE4_IDS.hd1}`)).toBeNull();

    const valid = await waitAttr(`acceptance-${STAGE4_IDS.acceptanceValid}`, "data-valid", "true");
    expect(valid.getAttribute("data-kind")).toBe("human_waiver");
    expect(valid.textContent ?? "").toContain("可进入 requirement");
    expect(valid.textContent ?? "").toContain(STAGE4_IDS.r2);
    await waitText(`acceptance-waiver-${STAGE4_FINDINGS.req}`, STAGE4_TOKENS.hdWaiverRisk);
    const invalid = await waitAttr(`acceptance-${STAGE4_IDS.acceptanceInvalid}`, "data-valid", "false");
    expect(invalid.getAttribute("data-kind")).toBe("auto");
    expect(invalid.textContent ?? "").toContain("已失效/不可消费");

    await sleep(80);
    expect(snapshotRunDir(run.runDir), "cycle previews/reads must not rewrite frozen files").toEqual(before);
  });

  it("shows selected ticket logs and hides the log panel for tickets without logs", async () => {
    const run = setupRun("se-ui-54-logs-");
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("tree");
    expect(screen.queryByTestId("ticket-logs")).toBeNull();
    fireEvent.click(await findTestId(`ticket-${STAGE4_IDS.logTicket}`));
    await waitAttr(`ticket-${STAGE4_IDS.logTicket}`, "data-selected", "true");
    await findTestId("ticket-logs");
    await waitText("result-json", STAGE4_IDS.logTicket);
    await waitText("result-json", "PASS");
    await waitText("log-file-stdout.log", STAGE4_TOKENS.logStdout);
    await waitText("log-file-run.txt", STAGE4_TOKENS.logTxt);
    expect(screen.queryByTestId("logs-unparsed")).toBeNull();

    fireEvent.click(screen.getByTestId(`ticket-${STAGE4_IDS.runningTicket}`));
    await waitAttr(`ticket-${STAGE4_IDS.runningTicket}`, "data-selected", "true");
    await waitFor(() => expect(screen.queryByTestId("ticket-logs")).toBeNull(), { timeout: WAIT });
  });

  it("loads layout.json, drags a node and zooms, then debounces one full PUT while graph.json stays unchanged", async () => {
    const run = setupRun("se-ui-54-layout-");
    const requests = installFetchSpy();
    const graphBefore = fs.readFileSync(path.join(run.runDir, "graph.json"), "utf8");
    const before = snapshotRunDir(run.runDir);
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitAttr("viewport", "data-viewport-x", "12");
    await waitAttr("viewport", "data-viewport-y", "-8");
    await waitAttr("viewport", "data-viewport-zoom", "1.25");
    await waitForNodeAt("N_code", 140, 280);
    await waitForNodeAt("N_eval", 560, 220);
    await waitForNodeAt("N_end", 120, 340);
    expect(screen.getByTestId("layout-status").getAttribute("data-status")).toBe("idle");
    expect(snapshotRunDir(run.runDir)).toEqual(before);

    // zoom=1.25，屏幕位移 (40,20) → 画布位移 (32,16)：(140,280) → (172,296)。
    await dragNode("N_code", { clientX: 100, clientY: 100 }, [
      { clientX: 120, clientY: 110 },
      { clientX: 140, clientY: 120 },
    ]);
    await waitForNodeAt("N_code", 172, 296);
    const layoutPath = path.join(run.runDir, "layout.json");
    await waitFor(() => {
      const layout = JSON.parse(fs.readFileSync(layoutPath, "utf8"));
      expect(layout.viewport).toEqual({ x: 12, y: -8, zoom: 1.25 });
      expect(layout.nodes.N_code).toEqual({ x: 172, y: 296 });
      expect(Object.keys(layout.nodes).sort()).toEqual([...STAGE4_NODE_IDS].sort());
    }, { timeout: WAIT });
    await waitAttr("layout-status", "data-status", "saved");
    const puts = requests.filter((request) => request.method === "PUT" && new URL(request.url).pathname === "/layout");
    expect(puts).toHaveLength(1);
    expect(puts[0].contentType).toBe("application/json");
    expect(JSON.parse(puts[0].body)).toEqual(JSON.parse(fs.readFileSync(layoutPath, "utf8")));

    fireEvent.click(screen.getByTestId("zoom-in"));
    await waitFor(() => {
      expect(Number(screen.getByTestId("viewport").getAttribute("data-viewport-zoom"))).toBeCloseTo(1.5625, 5);
    }, { timeout: WAIT });
    await waitFor(() => {
      const layout = JSON.parse(fs.readFileSync(layoutPath, "utf8"));
      expect(layout.viewport).toEqual({ x: 12, y: -8, zoom: 1.5625 });
      expect(layout.nodes.N_code).toEqual({ x: 172, y: 296 });
      expect(Object.keys(layout.nodes).sort()).toEqual([...STAGE4_NODE_IDS].sort());
    }, { timeout: WAIT });
    await waitFor(() => {
      const layoutPuts = requests.filter((request) => request.method === "PUT" && new URL(request.url).pathname === "/layout");
      expect(layoutPuts).toHaveLength(2);
    }, { timeout: WAIT });

    expect(fs.readFileSync(path.join(run.runDir, "graph.json"), "utf8")).toBe(graphBefore);
    const diff = diffSnapshots(before, snapshotRunDir(run.runDir));
    expect(diff).toEqual({ added: [], removed: [], changed: ["layout.json"] });
    assertWhitelisted(requests);
  });

  it("submits pause and evaluation-decision control forms as fresh UUIDv4 files without applying state", async () => {
    const run = setupRun("se-ui-54-control-");
    const requests = installFetchSpy();
    const before = snapshotRunDir(run.runDir);
    const stateBefore = fs.readFileSync(path.join(run.runDir, "state.json"), "utf8");
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitAttr("run-banner", "data-status", "running");
    await findTestId("control-pause");
    fireEvent.click(screen.getByTestId("submit-pause"));
    const pauseResult = await waitForResult("pause-result", "submitted", "202");
    for (const phrase of ["已提交", "等待编排器消费", "尚未生效"]) {
      expect(pauseResult.textContent ?? "").toContain(phrase);
    }
    const controlPosts = () => requests.filter(
      (request) => request.method === "POST" && new URL(request.url).pathname === "/control",
    );
    await waitFor(() => expect(controlPosts()).toHaveLength(1), { timeout: WAIT });
    const pausePost = controlPosts()[0];
    expect(pausePost.contentType).toBe("application/json");
    expect(pausePost.idempotencyKey ?? "").toMatch(UUID_V4);
    const pauseBody = { type: "pause", kill_running: false };
    expect(JSON.parse(pausePost.body)).toEqual(pauseBody);
    expect(pauseResult.textContent ?? "").toContain(`${pausePost.idempotencyKey}.json`);
    const pauseFile = path.join(run.runDir, "control", `${pausePost.idempotencyKey}.json`);
    await waitFor(() => expect(fs.existsSync(pauseFile)).toBe(true), { timeout: WAIT });
    expect(JSON.parse(fs.readFileSync(pauseFile, "utf8"))).toEqual(pauseBody);
    await waitFor(() => {
      expect((screen.getByTestId("submit-pause") as HTMLButtonElement).disabled).toBe(false);
    }, { timeout: WAIT });

    await sleep(80);
    expect(fs.readFileSync(path.join(run.runDir, "state.json"), "utf8"), "submitting control must not write state.json")
      .toBe(stateBefore);
    expect(screen.getByTestId("run-banner").getAttribute("data-status")).toBe("running");

    setField("eval-decision-evaluation-id", STAGE4_IDS.eval2);
    setField("eval-decision-choice", "accept");
    setField("eval-decision-reason", "采用受控风险放行");
    setField("eval-decision-required-changes", "  补充离线冲突验收项  \n\n 第二条条件 \n");
    fireEvent.click(screen.getByTestId("submit-eval-decision"));
    const evalResult = await waitForResult("eval-decision-result", "submitted", "202");
    for (const phrase of ["已提交", "等待编排器消费", "尚未生效"]) {
      expect(evalResult.textContent ?? "").toContain(phrase);
    }
    await waitFor(() => expect(controlPosts()).toHaveLength(2), { timeout: WAIT });
    const evalPost = controlPosts()[1];
    expect(evalPost.contentType).toBe("application/json");
    expect(evalPost.idempotencyKey ?? "").toMatch(UUID_V4);
    expect(evalPost.idempotencyKey).not.toBe(pausePost.idempotencyKey);
    const evalBody = {
      type: "evaluation-decision",
      evaluation_id: STAGE4_IDS.eval2,
      decision: "accept",
      reason: "采用受控风险放行",
      required_changes: ["补充离线冲突验收项", "第二条条件"],
    };
    expect(JSON.parse(evalPost.body)).toEqual(evalBody);
    const evalFile = path.join(run.runDir, "control", `${evalPost.idempotencyKey}.json`);
    await waitFor(() => expect(fs.existsSync(evalFile)).toBe(true), { timeout: WAIT });
    expect(JSON.parse(fs.readFileSync(evalFile, "utf8"))).toEqual(evalBody);
    await waitFor(() => {
      expect((screen.getByTestId("submit-eval-decision") as HTMLButtonElement).disabled).toBe(false);
    }, { timeout: WAIT });

    const diff = diffSnapshots(before, snapshotRunDir(run.runDir));
    expect(diff).toEqual({
      added: [`control/${pausePost.idempotencyKey}.json`, `control/${evalPost.idempotencyKey}.json`].sort(),
      removed: [],
      changed: [],
    });
    assertWhitelisted(requests);
  });

  it("polls state.json into banner, tree, and graph badges across all run statuses and an unknown value", async () => {
    const run = setupRun("se-ui-54-poll-");
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitAttr("run-banner", "data-status", "running");
    await waitAttr("task-T2.2", "data-status", "RUNNING");
    await waitAttr("ticket-T2.2-a1-N_code", "data-status", "RUNNING");
    await waitAttr("graph-node-N_gate", "data-status", "RUNNING");
    expect((await waitAttr("phase-progress-coding", "data-done", "1")).getAttribute("data-total")).toBe("6");

    const before = snapshotRunDir(run.runDir);
    const finished: { taskStatuses: Record<string, string>; ticketStatuses: Record<string, string> } = {
      taskStatuses: { "T2.2": "DONE" },
      ticketStatuses: { "T2.2-a1-N_code": "DONE" },
    };
    writeStage4State(run, { status: "paused", ...finished });
    const pausedBanner = await waitAttr("run-banner", "data-status", "paused");
    await waitFor(() => expect(pausedBanner.textContent ?? "").toContain("status: paused"), { timeout: WAIT });
    await waitAttr("task-T2.2", "data-status", "DONE");
    await waitAttr("ticket-T2.2-a1-N_code", "data-status", "DONE");
    await waitAttr("graph-node-N_gate", "data-status", "DONE");
    await waitAttr("phase-progress-coding", "data-done", "2");
    expect(screen.getByTestId("phase-progress-coding").getAttribute("data-total")).toBe("6");
    expect(diffSnapshots(before, snapshotRunDir(run.runDir))).toEqual({
      added: [], removed: [], changed: ["state.json"],
    });

    for (const status of ["completed", "needs_human", "failed"]) {
      writeStage4State(run, { status, ...finished });
      await waitAttr("run-banner", "data-status", status);
      await waitFor(() => {
        expect(screen.getByTestId("run-banner").textContent ?? "").toContain(`status: ${status}`);
      }, { timeout: WAIT });
    }
    expect(screen.getByTestId("banner-error")).toBeTruthy();

    writeStage4State(run, { status: "mystery_state", ...finished });
    await waitAttr("run-banner", "data-status", "unknown");
    await waitFor(() => {
      const banner = screen.getByTestId("run-banner");
      expect(banner.textContent ?? "").toContain("—");
      expect(banner.textContent ?? "").toContain("未知状态值");
    }, { timeout: WAIT });
    expect(screen.getByTestId("status-warning").textContent ?? "").toContain("未知状态值");
  });
});
