import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import * as fs from "node:fs";
import * as path from "node:path";

import {
  createRunDir,
  renderApp,
  startServer,
  writeJson,
  writeText,
  type RunDir,
  type StartedServer,
} from "../test-utils/harness";

type Disposer = () => void | Promise<void>;
let disposers: Disposer[] = [];

function track<T extends Disposer>(dispose: T): T {
  disposers.push(dispose);
  return dispose;
}

function setupRun(prefix: string): RunDir {
  const run = createRunDir(prefix);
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
const WAIT = 2500;
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

const SEATS = ["requirement", "feasibility", "delivery"] as const;
type Seat = (typeof SEATS)[number];

const CYCLE = "ecycle-0001";
const GOAL_VERSION = "goal-version-v7";
const GOAL_HASH = "sha256:aa11goalhash";
const PROPOSAL_REV = "proposal-0001-r2";
const PROPOSAL_HASH = "sha256:bb22proposalhash";
const PLAN_HASH = "sha256:cc33planhash";
const POLICY_VERSION = "se-evaluation-policy-v1";
const CHECKLIST_VERSION = "se-evaluation-checks-v1";
const TEMPLATE_VERSION = "se.evaluation.report.v1";

function minimalGraph() {
  return { workflow: { nodes: [], edges: [], playbooks: {} }, tasks: [] };
}

function baseState(runId: string, overrides: Record<string, unknown> = {}) {
  return { run_id: runId, seq: 1, status: "running", tasks: [], tickets: [], ...overrides };
}

function writeState(run: RunDir, overrides: Record<string, unknown> = {}): void {
  writeJson(path.join(run.runDir, "state.json"), baseState(run.runId, overrides));
  writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
}

function defaultEvaluation(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    cycle_id: CYCLE,
    status: "running",
    current_round: 2,
    current_evaluation_id: "eval-0002",
    current_proposal_revision_id: PROPOSAL_REV,
    current_proposal_hash: PROPOSAL_HASH,
    revisions_used: 1,
    max_revisions: 2,
    last_decision_id: "evaldec-0002",
    current_acceptance_id: null,
    waiting_human: null,
    human_decision_ids: [],
    budget_adjustments: [],
    ...overrides,
  };
}

function goalRecord(): Record<string, unknown> {
  return {
    schema_version: "se.evaluation.goal.v1",
    goal_id: "goal-0001",
    idea: "为现有流程增加评价门",
    confirmed_goals: [{ id: "G-01", statement: "方案必须覆盖范围外边界" }],
    scope: { in: ["评价"], out: ["不做界面编辑"] },
    constraints: [{ id: "CON-01", statement: "只读展示" }],
    decision_criteria: [{ id: "DC-01", statement: "阻断项清零" }],
    acceptance_expectations: [{ id: "AE-01", statement: "三席齐全" }],
    clarifications: [],
    open_questions: [],
  };
}

function planRecord(maxRevisions: number): Record<string, unknown> {
  return {
    schema_version: "se.evaluation.plan.v1",
    plan_id: "evalplan-0001",
    policy_version: POLICY_VERSION,
    checklist_version: CHECKLIST_VERSION,
    template_version: TEMPLATE_VERSION,
    max_revisions: maxRevisions,
    seats: [...SEATS],
    severity_levels: ["blocking", "advisory"],
    finding_kinds: ["fixable", "owner_decision"],
    finding_statuses: ["open", "resolved", "withdrawn", "waived"],
    seat_checks: {
      requirement: [{ id: "requirement-01", description: "需求检查" }],
      feasibility: [{ id: "feasibility-01", description: "可行性检查" }],
      delivery: [{ id: "delivery-01", description: "交付检查" }],
    },
  };
}

interface FindingSpec {
  id: string;
  seat: Seat;
  severity?: "blocking" | "advisory";
  kind?: "fixable" | "owner_decision";
  category?: string;
  revision?: string;
  anchor?: string;
  quote?: string;
  claim?: string;
  evidence?: Array<{ source: string; ref: string; quote: string }>;
  rationale?: string;
  missing_material?: string;
  required_change?: string;
  affected_goal_or_rule?: string;
  status?: string;
}

interface FindingRecord {
  id: string;
  seat: Seat;
  severity: "blocking" | "advisory";
  kind: "fixable" | "owner_decision";
  category: string;
  target: { artifact: "proposal"; revision: string; anchor: string; quote: string };
  claim: string;
  evidence: Array<{ source: string; ref: string; quote: string }>;
  rationale: string;
  missing_material: string;
  required_change: string;
  affected_goal_or_rule: string;
  status: string;
}

function finding(spec: FindingSpec): FindingRecord {
  return {
    id: spec.id,
    seat: spec.seat,
    severity: spec.severity ?? "blocking",
    kind: spec.kind ?? "fixable",
    category: spec.category ?? "missing_scope",
    target: {
      artifact: "proposal",
      revision: spec.revision ?? PROPOSAL_REV,
      anchor: spec.anchor ?? "## 章节",
      quote: spec.quote ?? "方案原句",
    },
    claim: spec.claim ?? `claim-${spec.id}`,
    evidence: spec.evidence ?? [{ source: "proposal", ref: `${spec.id}#ref`, quote: `evidence-${spec.id}` }],
    rationale: spec.rationale ?? `rationale-${spec.id}`,
    missing_material: spec.missing_material ?? "",
    required_change: spec.required_change ?? `required-change-${spec.id}`,
    affected_goal_or_rule: spec.affected_goal_or_rule ?? "DC-01",
    status: spec.status ?? "open",
  };
}

interface DecisionSpec {
  evalId?: string;
  round?: number;
  revisionId?: string;
  proposalHash?: string;
  outcome: string;
  ruleId: string;
  reasonCodes: string[];
  openBlocking?: string[];
  advisory?: string[];
  priorResults?: Array<Record<string, unknown>>;
  budget?: { max_revisions: number; revisions_used: number; revisions_remaining: number };
}

function decisionRecord(spec: DecisionSpec): Record<string, unknown> {
  const evalId = spec.evalId ?? "eval-0002";
  const num = Number((evalId.split("-")[1] ?? "2").replace(/[^0-9]/g, "")) || 2;
  return {
    schema_version: "se.evaluation.decision.v1",
    decision_id: `evaldec-${String(num).padStart(4, "0")}`,
    cycle_id: CYCLE,
    evaluation_id: evalId,
    round_no: spec.round ?? 2,
    target: {
      proposal_revision_id: spec.revisionId ?? PROPOSAL_REV,
      content_hash: spec.proposalHash ?? PROPOSAL_HASH,
    },
    policy_version: POLICY_VERSION,
    execution_status: "complete",
    outcome: spec.outcome,
    reason_codes: spec.reasonCodes,
    rule_id: spec.ruleId,
    open_blocking_finding_ids: spec.openBlocking ?? [],
    advisory_finding_ids: spec.advisory ?? [],
    prior_finding_results: spec.priorResults ?? [],
    budget: spec.budget ?? { max_revisions: 2, revisions_used: 1, revisions_remaining: 1 },
    next_action: {
      type: spec.outcome === "pass" ? "accept" : spec.outcome === "revise" ? "revise" : "needs_human",
    },
  };
}

interface EvalFilesOptions {
  evalId?: string;
  round?: number;
  revisionId?: string;
  proposalHash?: string;
  revisionsUsed?: number;
  planMax?: number;
  /** undefined/null 不写 decision.json；string 作为原始文本写入。 */
  decision?: unknown;
  /** undefined 默认写空 findings 的合法评审；null 不写文件；string 作为原始文本写入。 */
  reviews?: Partial<Record<Seat, unknown | string | null>>;
}

function writeEvaluationFiles(run: RunDir, options: EvalFilesOptions = {}): void {
  const evalId = options.evalId ?? "eval-0002";
  const round = options.round ?? 2;
  const revisionId = options.revisionId ?? PROPOSAL_REV;
  const proposalHash = options.proposalHash ?? PROPOSAL_HASH;
  const revisionsUsed = options.revisionsUsed ?? Math.max(0, round - 1);
  const planMax = options.planMax ?? 2;
  const goal = goalRecord();
  const plan = planRecord(planMax);

  writeJson(path.join(run.runDir, "targets", "goal.json"), goal);
  writeText(path.join(run.runDir, "targets", `${revisionId}.md`), `# ${revisionId}\n`);

  const evalDir = path.join(run.runDir, "evaluations", evalId);
  writeJson(path.join(evalDir, "plan.json"), plan);
  writeJson(path.join(evalDir, "request.json"), {
    schema_version: "se.evaluation.request.v1",
    run_id: run.runId,
    evaluation_id: evalId,
    cycle_id: CYCLE,
    round_no: round,
    revisions_used: revisionsUsed,
    template_version: TEMPLATE_VERSION,
    policy_version: POLICY_VERSION,
    checklist_version: CHECKLIST_VERSION,
    goal_ref: { goal_id: "goal-0001", version: GOAL_VERSION, content_hash: GOAL_HASH, path: "targets/goal.json" },
    goal_snapshot: goal,
    plan_ref: { plan_id: "evalplan-0001", policy_version: POLICY_VERSION, content_hash: PLAN_HASH },
    plan,
    proposal: {
      proposal_id: "proposal-0001",
      revision_id: revisionId,
      revision_no: round,
      path: `targets/${revisionId}.md`,
      content_hash: proposalHash,
      full_text: `# ${revisionId}\n`,
    },
    seats: [...SEATS],
    prior_blocking_findings: [],
    author_response: null,
    discussion_open_questions: [],
    revision_request_ref: null,
    author_response_ref: null,
  });
  writeJson(path.join(evalDir, "input-snapshot.json"), {
    schema_version: "se.evaluation.input_snapshot.v1",
    run_id: run.runId,
    evaluation_id: evalId,
    cycle_id: CYCLE,
    round_no: round,
    request_ref: `evaluations/${evalId}/request.json`,
    request_hash: "sha256:reqhash",
    goal_hash: GOAL_HASH,
    plan_hash: PLAN_HASH,
    proposal_revision_id: revisionId,
    proposal_hash: proposalHash,
    prior_findings_hash: "sha256:priorempty",
    author_response_hash: null,
    input_hash: "sha256:inputhash",
  });

  for (const seat of SEATS) {
    const spec = options.reviews?.[seat];
    if (spec === null) continue;
    const reviewPath = path.join(evalDir, "reviews", `${seat}.json`);
    if (typeof spec === "string") {
      writeText(reviewPath, spec);
      continue;
    }
    if (spec !== undefined && (typeof spec !== "object" || Array.isArray(spec))) {
      writeJson(reviewPath, spec);
      continue;
    }
    const data = (spec ?? {}) as Record<string, unknown>;
    writeJson(reviewPath, {
      schema_version: "se.evaluation.review.v1",
      review_id: `${evalId}/${seat}/R${round}`,
      evaluation_id: evalId,
      cycle_id: CYCLE,
      round_no: round,
      seat,
      target: { proposal_revision_id: revisionId, content_hash: proposalHash },
      plan_ref: { plan_id: "evalplan-0001", content_hash: PLAN_HASH },
      status: "complete",
      findings: Array.isArray(data.findings) ? data.findings : [],
      prior_finding_reviews: Array.isArray(data.prior_finding_reviews) ? data.prior_finding_reviews : [],
      notes: [],
    });
  }

  if (options.decision !== undefined && options.decision !== null) {
    const decisionPath = path.join(evalDir, "decision.json");
    if (typeof options.decision === "string") {
      writeText(decisionPath, options.decision);
    } else {
      writeJson(decisionPath, options.decision);
    }
  }
}

function writeEvalFixture(
  run: RunDir,
  evaluation: Record<string, unknown>,
  files: EvalFilesOptions = {},
  stateOverrides: Record<string, unknown> = {},
): void {
  writeState(run, { evaluation, ...stateOverrides });
  writeEvaluationFiles(run, files);
}

function findTestId(id: string, timeout = WAIT): Promise<HTMLElement> {
  return screen.findByTestId(id, {}, { timeout });
}

async function waitAttr(id: string, attr: string, expected: string, timeout = WAIT): Promise<HTMLElement> {
  let matched: HTMLElement | undefined;
  await waitFor(() => {
    matched = screen.getByTestId(id);
    expect(matched.getAttribute(attr)).toBe(expected);
  }, { timeout });
  return matched as HTMLElement;
}

async function waitText(id: string, text: string, timeout = WAIT): Promise<HTMLElement> {
  let matched: HTMLElement | undefined;
  await waitFor(() => {
    matched = screen.getByTestId(id);
    expect(matched.textContent ?? "").toContain(text);
  }, { timeout });
  return matched as HTMLElement;
}

interface FetchCall {
  url: string;
  method: string;
}

function installFetchSpy(): FetchCall[] {
  const calls: FetchCall[] = [];
  const realFetch = globalThis.fetch.bind(globalThis);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    calls.push({ url, method: (init?.method ?? "GET").toUpperCase() });
    return realFetch(input, init);
  });
  return calls;
}

function snapshotTree(root: string): Record<string, string> {
  const result: Record<string, string> = {};
  const walk = (dir: string, rel: string) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      const next = rel ? `${rel}/${entry.name}` : entry.name;
      if (entry.isDirectory()) walk(full, next);
      else result[next] = fs.readFileSync(full, "utf8");
    }
  };
  walk(root, "");
  return result;
}

const passDecision = () => decisionRecord({
  outcome: "pass",
  ruleId: "R4",
  reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
  openBlocking: [],
  advisory: [],
  budget: { max_revisions: 2, revisions_used: 1, revisions_remaining: 1 },
});

describe("evaluation panel core (spec-ui §3.3, PLAN §4)", () => {
  it("shows evaluation-unavailable when state.evaluation is missing while other App panels render", async () => {
    const run = setupRun("se-ui-52a-unavailable-");
    writeState(run, { status: "running" });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("evaluation-panel");
    const unavailable = await waitText("evaluation-unavailable", "unavailable");
    expect(unavailable.textContent ?? "").toContain("unavailable");
    expect(screen.queryByTestId("evaluation-overview")).toBeNull();
    expect(screen.queryByTestId("decision-card")).toBeNull();

    await findTestId("run-banner");
    await findTestId("artifacts-panel");
    await findTestId("changelog-panel");
  });

  it("maps all six known evaluation statuses and degrades an unknown status to dash with warning", async () => {
    const run = setupRun("se-ui-52a-status-");
    const evaluation = defaultEvaluation();
    writeEvalFixture(run, evaluation, { decision: passDecision() });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const overview = await findTestId("evaluation-overview");
    expect(overview.getAttribute("data-status")).toBe("running");

    for (const status of ["pending", "running", "waiting_human", "accepted", "terminated", "execution_failed"]) {
      writeState(run, { evaluation: { ...evaluation, status } });
      const next = await waitAttr("evaluation-overview", "data-status", status);
      expect(next.getAttribute("data-status")).toBe(status);
    }

    writeState(run, { evaluation: { ...evaluation, status: "mystery_status" } });
    const unknown = await waitAttr("evaluation-overview", "data-status", "unknown");
    expect(unknown.textContent ?? "").toContain("—");
    expect(unknown.textContent ?? "").toContain("未知状态值");
  });

  it("refreshes overview and detail when state.evaluation advances on poll", async () => {
    const run = setupRun("se-ui-52a-poll-");
    const eval1 = defaultEvaluation({
      status: "running",
      current_round: 1,
      current_evaluation_id: "eval-0001",
      current_proposal_revision_id: "proposal-0001-r1",
      revisions_used: 0,
      last_decision_id: null,
    });
    writeState(run, { evaluation: eval1 });
    writeEvaluationFiles(run, {
      evalId: "eval-0001",
      round: 1,
      revisionId: "proposal-0001-r1",
      revisionsUsed: 0,
      decision: decisionRecord({
        evalId: "eval-0001",
        round: 1,
        revisionId: "proposal-0001-r1",
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
        budget: { max_revisions: 2, revisions_used: 0, revisions_remaining: 2 },
      }),
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const overview = await findTestId("evaluation-overview");
    expect(overview.getAttribute("data-status")).toBe("running");
    await waitAttr("evaluation-detail", "data-evaluation-id", "eval-0001");
    expect((await findTestId("fact-round")).textContent ?? "").toContain("1");
    expect((await findTestId("evaluation-overview")).textContent ?? "").toMatch(/0\s*\/\s*2/);

    writeEvaluationFiles(run, {
      evalId: "eval-0002",
      round: 2,
      revisionId: PROPOSAL_REV,
      revisionsUsed: 1,
      decision: passDecision(),
    });
    const eval2 = defaultEvaluation({
      status: "waiting_human",
      current_round: 2,
      current_evaluation_id: "eval-0002",
      current_proposal_revision_id: PROPOSAL_REV,
      current_proposal_hash: PROPOSAL_HASH,
      revisions_used: 1,
      max_revisions: 2,
      last_decision_id: "evaldec-0002",
    });
    writeState(run, { evaluation: eval2 });

    await waitAttr("evaluation-overview", "data-status", "waiting_human");
    await waitAttr("evaluation-detail", "data-evaluation-id", "eval-0002");
    expect((await findTestId("fact-round")).textContent ?? "").toContain("2");
    await waitText("evaluation-overview", PROPOSAL_REV);
    expect((await findTestId("evaluation-overview")).textContent ?? "").toMatch(/1\s*\/\s*2/);
    await findTestId("eval-round-eval-0002");
  });

  it("overview shows revision, round, budget progress, Chinese outcome with reason, and no percentages", async () => {
    const run = setupRun("se-ui-52a-overview-");
    const reqF01 = finding({
      id: "eval-0002/requirement/F01",
      seat: "requirement",
      severity: "blocking",
      claim: "缺少范围外边界",
      missing_material: "缺少范围外说明",
    });
    const reqF02 = finding({
      id: "eval-0002/requirement/F02",
      seat: "requirement",
      severity: "advisory",
      kind: "owner_decision",
      category: "scope_choice",
      claim: "建议确认范围取舍",
    });
    writeEvalFixture(run, defaultEvaluation({ status: "running" }), {
      reviews: {
        requirement: { findings: [reqF01, reqF02] },
        feasibility: { findings: [] },
        delivery: { findings: [] },
      },
      decision: decisionRecord({
        outcome: "revise",
        ruleId: "R7",
        reasonCodes: ["REVISE_BLOCKING_FINDINGS"],
        openBlocking: [String(reqF01.id)],
        advisory: [String(reqF02.id)],
        budget: { max_revisions: 2, revisions_used: 1, revisions_remaining: 1 },
      }),
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const overview = await waitText("evaluation-overview", "退回修改");
    const text = overview.textContent ?? "";
    expect(overview.getAttribute("data-status")).toBe("running");
    expect(text).toContain(PROPOSAL_REV);
    expect(text).toMatch(/第\s*2\s*轮|轮次\s*[:：]?\s*2|round\s*2/i);
    expect(text).toMatch(/1\s*\/\s*2/);
    expect(text).toMatch(/(1\s*条[^。]*必须修改|必须修改[^。]*1)/);

    const advisory = await findTestId("evaluation-advisory");
    const warnings = await findTestId("evaluation-warnings");
    expect(advisory).not.toBe(warnings);
    expect(advisory.textContent ?? "").toMatch(/建议|eval-0002\/requirement\/F02|建议确认范围取舍/);

    const panel = await findTestId("evaluation-panel");
    const panelText = panel.textContent ?? "";
    expect(panelText).not.toContain("%");
    expect(panelText).not.toContain("评分");
    expect(panelText).not.toContain("票数");
    expect(panelText).not.toContain("共识");

    const budget = await findTestId("retro-budget");
    const budgetText = budget.textContent ?? "";
    expect(budgetText).toContain("2");
    expect(budgetText).toContain("1");
    expect(budgetText).toMatch(/无|0/);
  });

  it("shows execution_failed reason, never defaults a missing decision to pass, and uses effective budget", async () => {
    const run = setupRun("se-ui-52a-execfailed-");
    const evaluation = defaultEvaluation({
      status: "execution_failed",
      current_round: 2,
      current_evaluation_id: "eval-0002",
      current_proposal_revision_id: PROPOSAL_REV,
      revisions_used: 1,
      max_revisions: 2,
      last_decision_id: null,
      budget_adjustments: [
        { human_decision_id: "hd-0001", extra_revisions: 1, evaluation_id: "eval-0001", at: "2026-12-19T10:00:00Z" },
      ],
      human_decision_ids: ["hd-0001"],
      waiting_human: {
        evaluation_id: "eval-0002",
        round_no: 2,
        reason: "execution_failed",
        reason_codes: [],
        decision_id: null,
        proposal_revision_id: PROPOSAL_REV,
        proposal_hash: PROPOSAL_HASH,
      },
    });
    writeEvalFixture(run, evaluation, {
      evalId: "eval-0002",
      round: 2,
      revisionId: PROPOSAL_REV,
      revisionsUsed: 1,
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("evaluation-overview");
    await waitFor(() => {
      const text = screen.getByTestId("evaluation-overview").textContent ?? "";
      expect(text).toMatch(/评审执行失败/);
      expect(text).toMatch(/尚未.*评价/);
    }, { timeout: WAIT });
    const overviewText = (await findTestId("evaluation-overview")).textContent ?? "";
    expect(overviewText).not.toContain("通过");
    expect(overviewText).toMatch(/1\s*\/\s*3/);

    const decision = await waitAttr("decision-card", "data-outcome", "missing");
    expect(decision.textContent ?? "").toMatch(/not produced|—/);
    expect(decision.textContent ?? "").not.toContain("通过");

    const budget = await findTestId("retro-budget");
    const budgetText = budget.textContent ?? "";
    expect(budgetText).toMatch(/上限[^0-9]{0,8}3|max[^0-9]{0,8}3/i);
    expect(budgetText).toMatch(/已用[^0-9]{0,8}1|used[^0-9]{0,8}1/i);
    expect(budgetText).toMatch(/剩余[^0-9]{0,8}2|remaining[^0-9]{0,8}2/i);
    expect(budgetText).not.toMatch(/上限\s*[:：]?\s*2(?!\d)/);
    expect(budgetText).toContain("hd-0001");
    expect(budgetText).toMatch(/追加|调整|extra/i);
  });

  it("shows frozen evaluation facts in evaluation-detail", async () => {
    const run = setupRun("se-ui-52a-facts-");
    writeEvalFixture(run, defaultEvaluation(), { decision: passDecision() });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitAttr("evaluation-detail", "data-evaluation-id", "eval-0002");
    await findTestId("evaluation-facts");

    const goalFact = await findTestId("fact-goal");
    expect(goalFact.textContent ?? "").toContain(GOAL_VERSION);
    expect(goalFact.textContent ?? "").toContain(GOAL_HASH);

    const proposalFact = await findTestId("fact-proposal");
    expect(proposalFact.textContent ?? "").toContain(PROPOSAL_REV);
    expect(proposalFact.textContent ?? "").toContain(PROPOSAL_HASH);

    const versionsFact = await findTestId("fact-versions");
    const versionsText = versionsFact.textContent ?? "";
    expect(versionsText).toContain(POLICY_VERSION);
    expect(versionsText).toContain(CHECKLIST_VERSION);
    expect(versionsText).toContain(TEMPLATE_VERSION);

    expect((await findTestId("fact-round")).textContent ?? "").toContain("2");
    expect((await findTestId("fact-remaining")).textContent ?? "").toContain("1");
  });

  it("renders three seat review cards in fixed order with counts and full finding fields", async () => {
    const run = setupRun("se-ui-52a-reviews-");
    const reqF01 = {
      id: "eval-0002/requirement/F01",
      seat: "requirement" as const,
      severity: "blocking" as const,
      kind: "fixable" as const,
      category: "missing_scope",
      target: {
        artifact: "proposal",
        revision: PROPOSAL_REV,
        anchor: "## 范围边界 / 数据同步",
        quote: "方案只写了同步频率",
      },
      claim: "缺少范围外边界说明 claim-req-01",
      evidence: [
        { source: "goal", ref: "goal-0001#DC-01", quote: "决策标准引文-01" },
        { source: "proposal", ref: "proposal-0001-r2#scope", quote: "方案原句引文-02" },
      ],
      rationale: "rationale-req-01",
      missing_material: "缺少容量评估与回滚演练记录",
      required_change: "required-change-req-01",
      affected_goal_or_rule: "DC-01",
      status: "open",
    };
    const reqF02 = finding({
      id: "eval-0002/requirement/F02",
      seat: "requirement",
      severity: "advisory",
      kind: "owner_decision",
      category: "scope_choice",
      claim: "claim-req-02",
    });
    const feasF01 = finding({
      id: "eval-0002/feasibility/F01",
      seat: "feasibility",
      severity: "blocking",
      category: "missing_verification",
      claim: "claim-feas-01",
      missing_material: "缺少压测数据",
    });
    writeEvalFixture(run, defaultEvaluation(), {
      // 写入顺序故意打乱；卡片顺序必须仍按固定席位顺序。
      reviews: {
        delivery: { findings: [] },
        feasibility: { findings: [feasF01] },
        requirement: { findings: [reqF01, reqF02] },
      },
      decision: decisionRecord({
        outcome: "revise",
        ruleId: "R7",
        reasonCodes: ["REVISE_BLOCKING_FINDINGS"],
        openBlocking: [reqF01.id, String(feasF01.id)],
        advisory: [String(reqF02.id)],
        budget: { max_revisions: 2, revisions_used: 1, revisions_remaining: 1 },
      }),
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("review-card-requirement");
    await findTestId("review-card-feasibility");
    await findTestId("review-card-delivery");
    const panel = await findTestId("evaluation-panel");
    const cardIds = Array.from(panel.querySelectorAll('[data-testid^="review-card-"]')).map((el) =>
      el.getAttribute("data-testid"),
    );
    expect(cardIds).toEqual(["review-card-requirement", "review-card-feasibility", "review-card-delivery"]);
    for (const seat of SEATS) {
      expect((await findTestId(`review-card-${seat}`)).getAttribute("data-state")).toBe("ok");
    }

    await waitText("review-count-requirement", "2");
    await waitText("review-count-feasibility", "1");
    await waitText("review-count-delivery", "0");

    const findingEl = await findTestId(`finding-${reqF01.id}`);
    expect(screen.queryByTestId(reqF01.id)).toBeNull();
    expect(findingEl.getAttribute("data-severity")).toBe("blocking");
    expect(findingEl.getAttribute("data-kind")).toBe("fixable");
    expect(findingEl.getAttribute("data-status")).toBe("open");
    const findingText = findingEl.textContent ?? "";
    const expectedValues = [
      reqF01.id,
      reqF01.seat,
      "blocking",
      "fixable",
      reqF01.category,
      reqF01.target.anchor,
      reqF01.target.quote,
      reqF01.claim,
      reqF01.evidence[0].source,
      reqF01.evidence[0].ref,
      reqF01.evidence[0].quote,
      reqF01.evidence[1].source,
      reqF01.evidence[1].ref,
      reqF01.evidence[1].quote,
      reqF01.rationale,
      reqF01.missing_material,
      reqF01.required_change,
      reqF01.affected_goal_or_rule,
      reqF01.status,
    ];
    for (const value of expectedValues) {
      expect(findingText, `finding text missing: ${value}`).toContain(value);
    }

    const missing = await waitText(`missing-material-${reqF01.id}`, "需要补充");
    expect(missing.textContent ?? "").toContain("需要补充");
    expect(missing.textContent ?? "").toContain(reqF01.missing_material);

    const advisoryEl = await findTestId(`finding-${reqF02.id}`);
    expect(advisoryEl.getAttribute("data-severity")).toBe("advisory");
    expect(advisoryEl.getAttribute("data-kind")).toBe("owner_decision");

    expect(panel.querySelectorAll("a[href]")).toHaveLength(0);
  });

  it("marks missing review files missing and malformed or non-object reviews unreadable", async () => {
    const run = setupRun("se-ui-52a-review-degrade-");
    writeEvalFixture(run, defaultEvaluation(), {
      reviews: {
        requirement: null,
        feasibility: "{ not valid json",
        delivery: [],
      },
      decision: passDecision(),
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitAttr("review-card-requirement", "data-state", "missing");
    await waitAttr("review-card-feasibility", "data-state", "unreadable");
    await waitAttr("review-card-delivery", "data-state", "unreadable");
    expect(screen.queryAllByTestId(/^finding-/)).toHaveLength(0);
    expect(screen.queryAllByTestId(/^eval-\d{4}\//)).toHaveLength(0);
  });

  it("decision card shows Chinese outcome, rule id, reason codes, open blocking ids and per-seat counts", async () => {
    const run = setupRun("se-ui-52a-decision-revise-");
    const reqF01 = finding({ id: "eval-0002/requirement/F01", seat: "requirement", severity: "blocking" });
    const feasF01 = finding({ id: "eval-0002/feasibility/F01", seat: "feasibility", severity: "blocking" });
    const delF01 = finding({
      id: "eval-0002/delivery/F01",
      seat: "delivery",
      severity: "advisory",
      kind: "owner_decision",
      category: "delivery_gap",
    });
    writeEvalFixture(run, defaultEvaluation(), {
      reviews: {
        requirement: { findings: [reqF01] },
        feasibility: { findings: [feasF01] },
        delivery: { findings: [delF01] },
      },
      decision: decisionRecord({
        outcome: "revise",
        ruleId: "R7",
        reasonCodes: ["REVISE_BLOCKING_FINDINGS"],
        openBlocking: [String(reqF01.id), String(feasF01.id)],
        advisory: [String(delF01.id)],
        budget: { max_revisions: 2, revisions_used: 1, revisions_remaining: 1 },
      }),
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const card = await waitAttr("decision-card", "data-outcome", "revise");
    expect(card.getAttribute("data-rule-id")).toBe("R7");
    const cardText = card.textContent ?? "";
    expect(cardText).toContain("退回修改");
    expect(cardText).toContain("R7");
    expect(cardText).toContain("REVISE_BLOCKING_FINDINGS");
    expect(cardText).not.toContain("%");

    const blocking = await waitText("decision-open-blocking", String(reqF01.id));
    const blockingText = blocking.textContent ?? "";
    expect(blockingText).toContain(String(feasF01.id));
    expect(blockingText).not.toContain(String(delF01.id));

    const counts = await findTestId("decision-counts");
    const countsText = counts.textContent ?? "";
    expect(countsText).toMatch(/(1\s*条[^、，,。]*需求|需求[^0-9]{0,5}1)/);
    expect(countsText).toMatch(/(1\s*条[^、，,。]*技术|技术[^0-9]{0,5}1)/);
    expect(countsText).not.toContain("%");
    expect(countsText).not.toContain("票");
    expect(countsText).not.toContain("共识");
  });

  it("decision card maps needs_human outcome to 等待人工决定", async () => {
    const run = setupRun("se-ui-52a-decision-human-");
    const ownerFinding = finding({
      id: "eval-0002/requirement/F01",
      seat: "requirement",
      severity: "blocking",
      kind: "owner_decision",
      category: "scope_choice",
      claim: "需要人决定范围取舍",
    });
    writeEvalFixture(run, defaultEvaluation(), {
      reviews: {
        requirement: { findings: [ownerFinding] },
        feasibility: { findings: [] },
        delivery: { findings: [] },
      },
      decision: decisionRecord({
        outcome: "needs_human",
        ruleId: "R2",
        reasonCodes: ["HUMAN_OWNER_DECISION"],
        openBlocking: [String(ownerFinding.id)],
        advisory: [],
        budget: { max_revisions: 2, revisions_used: 1, revisions_remaining: 1 },
      }),
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const card = await waitAttr("decision-card", "data-outcome", "needs_human");
    expect(card.getAttribute("data-rule-id")).toBe("R2");
    const text = card.textContent ?? "";
    expect(text).toContain("等待人工决定");
    expect(text).toContain("R2");
    expect(text).toContain("HUMAN_OWNER_DECISION");
    await waitText("evaluation-overview", "等待人工决定");
  });

  it("marks malformed decision JSON unreadable and unknown outcome as unknown with dash warning", async () => {
    const runA = setupRun("se-ui-52a-decision-badjson-");
    writeEvalFixture(runA, defaultEvaluation(), { decision: "{ not valid decision json" });
    const serverA = await startTrackedServer(runA);
    renderApp(serverA.base, { pollIntervalMs: POLL });
    const bad = await waitAttr("decision-card", "data-outcome", "unreadable");
    expect(bad.textContent ?? "").not.toContain("通过");
    cleanup();

    const runB = setupRun("se-ui-52a-decision-unknown-");
    writeEvalFixture(runB, defaultEvaluation(), {
      decision: decisionRecord({
        outcome: "unexpected_outcome",
        ruleId: "R9",
        reasonCodes: ["UNKNOWN_CODE"],
        budget: { max_revisions: 2, revisions_used: 1, revisions_remaining: 1 },
      }),
    });
    const serverB = await startTrackedServer(runB);
    renderApp(serverB.base, { pollIntervalMs: POLL });
    const unknown = await waitAttr("decision-card", "data-outcome", "unknown");
    expect(unknown.textContent ?? "").toContain("—");
    expect(unknown.textContent ?? "").toContain("未知状态值");
    expect(unknown.textContent ?? "").not.toContain("通过");

    await waitFor(() => {
      const overviewText = screen.getByTestId("evaluation-overview").textContent ?? "";
      expect(overviewText).toContain("未知状态值");
      expect(overviewText).not.toContain("正在读取");
    }, { timeout: WAIT });
    const warnings = await waitText("evaluation-warnings", "未知状态值");
    expect(warnings.textContent ?? "").toContain("未知状态值");
  });

  it("shows not evaluated for pending evaluation without evaluation files and no decision card", async () => {
    const run = setupRun("se-ui-52a-pending-");
    const evaluation = defaultEvaluation({
      status: "pending",
      current_round: 0,
      current_evaluation_id: null,
      current_proposal_revision_id: null,
      current_proposal_hash: null,
      revisions_used: 0,
      last_decision_id: null,
    });
    writeState(run, { evaluation });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const overview = await waitAttr("evaluation-overview", "data-status", "pending");
    await waitFor(() => {
      expect(screen.getByTestId("evaluation-overview").textContent ?? "").toContain("not evaluated");
    }, { timeout: WAIT });
    expect(overview.textContent ?? "").not.toContain("%");
    expect(screen.getByTestId("evaluation-panel").textContent ?? "").not.toContain("%");
    expect(screen.queryByTestId("decision-card")).toBeNull();
  });

  it("does not recompute rules: pass/R4 stays 通过 despite a blocking review finding", async () => {
    const run = setupRun("se-ui-52a-no-recompute-");
    const blocking = finding({
      id: "eval-0002/requirement/F01",
      seat: "requirement",
      severity: "blocking",
      claim: "review 仍列出阻断项",
    });
    writeEvalFixture(run, defaultEvaluation(), {
      reviews: {
        requirement: { findings: [blocking] },
        feasibility: { findings: [] },
        delivery: { findings: [] },
      },
      decision: decisionRecord({
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
        openBlocking: [],
        advisory: [],
        budget: { max_revisions: 2, revisions_used: 1, revisions_remaining: 1 },
      }),
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const card = await waitAttr("decision-card", "data-outcome", "pass");
    expect(card.getAttribute("data-rule-id")).toBe("R4");
    const cardText = card.textContent ?? "";
    expect(cardText).toContain("通过");
    expect(cardText).not.toContain("退回修改");
    expect(cardText).not.toContain("等待人工决定");

    const overview = await waitText("evaluation-overview", "通过");
    expect(overview.textContent ?? "").not.toContain("退回修改");

    const findingEl = await findTestId(`finding-${blocking.id}`);
    expect(findingEl.getAttribute("data-severity")).toBe("blocking");
  });

  it("shows retrospective results, new findings and budget with manual adjustments", async () => {
    const run = setupRun("se-ui-52a-retro-");
    const oldReqId = "eval-0001/requirement/F01";
    const oldFeasId = "eval-0001/feasibility/F01";
    const oldDelId = "eval-0001/delivery/F01";
    const newId = "eval-0002/delivery/F01";
    const newFinding = finding({
      id: newId,
      seat: "delivery",
      severity: "advisory",
      kind: "owner_decision",
      category: "delivery_gap",
      claim: "本轮新增建议 claim-new-delivery",
    });
    const evaluation = defaultEvaluation({
      max_revisions: 2,
      revisions_used: 1,
      budget_adjustments: [
        { human_decision_id: "hd-0001", extra_revisions: 1, evaluation_id: "eval-0001", at: "2026-12-19T10:00:00Z" },
      ],
      human_decision_ids: ["hd-0001"],
    });
    writeEvalFixture(run, evaluation, {
      reviews: {
        requirement: {
          findings: [],
          prior_finding_reviews: [
            { finding_id: oldReqId, resolution: "resolved", reason: "已补充范围外说明", evidence: [{ source: "proposal", ref: "r2#scope", quote: "新增范围外章节" }] },
          ],
        },
        feasibility: {
          findings: [],
          prior_finding_reviews: [
            { finding_id: oldFeasId, resolution: "unresolved", reason: "仍缺少回滚演练证据", evidence: [{ source: "proposal", ref: "r2#rollback", quote: "只有概要" }] },
          ],
        },
        delivery: {
          findings: [newFinding],
          prior_finding_reviews: [
            { finding_id: oldDelId, resolution: "withdrawn", reason: "评审确认该意见依据不足", evidence: [{ source: "discussion", ref: "disc-02", quote: "评审撤回说明" }] },
          ],
        },
      },
      decision: decisionRecord({
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
        openBlocking: [],
        advisory: [newId],
        priorResults: [
          { finding_id: oldReqId, seat: "requirement", resolution: "resolved", closed: true, reason: "已补充范围外说明" },
          { finding_id: oldFeasId, seat: "feasibility", resolution: "unresolved", closed: false, reason: "仍缺少回滚演练证据" },
          { finding_id: oldDelId, seat: "delivery", resolution: "withdrawn", closed: true, reason: "评审确认该意见依据不足" },
        ],
        budget: { max_revisions: 3, revisions_used: 1, revisions_remaining: 2 },
      }),
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("retrospective");
    const resolved = await waitText(`retro-result-${oldReqId}`, "已解决");
    expect(resolved.textContent ?? "").toContain("已补充范围外说明");
    const unresolved = await waitText(`retro-result-${oldFeasId}`, "仍未解决");
    expect(unresolved.textContent ?? "").toContain("仍缺少回滚演练证据");
    const withdrawn = await waitText(`retro-result-${oldDelId}`, "撤回");
    expect(withdrawn.textContent ?? "").toContain("评审确认该意见依据不足");

    const newEl = await findTestId(`retro-new-${newId}`);
    expect(newEl.textContent ?? "").toMatch(/新|eval-0002\/delivery\/F01|claim-new-delivery/);
    expect(screen.queryByTestId(`retro-new-${oldReqId}`)).toBeNull();

    const overview = await waitText("evaluation-overview", "通过");
    expect(overview.textContent ?? "").toMatch(/1\s*\/\s*3/);

    const budget = await findTestId("retro-budget");
    const budgetText = budget.textContent ?? "";
    expect(budgetText).toMatch(/上限[^0-9]{0,8}3|max[^0-9]{0,8}3/i);
    expect(budgetText).toMatch(/已用[^0-9]{0,8}1|used[^0-9]{0,8}1/i);
    expect(budgetText).toMatch(/剩余[^0-9]{0,8}2|remaining[^0-9]{0,8}2/i);
    expect(budgetText).toContain("hd-0001");
    expect(budgetText).toMatch(/追加|调整|extra/i);
    expect(budgetText).not.toContain("%");
  });

  it("only reads whitelisted fixed evaluation files and leaves the run tree unchanged", async () => {
    const run = setupRun("se-ui-52a-whitelist-");
    const decoys: Array<[string, string]> = [
      ["project/secret.json", JSON.stringify({ secret: "project" })],
      [".se/secret.json", JSON.stringify({ secret: "dotse" })],
      ["control/done/done-1.json", JSON.stringify({ done: true })],
      ["control/pending-1.json", JSON.stringify({ pending: true })],
      ["evaluations/eval-0002/unknown.json", JSON.stringify({ unknown: true })],
      ["evaluations/eval-0002/extra/secret.json", JSON.stringify({ extra: true })],
      ["evaluations/eval-0002/reviews/other.json", JSON.stringify({ other: true })],
      ["evaluations/other-eval/decision.json", JSON.stringify({ other: true })],
      ["targets/other.json", JSON.stringify({ other: true })],
      ["targets/unknown.txt", "unknown"],
      ["acceptances/readme.md", "not an acceptance record"],
    ];
    for (const [rel, text] of decoys) writeText(path.join(run.runDir, rel), text);
    writeJson(path.join(run.runDir, "acceptances", "acceptance-0001.json"), { acceptance_kind: "auto" });

    const blocking = finding({
      id: "eval-0002/requirement/F01",
      seat: "requirement",
      severity: "blocking",
      claim: "白名单夹具阻断项",
    });
    writeEvalFixture(run, defaultEvaluation(), {
      reviews: {
        requirement: { findings: [blocking] },
        feasibility: { findings: [] },
        delivery: { findings: [] },
      },
      decision: decisionRecord({
        outcome: "revise",
        ruleId: "R7",
        reasonCodes: ["REVISE_BLOCKING_FINDINGS"],
        openBlocking: [String(blocking.id)],
        advisory: [],
        budget: { max_revisions: 2, revisions_used: 1, revisions_remaining: 1 },
      }),
    });

    const before = snapshotTree(run.runDir);
    const calls = installFetchSpy();
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("evaluation-detail");
    await findTestId("review-card-requirement");
    await findTestId("decision-card");
    await findTestId("retrospective");
    await sleep(120);

    expect(calls.length).toBeGreaterThan(0);
    // #52b 周期只读固定历史评价/方案快照（spec-ui §2.2/§3.3）
    const fixedEvalFile = /^evaluations\/eval-\d{4}\/(plan\.json|request\.json|input-snapshot\.json|decision\.json|evaluation\.md|revision-request\.json|author-response\.json|human-decisions\/hd-\d{4}\.(json|md)|reviews\/(requirement|feasibility|delivery)\.json)$/;
    for (const call of calls) {
      expect(call.method, call.url).toBe("GET");
      expect(call.url.startsWith(`${server.base}/data/`), call.url).toBe(true);
      const pathname = new URL(call.url).pathname;
      const rel = decodeURIComponent(pathname.slice("/data/".length)).replace(/\/+$/, "");
      expect(pathname).not.toContain("/project/");
      expect(pathname).not.toContain("/.se/");
      expect(pathname).not.toContain("/data/control/done");

      const baseFileAllowed = ["state.json", "graph.json", "events.jsonl", "layout.json", "manifest.json"].includes(rel);
      const dirAllowed = ["artifacts", "logs", "quarantine"].some((dir) => rel === dir || rel.startsWith(`${dir}/`));
      // #52b 周期只读固定历史方案快照（spec-ui §2.2/§3.3）
      const targetsAllowed = rel === "targets/goal.json" || rel.match(/^targets\/proposal-\d{4}-r\d+\.md$/) !== null;
      const evaluationsAllowed = rel.match(fixedEvalFile) !== null;
      const acceptancesAllowed = rel === "acceptances" || rel.match(/^acceptances\/acceptance-\d{4}\.json$/) !== null;
      const rejectedAllowed = rel === "control/rejected" || rel.startsWith("control/rejected/");
      expect(
        baseFileAllowed || dirAllowed || targetsAllowed || evaluationsAllowed || acceptancesAllowed || rejectedAllowed,
        `request outside fixed whitelist: ${rel}`,
      ).toBe(true);

      expect(rel).not.toContain("unknown.json");
      expect(rel).not.toContain("/extra/");
      expect(rel).not.toContain("other-eval");
      expect(rel).not.toContain("reviews/other");
      expect(rel).not.toContain("targets/other");
      expect(rel).not.toContain("readme.md");
      expect(rel).not.toContain("pending-1.json");
    }

    expect(calls.some((c) => c.url === `${server.base}/data/evaluations/eval-0002/decision.json`)).toBe(true);
    expect(calls.some((c) => c.url === `${server.base}/data/evaluations/eval-0002/request.json`)).toBe(true);
    expect(calls.some((c) => c.url === `${server.base}/data/targets/goal.json`)).toBe(true);

    const after = snapshotTree(run.runDir);
    expect(after).toEqual(before);
  });
});
