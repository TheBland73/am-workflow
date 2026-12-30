import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { createHash } from "node:crypto";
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
type Json = Record<string, unknown>;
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
const GOAL_HASH = `sha256:${"a1".repeat(32)}`;
const R1 = "proposal-0001-r1";
const R2 = "proposal-0001-r2";
const POLICY_VERSION = "se-evaluation-policy-v1";
const CHECKLIST_VERSION = "se-evaluation-checks-v1";
const TEMPLATE_VERSION = "se.evaluation.report.v1";
const PLAN_HASH = "sha256:cc33planhash";

// CRLF 夹具：AcceptanceRecord 的 proposal_hash 必须按 CRLF→LF 归一后的 UTF-8 文本计算。
const R1_TEXT = "# proposal-0001 r1\r\n\r\nR1-TEXT-MARKER\r\n第二行 r1\r\n";
const R2_TEXT = "# proposal-0001 r2\r\n\r\nR2-TEXT-MARKER\r\n第二行 r2\r\n";

function normalizeNewlines(text: string): string {
  return text.replace(/\r\n/g, "\n");
}

function sha256Text(text: string): string {
  return `sha256:${createHash("sha256").update(normalizeNewlines(text), "utf8").digest("hex")}`;
}

const R1_HASH = sha256Text(R1_TEXT);
const R2_HASH = sha256Text(R2_TEXT);

function minimalGraph() {
  return { workflow: { nodes: [], edges: [], playbooks: {} }, tasks: [] };
}

function baseState(runId: string, overrides: Json = {}): Json {
  return { run_id: runId, seq: 1, status: "running", tasks: [], tickets: [], ...overrides };
}

function defaultEvaluation(overrides: Json = {}): Json {
  return {
    cycle_id: CYCLE,
    status: "running",
    current_round: 2,
    current_evaluation_id: "eval-0002",
    current_proposal_revision_id: R2,
    current_proposal_hash: R2_HASH,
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

function goalRecord(): Json {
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

function planRecord(): Json {
  return {
    schema_version: "se.evaluation.plan.v1",
    plan_id: "evalplan-0001",
    policy_version: POLICY_VERSION,
    checklist_version: CHECKLIST_VERSION,
    template_version: TEMPLATE_VERSION,
    max_revisions: 2,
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

function findingRecord(id: string, seat: Seat, overrides: Json = {}): Json {
  return {
    id,
    seat,
    severity: "blocking",
    kind: "owner_decision",
    category: "scope_choice",
    target: {
      artifact: "proposal",
      revision: overrides.revision ?? R2,
      anchor: "## 范围",
      quote: "方案原句",
    },
    claim: `claim-${id}`,
    evidence: [{ source: "proposal", ref: `${id}#ref`, quote: `evidence-${id}` }],
    rationale: `rationale-${id}`,
    missing_material: "",
    required_change: `required-change-${id}`,
    affected_goal_or_rule: "DC-01",
    status: "open",
    ...overrides,
  };
}

interface DecisionSpec {
  evalId: string;
  round: number;
  revisionId: string;
  proposalHash: string;
  outcome: string;
  ruleId: string;
  reasonCodes: string[];
  openBlocking?: string[];
  advisory?: string[];
  budget?: { max_revisions: number; revisions_used: number; revisions_remaining: number };
}

function decisionRecord(spec: DecisionSpec): Json {
  const num = Number((spec.evalId.split("-")[1] ?? "2").replace(/[^0-9]/g, "")) || 2;
  return {
    schema_version: "se.evaluation.decision.v1",
    decision_id: `evaldec-${String(num).padStart(4, "0")}`,
    cycle_id: CYCLE,
    evaluation_id: spec.evalId,
    round_no: spec.round,
    target: { proposal_revision_id: spec.revisionId, content_hash: spec.proposalHash },
    policy_version: POLICY_VERSION,
    execution_status: "complete",
    outcome: spec.outcome,
    reason_codes: spec.reasonCodes,
    rule_id: spec.ruleId,
    open_blocking_finding_ids: spec.openBlocking ?? [],
    advisory_finding_ids: spec.advisory ?? [],
    prior_finding_results: [],
    budget: spec.budget ?? {
      max_revisions: 2,
      revisions_used: Math.max(0, spec.round - 1),
      revisions_remaining: Math.max(0, 2 - Math.max(0, spec.round - 1)),
    },
    next_action: {
      type: spec.outcome === "pass" ? "accept" : spec.outcome === "revise" ? "revise" : "needs_human",
    },
  };
}

function revisionRequestRecord(findingId: string, revisionId: string, proposalHash: string): Json {
  const seat = (findingId.split("/")[1] ?? "feasibility") as Seat;
  return {
    schema_version: "se.evaluation.revision_request.v1",
    request_id: "revreq-0001",
    evaluation_id: "eval-0001",
    cycle_id: CYCLE,
    round_no: 1,
    target: { proposal_revision_id: revisionId, content_hash: proposalHash },
    budget: { max_revisions: 2, revisions_used: 0, revisions_remaining: 2 },
    items: [
      {
        finding_id: findingId,
        seat,
        severity: "blocking",
        kind: "fixable",
        summary: "REVREQ-TOKEN-01 修改摘要",
        evidence: [{ source: "proposal", ref: "r1#scope", quote: "r1 原句" }],
        target: { artifact: "proposal", revision: revisionId, anchor: "## 范围", quote: "方案原句" },
        required_change: "REVREQ-REQUIRED-01",
        resolved_when: "原提出席位复核确认已解决",
        blocking: true,
      },
    ],
  };
}

function authorResponseRecord(findingId: string, newRevisionId: string): Json {
  return {
    schema_version: "se.evaluation.author_response.v1",
    evaluation_id: "eval-0001",
    cycle_id: CYCLE,
    round_no: 1,
    proposal_revision_id: newRevisionId,
    human_decision_id: null,
    items: [
      {
        finding_id: findingId,
        action: "fixed",
        statement: "AUTHOR-TOKEN-01 已补充冲突判定与恢复场景",
        evidence: [{ source: "proposal", ref: `${newRevisionId}#scope`, quote: "AUTHOR-EVIDENCE-01" }],
        change_location: "§3.2 数据同步",
      },
    ],
  };
}

function humanDecisionRecord(overrides: Json = {}): Json {
  return {
    schema_version: "se.evaluation.human_decision.v1",
    human_decision_id: "hd-0001",
    evaluation_id: "eval-0002",
    cycle_id: CYCLE,
    round_no: 2,
    proposal_revision_id: R2,
    proposal_hash: R2_HASH,
    decision: "accept",
    reason: "HD-REASON-0001 已知风险可接受，按条件进入需求阶段",
    required_changes: ["HD-REQ-CHANGE-01"],
    extra_revisions: 0,
    waivers: [],
    conditions: ["HD-REQ-CHANGE-01"],
    automation_decision_id: "evaldec-0002",
    command_file: "11111111-1111-4111-8111-111111111111.json",
    created_at: "2026-12-19T10:00:00Z",
    ...overrides,
  };
}

const HD_MD = [
  "# 人工决定报告",
  "",
  "## 决定",
  "接受（accept）",
  "",
  "## 理由",
  "HD-REPORT-REASON-TOKEN 已知风险可接受",
  "",
  "## 豁免的问题与接受的风险",
  "HD-REPORT-WAIVER-TOKEN 需要下游约束兜底",
  "",
  "## 下游约束",
  "HD-REPORT-DOWNSTREAM-TOKEN 需求阶段补齐验收项",
  "",
  "## 对应自动评价",
  "evaldec-0002",
  "",
].join("\n");

function acceptanceRecord(overrides: Json = {}): Json {
  return {
    schema_version: "se.evaluation.acceptance_record.v1",
    acceptance_id: "acceptance-0001",
    cycle_id: CYCLE,
    evaluation_id: "eval-0002",
    decision_id: "evaldec-0002",
    human_decision_id: null,
    acceptance_kind: "auto",
    proposal_revision_id: R2,
    proposal_hash: R2_HASH,
    proposal_path: `targets/${R2}.md`,
    goal_ref: {
      goal_id: "goal-0001",
      version: GOAL_VERSION,
      content_hash: GOAL_HASH,
      path: "targets/goal.json",
    },
    waived_blocking_findings: [],
    conditions: [],
    advisory_findings: [],
    accepted_at: "2026-12-19T10:10:00Z",
    ...overrides,
  };
}

function reportText(evalId: string, token: string, reportVersion: string | null = TEMPLATE_VERSION): string {
  const lines = ["report_type: evaluation"];
  if (reportVersion !== null) lines.push(`report_version: ${reportVersion}`);
  lines.push(
    `evaluation_id: ${evalId}`,
    "",
    "# 多智能体评价报告",
    "",
    "## 1. 本轮评价是什么",
    "",
    token,
    "",
    "## 2. 自动结论与下一步",
    "",
    "REPORT-END-LINE",
    "",
  );
  return lines.join("\n");
}

interface BaseOptions {
  stateOverrides?: Json;
  manifestTemplateVersion?: string | null;
  includeR1?: boolean;
  includeR2?: boolean;
  writeManifest?: boolean;
}

function writeBase(run: RunDir, evaluation: Json, options: BaseOptions = {}): void {
  writeJson(
    path.join(run.runDir, "state.json"),
    baseState(run.runId, { evaluation, ...(options.stateOverrides ?? {}) }),
  );
  writeJson(path.join(run.runDir, "graph.json"), minimalGraph());
  writeJson(path.join(run.runDir, "targets", "goal.json"), goalRecord());
  if (options.includeR1 !== false) writeText(path.join(run.runDir, "targets", `${R1}.md`), R1_TEXT);
  if (options.includeR2 !== false) writeText(path.join(run.runDir, "targets", `${R2}.md`), R2_TEXT);
  if (options.writeManifest !== false) {
    const evaluationManifest: Json = {
      cycle_id: CYCLE,
      policy_version: POLICY_VERSION,
      checklist_version: CHECKLIST_VERSION,
      max_revisions: 2,
    };
    if (options.manifestTemplateVersion !== null) {
      evaluationManifest.template_version = options.manifestTemplateVersion ?? TEMPLATE_VERSION;
    }
    writeJson(path.join(run.runDir, "manifest.json"), {
      roles: [],
      versions: {},
      evaluation: evaluationManifest,
    });
  }
}

interface HumanDecisionFixture {
  json: Json;
  md?: string | null;
}

interface EvaluationFixture {
  evalId: string;
  round: number;
  revisionId: string;
  proposalHash: string;
  revisionsUsed?: number;
  templateVersion?: string;
  findings?: Partial<Record<Seat, Json[]>>;
  priorReviews?: Partial<Record<Seat, unknown[]>>;
  decision?: Json | null;
  evaluationMd?: string | null;
  revisionRequest?: Json | null;
  authorResponse?: Json | null;
  humanDecisions?: HumanDecisionFixture[];
  requestOverrides?: Json;
  proposalId?: string;
  hiddenReasoning?: string;
}

function writeEvaluation(run: RunDir, spec: EvaluationFixture): void {
  const evalId = spec.evalId;
  const round = spec.round;
  const revisionId = spec.revisionId;
  const proposalHash = spec.proposalHash;
  const revisionsUsed = spec.revisionsUsed ?? Math.max(0, round - 1);
  const templateVersion = spec.templateVersion ?? TEMPLATE_VERSION;
  const proposalText = revisionId === R1 ? R1_TEXT : R2_TEXT;
  const revisionNo = Number(revisionId.split("-r")[1] ?? String(round)) || round;
  const plan = planRecord();
  plan.template_version = templateVersion;
  const evalDir = path.join(run.runDir, "evaluations", evalId);

  writeJson(path.join(evalDir, "plan.json"), plan);
  writeJson(path.join(evalDir, "request.json"), {
    schema_version: "se.evaluation.request.v1",
    run_id: run.runId,
    evaluation_id: evalId,
    cycle_id: CYCLE,
    round_no: round,
    revisions_used: revisionsUsed,
    template_version: templateVersion,
    policy_version: POLICY_VERSION,
    checklist_version: CHECKLIST_VERSION,
    goal_ref: {
      goal_id: "goal-0001",
      version: GOAL_VERSION,
      content_hash: GOAL_HASH,
      path: "targets/goal.json",
    },
    goal_snapshot: goalRecord(),
    plan_ref: { plan_id: "evalplan-0001", policy_version: POLICY_VERSION, content_hash: PLAN_HASH },
    plan,
    proposal: {
      proposal_id: spec.proposalId ?? "proposal-0001",
      revision_id: revisionId,
      revision_no: revisionNo,
      path: `targets/${revisionId}.md`,
      content_hash: proposalHash,
      full_text: proposalText,
    },
    seats: [...SEATS],
    prior_blocking_findings: [],
    author_response: null,
    discussion_open_questions: [],
    revision_request_ref: null,
    author_response_ref: null,
    ...(spec.requestOverrides ?? {}),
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
    const review: Json = {
      schema_version: "se.evaluation.review.v1",
      review_id: `${evalId}/${seat}/R${round}`,
      evaluation_id: evalId,
      cycle_id: CYCLE,
      round_no: round,
      seat,
      target: { proposal_revision_id: revisionId, content_hash: proposalHash },
      plan_ref: { plan_id: "evalplan-0001", content_hash: PLAN_HASH },
      status: "complete",
      findings: spec.findings?.[seat] ?? [],
      prior_finding_reviews: spec.priorReviews?.[seat] ?? [],
      notes: [],
    };
    if (spec.hiddenReasoning) review.hidden_reasoning = spec.hiddenReasoning;
    writeJson(path.join(evalDir, "reviews", `${seat}.json`), review);
  }

  const decision = spec.decision === undefined ? null : spec.decision;
  if (decision !== null) writeJson(path.join(evalDir, "decision.json"), decision);
  if (spec.evaluationMd !== null) {
    writeText(
      path.join(evalDir, "evaluation.md"),
      spec.evaluationMd ?? reportText(evalId, `${evalId.toUpperCase()}-REPORT-TOKEN`),
    );
  }
  if (spec.revisionRequest) {
    writeJson(path.join(evalDir, "revision-request.json"), spec.revisionRequest);
  }
  if (spec.authorResponse) {
    writeJson(path.join(evalDir, "author-response.json"), spec.authorResponse);
  }
  for (const decisionFixture of spec.humanDecisions ?? []) {
    const id = String(decisionFixture.json.human_decision_id);
    writeJson(path.join(evalDir, "human-decisions", `${id}.json`), decisionFixture.json);
    if (decisionFixture.md !== null) {
      writeText(path.join(evalDir, "human-decisions", `${id}.md`), decisionFixture.md ?? HD_MD);
    }
  }
}

function writeAcceptance(run: RunDir, record: Json): void {
  const id = String(record.acceptance_id ?? "acceptance-0001");
  writeJson(path.join(run.runDir, "acceptances", `${id}.json`), record);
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

function contentText(el: HTMLElement): string {
  if (el instanceof HTMLTextAreaElement || el instanceof HTMLInputElement) return el.value;
  return el.textContent ?? "";
}

interface FetchCall {
  url: string;
  method: string;
}

function installFetchSpy(
  override?: (url: string) => Response | null,
): FetchCall[] {
  const calls: FetchCall[] = [];
  const realFetch = globalThis.fetch.bind(globalThis);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    calls.push({ url, method: (init?.method ?? "GET").toUpperCase() });
    const replaced = override ? override(url) : null;
    if (replaced !== null) return replaced;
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

function fullCycleRun(prefix: string): { run: RunDir; findingId: string } {
  const run = setupRun(prefix);
  const e1FindingId = "eval-0001/feasibility/F01";
  const e2FindingId = "eval-0002/requirement/F01";
  const evaluation = defaultEvaluation({
    status: "accepted",
    current_acceptance_id: "acceptance-0001",
    human_decision_ids: ["hd-0001"],
    waiting_human: null,
  });
  writeBase(run, evaluation);
  writeEvaluation(run, {
    evalId: "eval-0001",
    round: 1,
    revisionId: R1,
    proposalHash: R1_HASH,
    revisionsUsed: 0,
    findings: {
      feasibility: [
        findingRecord(e1FindingId, "feasibility", {
          kind: "fixable",
          category: "missing_verification",
          revision: R1,
          claim: "E1-CLAIM-F01",
        }),
      ],
    },
    decision: decisionRecord({
      evalId: "eval-0001",
      round: 1,
      revisionId: R1,
      proposalHash: R1_HASH,
      outcome: "revise",
      ruleId: "R7",
      reasonCodes: ["REVISE_BLOCKING_FINDINGS"],
      openBlocking: [e1FindingId],
      budget: { max_revisions: 2, revisions_used: 0, revisions_remaining: 2 },
    }),
    evaluationMd: reportText("eval-0001", "E1-REPORT-TOKEN"),
    revisionRequest: revisionRequestRecord(e1FindingId, R1, R1_HASH),
    authorResponse: authorResponseRecord(e1FindingId, R2),
  });
  const hd = humanDecisionRecord({
    decision: "accept",
    reason: "HD-REASON-TIMELINE-01",
    required_changes: ["TIMELINE-COND-01"],
    conditions: ["TIMELINE-COND-01"],
    waivers: [
      {
        finding_id: e2FindingId,
        reason: "TIMELINE-WAIVER-REASON",
        accepted_risk: "TIMELINE-WAIVER-RISK",
        conditions: ["TIMELINE-COND-01"],
      },
    ],
  });
  writeEvaluation(run, {
    evalId: "eval-0002",
    round: 2,
    revisionId: R2,
    proposalHash: R2_HASH,
    revisionsUsed: 1,
    findings: {
      requirement: [
        findingRecord(e2FindingId, "requirement", {
          revision: R2,
          claim: "E2-CLAIM-F01",
        }),
      ],
    },
    decision: decisionRecord({
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      outcome: "needs_human",
      ruleId: "R2",
      reasonCodes: ["HUMAN_OWNER_DECISION"],
      openBlocking: [e2FindingId],
      budget: { max_revisions: 2, revisions_used: 1, revisions_remaining: 1 },
    }),
    evaluationMd: reportText("eval-0002", "E2-REPORT-TOKEN"),
    humanDecisions: [{ json: hd, md: HD_MD }],
  });
  writeAcceptance(
    run,
    acceptanceRecord({
      acceptance_kind: "human_waiver",
      human_decision_id: "hd-0001",
      proposal_revision_id: R2,
      proposal_hash: R2_HASH,
      proposal_path: `targets/${R2}.md`,
      waived_blocking_findings: [
        {
          finding_id: e2FindingId,
          seat: "requirement",
          claim: "E2-CLAIM-F01",
          risk: "ACCEPT-RISK-0001",
          reason: "ACCEPT-WAIVER-REASON-0001",
          conditions: ["ACCEPT-WAIVER-COND-0001"],
        },
      ],
      conditions: ["TIMELINE-COND-01", "ACCEPT-WAIVER-COND-0001"],
    }),
  );
  return { run, findingId: e2FindingId };
}

describe("evaluation cycle, decision package, reports and acceptance records (spec-ui §3.3, PLAN §4)", () => {
  it("renders the ordered evaluation cycle, selects frozen previews, and leaves the run tree untouched", async () => {
    const { run } = fullCycleRun("se-ui-52b-cycle-");
    const before = snapshotTree(run.runDir);
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("evaluation-cycle");
    await waitFor(() => {
      expect(screen.queryAllByTestId(/^cycle-item-\d+$/)).toHaveLength(8);
    }, { timeout: WAIT });

    const items = Array.from(screen.queryAllByTestId(/^cycle-item-\d+$/)).sort((a, b) => {
      const ai = Number((a.getAttribute("data-testid") ?? "").split("-")[2]);
      const bi = Number((b.getAttribute("data-testid") ?? "").split("-")[2]);
      return ai - bi;
    });
    expect(items.map((el) => el.getAttribute("data-testid"))).toEqual(
      Array.from({ length: 8 }, (_, index) => `cycle-item-${index}`),
    );
    expect(items.map((el) => el.getAttribute("data-kind"))).toEqual([
      "proposal",
      "evaluation",
      "revision-request",
      "author-response",
      "proposal",
      "evaluation",
      "human-decision",
      "acceptance",
    ]);
    const refs = items.map((el) => el.getAttribute("data-ref") ?? "");
    const refPatterns: RegExp[] = [
      /proposal-0001-r1/,
      /eval-0001/,
      /(eval-0001|revreq-0001|revision-request)/,
      /(eval-0001|author-response)/,
      /proposal-0001-r2/,
      /eval-0002/,
      /hd-0001/,
      /acceptance-0001/,
    ];
    refPatterns.forEach((pattern, index) => {
      expect(refs[index], `cycle-item-${index} data-ref`).toMatch(pattern);
    });

    const select = async (index: number, expected: RegExp, absent?: string) => {
      fireEvent.click(screen.getByTestId(`cycle-item-${index}`));
      await waitFor(() => {
        expect(screen.getByTestId(`cycle-item-${index}`).getAttribute("data-selected")).toBe("true");
      }, { timeout: WAIT });
      await waitFor(() => {
        const preview = screen.getByTestId("cycle-preview");
        const text = preview.textContent ?? "";
        expect(text, `preview for cycle-item-${index}`).toMatch(expected);
        if (absent !== undefined) expect(text).not.toContain(absent);
      }, { timeout: WAIT });
    };

    await select(0, /R1-TEXT-MARKER/, "R2-TEXT-MARKER");
    await select(1, /E1-REPORT-TOKEN|evaldec-0001/);
    await select(2, /REVREQ-TOKEN-01/);
    await select(3, /AUTHOR-TOKEN-01/);
    await select(4, /R2-TEXT-MARKER/, "R1-TEXT-MARKER");
    await select(5, /E2-REPORT-TOKEN|evaldec-0002/);
    await select(6, /HD-REPORT-REASON-TOKEN|HD-REASON-TIMELINE-01/);
    await select(7, /acceptance-0001/);

    await sleep(60);
    expect(snapshotTree(run.runDir)).toEqual(before);
  });

  it("shows the waiting_human decision package with automatic decision, HumanDecision fields, waivers and downstream constraints", async () => {
    const run = setupRun("se-ui-52b-package-");
    const findingId = "eval-0002/requirement/F01";
    const commandFile = "22222222-2222-4222-8222-222222222222.json";
    const hd = humanDecisionRecord({
      decision: "accept",
      reason: "PKG-REASON-0001 接受已知风险",
      required_changes: ["PKG-REQ-CHANGE-01", "PKG-REQ-CHANGE-02"],
      extra_revisions: 0,
      conditions: ["PKG-REQ-CHANGE-01", "PKG-REQ-CHANGE-02"],
      waivers: [
        {
          finding_id: findingId,
          reason: "PKG-WAIVER-REASON-01",
          accepted_risk: "PKG-WAIVER-RISK-01",
          conditions: ["PKG-WAIVER-COND-01", "PKG-WAIVER-COND-02"],
        },
      ],
      automation_decision_id: "evaldec-0002",
      command_file: commandFile,
    });
    const evaluation = defaultEvaluation({
      status: "waiting_human",
      waiting_human: {
        evaluation_id: "eval-0002",
        round_no: 2,
        reason: "needs_human",
        reason_codes: ["HUMAN_OWNER_DECISION"],
        decision_id: "evaldec-0002",
        proposal_revision_id: R2,
        proposal_hash: R2_HASH,
      },
      human_decision_ids: ["hd-0001"],
      current_acceptance_id: null,
    });
    writeBase(run, evaluation);
    writeEvaluation(run, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      findings: {
        requirement: [findingRecord(findingId, "requirement", { claim: "PKG-CLAIM-F01" })],
      },
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "needs_human",
        ruleId: "R2",
        reasonCodes: ["HUMAN_OWNER_DECISION"],
        openBlocking: [findingId],
      }),
      humanDecisions: [{ json: hd, md: HD_MD }],
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const pkg = await findTestId("decision-package");
    const outcomeEl = pkg.matches("[data-outcome]") ? pkg : pkg.querySelector("[data-outcome]");
    expect(outcomeEl, "decision-package must expose automatic outcome").not.toBeNull();
    expect(outcomeEl?.getAttribute("data-outcome")).toBe("needs_human");
    const ruleEl = pkg.matches("[data-rule-id]") ? pkg : pkg.querySelector("[data-rule-id]");
    expect(ruleEl, "decision-package must expose automatic rule id").not.toBeNull();
    expect(ruleEl?.getAttribute("data-rule-id")).toBe("R2");
    const pkgText = pkg.textContent ?? "";
    expect(pkgText).toContain("等待人工决定");
    expect(pkgText).toContain("HUMAN_OWNER_DECISION");

    const hdEl = await findTestId("human-decision-hd-0001");
    expect(hdEl.getAttribute("data-decision")).toBe("accept");
    const hdText = hdEl.textContent ?? "";
    for (const expected of [
      "PKG-REASON-0001",
      "PKG-REQ-CHANGE-01",
      "PKG-REQ-CHANGE-02",
      "PKG-WAIVER-REASON-01",
      "PKG-WAIVER-RISK-01",
      "PKG-WAIVER-COND-01",
      "PKG-WAIVER-COND-02",
      "evaldec-0002",
      commandFile,
    ]) {
      expect(hdText, `human decision text missing ${expected}`).toContain(expected);
    }
    expect(hdText).toMatch(/extra_revisions|追加|额外/);
    expect(hdText).toContain("0");

    const waiver = await findTestId(`waiver-${findingId}`);
    const waiverText = waiver.textContent ?? "";
    expect(waiverText).toContain("PKG-WAIVER-REASON-01");
    expect(waiverText).toContain("PKG-WAIVER-RISK-01");
    expect(waiverText).toContain("PKG-WAIVER-COND-01");
    expect(waiverText).toContain("PKG-WAIVER-COND-02");

    const downstream = await findTestId("downstream-constraints");
    const downstreamText = downstream.textContent ?? "";
    expect(downstreamText).toContain("PKG-REQ-CHANGE-01");
    expect(downstreamText).toContain("PKG-REQ-CHANGE-02");
    expect(downstreamText).toContain("PKG-WAIVER-COND-01");
  });

  it("shows only the automatic decision in decision-package when no HumanDecision exists", async () => {
    const run = setupRun("se-ui-52b-no-hd-");
    const findingId = "eval-0002/requirement/F01";
    const evaluation = defaultEvaluation({
      status: "waiting_human",
      waiting_human: {
        evaluation_id: "eval-0002",
        round_no: 2,
        reason: "needs_human",
        reason_codes: ["HUMAN_OWNER_DECISION"],
        decision_id: "evaldec-0002",
        proposal_revision_id: R2,
        proposal_hash: R2_HASH,
      },
      human_decision_ids: [],
      current_acceptance_id: null,
    });
    writeBase(run, evaluation);
    writeEvaluation(run, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      findings: {
        requirement: [findingRecord(findingId, "requirement")],
      },
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "needs_human",
        ruleId: "R2",
        reasonCodes: ["HUMAN_OWNER_DECISION"],
        openBlocking: [findingId],
      }),
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const pkg = await findTestId("decision-package");
    const outcomeEl = pkg.matches("[data-outcome]") ? pkg : pkg.querySelector("[data-outcome]");
    expect(outcomeEl?.getAttribute("data-outcome")).toBe("needs_human");
    const ruleEl = pkg.matches("[data-rule-id]") ? pkg : pkg.querySelector("[data-rule-id]");
    expect(ruleEl?.getAttribute("data-rule-id")).toBe("R2");
    expect(screen.queryAllByTestId(/^human-decision-/)).toHaveLength(0);
    expect(screen.queryAllByTestId(/^waiver-/)).toHaveLength(0);
    expect(screen.queryByTestId("human-decision-hd-0001")).toBeNull();
  });

  it("shows 尚无接受记录 when the acceptances directory is missing or empty", async () => {
    const runA = setupRun("se-ui-52b-acc-missing-");
    writeBase(runA, defaultEvaluation());
    writeEvaluation(runA, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
      }),
    });
    const serverA = await startTrackedServer(runA);
    renderApp(serverA.base, { pollIntervalMs: POLL });
    const panelA = await findTestId("acceptances-panel");
    await waitText("acceptances-panel", "尚无接受记录");
    expect(panelA.textContent ?? "").toContain("尚无接受记录");
    expect(panelA.textContent ?? "").not.toContain("可进入 requirement");
    cleanup();

    const runB = setupRun("se-ui-52b-acc-empty-");
    fs.mkdirSync(path.join(runB.runDir, "acceptances"), { recursive: true });
    writeBase(runB, defaultEvaluation());
    writeEvaluation(runB, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
      }),
    });
    const serverB = await startTrackedServer(runB);
    renderApp(serverB.base, { pollIntervalMs: POLL });
    const panelB = await findTestId("acceptances-panel");
    await waitText("acceptances-panel", "尚无接受记录");
    expect(panelB.textContent ?? "").toContain("尚无接受记录");
  });

  it("marks a valid auto AcceptanceRecord and a valid human_waiver record with waiver details as consumable", async () => {
    // 子场景 A：auto 接受记录，CRLF 归一后的哈希匹配 R2。
    const runA = setupRun("se-ui-52b-acc-auto-");
    const evaluationA = defaultEvaluation({
      status: "accepted",
      current_acceptance_id: "acceptance-0001",
      current_proposal_revision_id: R2,
      current_proposal_hash: R2_HASH,
    });
    writeBase(runA, evaluationA);
    writeEvaluation(runA, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
      }),
    });
    writeAcceptance(runA, acceptanceRecord());
    const serverA = await startTrackedServer(runA);
    renderApp(serverA.base, { pollIntervalMs: POLL });

    await findTestId("acceptances-panel");
    const autoEl = await waitAttr("acceptance-acceptance-0001", "data-valid", "true");
    expect(autoEl.getAttribute("data-kind")).toBe("auto");
    const autoText = autoEl.textContent ?? "";
    expect(autoText).toContain("可进入 requirement");
    expect(autoText).toContain(R2);
    expect(autoText).not.toContain("失效");
    expect(autoText).not.toContain("不可消费");
    cleanup();

    // 子场景 B：human_waiver 接受记录，展示豁免问题、风险与下游条件。
    const runB = setupRun("se-ui-52b-acc-waiver-");
    const findingId = "eval-0002/requirement/F01";
    const evaluationB = defaultEvaluation({
      status: "accepted",
      current_acceptance_id: "acceptance-0001",
      current_proposal_revision_id: R2,
      current_proposal_hash: R2_HASH,
      human_decision_ids: ["hd-0001"],
    });
    writeBase(runB, evaluationB);
    writeEvaluation(runB, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      findings: {
        requirement: [findingRecord(findingId, "requirement", { claim: "ACC-WAIVER-CLAIM-01" })],
      },
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "needs_human",
        ruleId: "R2",
        reasonCodes: ["HUMAN_OWNER_DECISION"],
        openBlocking: [findingId],
      }),
      humanDecisions: [
        {
          json: humanDecisionRecord({
            waivers: [
              {
                finding_id: findingId,
                reason: "ACC-WAIVER-REASON-01",
                accepted_risk: "ACC-WAIVER-RISK-01",
                conditions: ["ACC-WAIVER-COND-01"],
              },
            ],
            required_changes: ["ACC-COND-01"],
            conditions: ["ACC-COND-01"],
          }),
          md: HD_MD,
        },
      ],
    });
    writeAcceptance(
      runB,
      acceptanceRecord({
        acceptance_kind: "human_waiver",
        human_decision_id: "hd-0001",
        waived_blocking_findings: [
          {
            finding_id: findingId,
            seat: "requirement",
            claim: "ACC-WAIVER-CLAIM-01",
            risk: "ACC-WAIVER-RISK-01",
            reason: "ACC-WAIVER-REASON-01",
            conditions: ["ACC-WAIVER-COND-01"],
          },
        ],
        conditions: ["ACC-COND-01"],
        advisory_findings: [],
      }),
    );
    const serverB = await startTrackedServer(runB);
    renderApp(serverB.base, { pollIntervalMs: POLL });

    await findTestId("acceptances-panel");
    const waiverEl = await waitAttr("acceptance-acceptance-0001", "data-valid", "true");
    expect(waiverEl.getAttribute("data-kind")).toBe("human_waiver");
    const waiverText = waiverEl.textContent ?? "";
    expect(waiverText).toContain("可进入 requirement");
    expect(waiverText).toContain(R2);
    expect(waiverText).toContain("ACC-COND-01");

    const waiverItem = await findTestId(`acceptance-waiver-${findingId}`);
    const waiverItemText = waiverItem.textContent ?? "";
    expect(waiverItemText).toContain("ACC-WAIVER-CLAIM-01");
    expect(waiverItemText).toContain("ACC-WAIVER-RISK-01");
    expect(waiverItemText).toContain("ACC-WAIVER-REASON-01");
    expect(waiverItemText).toContain("ACC-WAIVER-COND-01");
  });

  it("marks AcceptanceRecords with missing fields or an illegal acceptance_kind as invalid", async () => {
    // 缺字段：缺少 proposal_hash 与 conditions。
    const runA = setupRun("se-ui-52b-acc-missing-field-");
    const evaluationA = defaultEvaluation({ status: "accepted", current_acceptance_id: "acceptance-0001" });
    writeBase(runA, evaluationA);
    writeEvaluation(runA, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
      }),
    });
    const missingField = acceptanceRecord();
    delete missingField.proposal_hash;
    delete missingField.conditions;
    writeAcceptance(runA, missingField);
    const serverA = await startTrackedServer(runA);
    renderApp(serverA.base, { pollIntervalMs: POLL });
    const elA = await waitAttr("acceptance-acceptance-0001", "data-valid", "false");
    const textA = elA.textContent ?? "";
    expect(textA).toMatch(/失效|不可消费/);
    expect(textA).not.toContain("可进入 requirement");
    cleanup();

    // 非法 acceptance_kind。
    const runB = setupRun("se-ui-52b-acc-bad-kind-");
    const evaluationB = defaultEvaluation({ status: "accepted", current_acceptance_id: "acceptance-0001" });
    writeBase(runB, evaluationB);
    writeEvaluation(runB, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
      }),
    });
    writeAcceptance(runB, acceptanceRecord({ acceptance_kind: "bogus_kind" }));
    const serverB = await startTrackedServer(runB);
    renderApp(serverB.base, { pollIntervalMs: POLL });
    const elB = await waitAttr("acceptance-acceptance-0001", "data-valid", "false");
    const textB = elB.textContent ?? "";
    expect(textB).toMatch(/失效|不可消费/);
    expect(textB).not.toContain("可进入 requirement");
  });

  it("marks an AcceptanceRecord invalid when proposal_hash does not match the targets snapshot", async () => {
    const run = setupRun("se-ui-52b-acc-hash-");
    const evaluation = defaultEvaluation({
      status: "accepted",
      current_acceptance_id: "acceptance-0001",
      current_proposal_revision_id: R2,
      current_proposal_hash: R2_HASH,
    });
    writeBase(run, evaluation);
    writeEvaluation(run, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
      }),
    });
    writeAcceptance(run, acceptanceRecord({ proposal_hash: `sha256:${"0".repeat(64)}` }));
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const el = await waitAttr("acceptance-acceptance-0001", "data-valid", "false");
    const text = el.textContent ?? "";
    expect(text).toMatch(/失效|不可消费/);
    expect(text).not.toContain("可进入 requirement");
  });

  it("marks an AcceptanceRecord for an old revision invalid when state or a later request shows a newer revision", async () => {
    // 子场景 A：记录指向 r1，但 state 已指向 r2。
    const runA = setupRun("se-ui-52b-acc-stale-state-");
    const evaluationA = defaultEvaluation({
      status: "accepted",
      current_acceptance_id: "acceptance-0001",
      current_proposal_revision_id: R2,
      current_proposal_hash: R2_HASH,
    });
    writeBase(runA, evaluationA);
    writeEvaluation(runA, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
      }),
    });
    writeAcceptance(
      runA,
      acceptanceRecord({
        proposal_revision_id: R1,
        proposal_hash: R1_HASH,
        proposal_path: `targets/${R1}.md`,
      }),
    );
    const serverA = await startTrackedServer(runA);
    renderApp(serverA.base, { pollIntervalMs: POLL });
    const elA = await waitAttr("acceptance-acceptance-0001", "data-valid", "false");
    const textA = elA.textContent ?? "";
    expect(textA).toMatch(/失效|不可消费/);
    expect(textA).not.toContain("可进入 requirement");
    cleanup();

    // 子场景 B：state 仍指向 r1，但当前评价请求显示更高 revision_no（r2）。
    const runB = setupRun("se-ui-52b-acc-stale-request-");
    const evaluationB = defaultEvaluation({
      status: "accepted",
      current_acceptance_id: "acceptance-0001",
      current_proposal_revision_id: R1,
      current_proposal_hash: R1_HASH,
      current_round: 2,
      current_evaluation_id: "eval-0002",
    });
    writeBase(runB, evaluationB);
    writeEvaluation(runB, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
      }),
    });
    writeAcceptance(
      runB,
      acceptanceRecord({
        proposal_revision_id: R1,
        proposal_hash: R1_HASH,
        proposal_path: `targets/${R1}.md`,
      }),
    );
    const serverB = await startTrackedServer(runB);
    renderApp(serverB.base, { pollIntervalMs: POLL });
    const elB = await waitAttr("acceptance-acceptance-0001", "data-valid", "false");
    const textB = elB.textContent ?? "";
    expect(textB).toMatch(/失效|不可消费/);
    expect(textB).not.toContain("可进入 requirement");
  });

  it("renders evaluation.md verbatim with data-state ok when report_version matches the frozen template version", async () => {
    const run = setupRun("se-ui-52b-report-ok-");
    const report = reportText("eval-0002", "REPORT-OK-TOKEN-52B");
    writeBase(run, defaultEvaluation());
    writeEvaluation(run, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
      }),
      evaluationMd: report,
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const reportEl = await waitAttr("evaluation-report", "data-state", "ok");
    const textEl = await findTestId("evaluation-report-text");
    expect(contentText(textEl)).toBe(report);
    expect(screen.queryByTestId("report-version-error")).toBeNull();
    expect(reportEl.textContent ?? "").toContain("REPORT-OK-TOKEN-52B");
  });

  it("shows report-version-error for mismatched or missing report_version while still rendering the raw report", async () => {
    const runA = setupRun("se-ui-52b-report-version-mismatch-");
    const mismatch = reportText("eval-0002", "REPORT-V2-TOKEN-52B", "se.evaluation.report.v2");
    writeBase(runA, defaultEvaluation());
    writeEvaluation(runA, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
      }),
      evaluationMd: mismatch,
    });
    const serverA = await startTrackedServer(runA);
    renderApp(serverA.base, { pollIntervalMs: POLL });
    await findTestId("report-version-error");
    const textA = await findTestId("evaluation-report-text");
    expect(contentText(textA)).toBe(mismatch);
    cleanup();

    const runB = setupRun("se-ui-52b-report-version-missing-");
    const missingVersion = reportText("eval-0002", "REPORT-NOVERSION-TOKEN-52B", null);
    writeBase(runB, defaultEvaluation());
    writeEvaluation(runB, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
      }),
      evaluationMd: missingVersion,
    });
    const serverB = await startTrackedServer(runB);
    renderApp(serverB.base, { pollIntervalMs: POLL });
    await findTestId("report-version-error");
    const textB = await findTestId("evaluation-report-text");
    expect(contentText(textB)).toBe(missingVersion);
    expect(contentText(textB)).not.toContain("report_version");
  });

  it("degrades evaluation-report to missing when the file is absent and unreadable when the fetch fails", async () => {
    const runA = setupRun("se-ui-52b-report-missing-");
    writeBase(runA, defaultEvaluation());
    writeEvaluation(runA, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
      }),
      evaluationMd: null,
    });
    const serverA = await startTrackedServer(runA);
    renderApp(serverA.base, { pollIntervalMs: POLL });
    await waitAttr("evaluation-report", "data-state", "missing");
    expect(screen.queryByTestId("report-version-error")).toBeNull();
    cleanup();

    const runB = setupRun("se-ui-52b-report-500-");
    writeBase(runB, defaultEvaluation());
    writeEvaluation(runB, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
      }),
    });
    const serverB = await startTrackedServer(runB);
    installFetchSpy((url) => {
      if (new URL(url).pathname === "/data/evaluations/eval-0002/evaluation.md") {
        return new Response(
          JSON.stringify({ ok: false, error: { code: "WRITE_FAILED", message: "could not read file" } }),
          { status: 500, headers: { "Content-Type": "application/json" } },
        );
      }
      return null;
    });
    renderApp(serverB.base, { pollIntervalMs: POLL });
    await waitAttr("evaluation-report", "data-state", "unreadable");
  });

  it("renders a valid hd-NNNN.md verbatim and flags missing title or sections with hd-report-error", async () => {
    const validSetup = (prefix: string, md: string | null) => {
      const run = setupRun(prefix);
      const evaluation = defaultEvaluation({
        status: "accepted",
        current_acceptance_id: null,
        human_decision_ids: ["hd-0001"],
      });
      writeBase(run, evaluation);
      writeEvaluation(run, {
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        decision: decisionRecord({
          evalId: "eval-0002",
          round: 2,
          revisionId: R2,
          proposalHash: R2_HASH,
          outcome: "needs_human",
          ruleId: "R2",
          reasonCodes: ["HUMAN_OWNER_DECISION"],
        }),
        humanDecisions: [{ json: humanDecisionRecord(), md }],
      });
      return run;
    };

    // 合法五节与固定标题：原文逐字。
    const runA = validSetup("se-ui-52b-hd-ok-", HD_MD);
    const serverA = await startTrackedServer(runA);
    renderApp(serverA.base, { pollIntervalMs: POLL });
    const hdEl = await findTestId("hd-report-hd-0001");
    expect(contentText(hdEl)).toBe(HD_MD);
    expect(screen.queryByTestId("hd-report-error-hd-0001")).toBeNull();
    cleanup();

    // 缺一节。
    const missingSection = HD_MD.replace("## 下游约束\nHD-REPORT-DOWNSTREAM-TOKEN 需求阶段补齐验收项\n", "");
    const runB = validSetup("se-ui-52b-hd-missing-section-", missingSection);
    const serverB = await startTrackedServer(runB);
    renderApp(serverB.base, { pollIntervalMs: POLL });
    await findTestId("hd-report-error-hd-0001");
    cleanup();

    // 缺标题。
    const missingTitle = HD_MD.replace("# 人工决定报告\n", "");
    const runC = validSetup("se-ui-52b-hd-missing-title-", missingTitle);
    const serverC = await startTrackedServer(runC);
    renderApp(serverC.base, { pollIntervalMs: POLL });
    await findTestId("hd-report-error-hd-0001");
  });

  it("degrades gracefully when hd-NNNN.md is missing or unreadable without crashing the evaluation panel", async () => {
    // 文件缺失。
    const runA = setupRun("se-ui-52b-hd-missing-file-");
    const evaluationA = defaultEvaluation({
      status: "accepted",
      current_acceptance_id: null,
      human_decision_ids: ["hd-0001"],
    });
    writeBase(runA, evaluationA);
    writeEvaluation(runA, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "needs_human",
        ruleId: "R2",
        reasonCodes: ["HUMAN_OWNER_DECISION"],
      }),
      humanDecisions: [{ json: humanDecisionRecord(), md: null }],
    });
    const serverA = await startTrackedServer(runA);
    renderApp(serverA.base, { pollIntervalMs: POLL });
    await findTestId("evaluation-panel");
    await findTestId("decision-package");
    await findTestId("human-decision-hd-0001");
    await sleep(80);
    expect(screen.getByTestId("app")).toBeTruthy();
    cleanup();

    // 报告不可读（fetch 500）。
    const runB = setupRun("se-ui-52b-hd-500-");
    const evaluationB = defaultEvaluation({
      status: "accepted",
      current_acceptance_id: null,
      human_decision_ids: ["hd-0001"],
    });
    writeBase(runB, evaluationB);
    writeEvaluation(runB, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "needs_human",
        ruleId: "R2",
        reasonCodes: ["HUMAN_OWNER_DECISION"],
      }),
      humanDecisions: [{ json: humanDecisionRecord(), md: HD_MD }],
    });
    const serverB = await startTrackedServer(runB);
    installFetchSpy((url) => {
      if (new URL(url).pathname === "/data/evaluations/eval-0002/human-decisions/hd-0001.md") {
        return new Response(
          JSON.stringify({ ok: false, error: { code: "WRITE_FAILED", message: "could not read file" } }),
          { status: 500, headers: { "Content-Type": "application/json" } },
        );
      }
      return null;
    });
    renderApp(serverB.base, { pollIntervalMs: POLL });
    await findTestId("decision-package");
    await findTestId("human-decision-hd-0001");
    await sleep(80);
    expect(screen.getByTestId("app")).toBeTruthy();
  });

  it("keeps the automatic decision alongside human waiver and acceptance, with no percentages or hidden reasoning", async () => {
    const run = setupRun("se-ui-52b-coexist-");
    const findingId = "eval-0002/requirement/F01";
    const evaluation = defaultEvaluation({
      status: "accepted",
      current_acceptance_id: "acceptance-0001",
      human_decision_ids: ["hd-0001"],
      current_proposal_revision_id: R2,
      current_proposal_hash: R2_HASH,
    });
    writeBase(run, evaluation);
    writeEvaluation(run, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      findings: {
        requirement: [
          findingRecord(findingId, "requirement", { claim: "AUTO-CLAIM-01" }),
          findingRecord("eval-0002/delivery/F01", "delivery", {
            severity: "advisory",
            kind: "owner_decision",
            category: "delivery_gap",
            claim: "ADVISORY-CLAIM-01",
          }),
        ],
      },
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "revise",
        ruleId: "R7",
        reasonCodes: ["REVISE_BLOCKING_FINDINGS"],
        openBlocking: [findingId],
        advisory: ["eval-0002/delivery/F01"],
      }),
      humanDecisions: [
        {
          json: humanDecisionRecord({
            decision: "accept",
            reason: "COEXIST-HD-REASON-01",
            required_changes: ["COEXIST-COND-01"],
            conditions: ["COEXIST-COND-01"],
            waivers: [
              {
                finding_id: findingId,
                reason: "COEXIST-WAIVER-REASON-01",
                accepted_risk: "COEXIST-WAIVER-RISK-01",
                conditions: ["COEXIST-COND-01"],
              },
            ],
          }),
          md: HD_MD,
        },
      ],
      hiddenReasoning: "HIDDEN-COT-MARKER-52B",
    });
    writeAcceptance(
      run,
      acceptanceRecord({
        acceptance_kind: "human_waiver",
        human_decision_id: "hd-0001",
        waived_blocking_findings: [
          {
            finding_id: findingId,
            seat: "requirement",
            claim: "AUTO-CLAIM-01",
            risk: "COEXIST-WAIVER-RISK-01",
            reason: "COEXIST-WAIVER-REASON-01",
            conditions: ["COEXIST-COND-01"],
          },
        ],
        conditions: ["COEXIST-COND-01"],
      }),
    );
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    const pkg = await findTestId("decision-package");
    const outcomeEl = pkg.matches("[data-outcome]") ? pkg : pkg.querySelector("[data-outcome]");
    expect(outcomeEl?.getAttribute("data-outcome")).toBe("revise");
    expect(pkg.textContent ?? "").toContain("退回修改");
    expect(pkg.textContent ?? "").toContain("R7");
    expect(pkg.textContent ?? "").toContain("REVISE_BLOCKING_FINDINGS");
    const ruleEl = pkg.matches("[data-rule-id]") ? pkg : pkg.querySelector("[data-rule-id]");
    expect(ruleEl?.getAttribute("data-rule-id")).toBe("R7");

    const hdEl = await findTestId("human-decision-hd-0001");
    expect(hdEl.getAttribute("data-decision")).toBe("accept");
    await findTestId(`waiver-${findingId}`);

    const accEl = await waitAttr("acceptance-acceptance-0001", "data-valid", "true");
    expect(accEl.textContent ?? "").toContain("可进入 requirement");

    const panelText = (await findTestId("evaluation-panel")).textContent ?? "";
    expect(panelText).not.toContain("%");
    expect(panelText).not.toContain("评分");
    expect(panelText).not.toContain("票数");
    expect(panelText).not.toContain("共识");
    expect(panelText).not.toContain("HIDDEN-COT-MARKER-52B");
    expect((await findTestId("decision-package")).textContent ?? "").not.toContain("HIDDEN-COT-MARKER-52B");
    expect((await findTestId("acceptances-panel")).textContent ?? "").not.toContain("%");
  });

  it("only requests whitelisted GET data paths and leaves the run tree byte-identical", async () => {
    const { run } = fullCycleRun("se-ui-52b-whitelist-");
    const uuid = "33333333-3333-4333-8333-333333333333";
    const decoys: Array<[string, string]> = [
      ["project/secret.json", JSON.stringify({ secret: "project" })],
      [".se/secret.json", JSON.stringify({ secret: "dotse" })],
      ["control/done/done-1.json", JSON.stringify({ done: true })],
      [`control/${uuid}.json`, JSON.stringify({ pending: true })],
      ["evaluations/eval-0002/unknown.json", JSON.stringify({ unknown: true })],
      ["evaluations/eval-0002/extra/secret.json", JSON.stringify({ extra: true })],
      ["evaluations/eval-0002/reviews/other.json", JSON.stringify({ other: true })],
      ["evaluations/other-eval/decision.json", JSON.stringify({ other: true })],
      ["targets/other.json", JSON.stringify({ other: true })],
      ["targets/unknown.txt", "unknown"],
      ["acceptances/readme.md", "not an acceptance record"],
      ["acceptances/other.json", JSON.stringify({ other: true })],
    ];
    for (const [rel, text] of decoys) writeText(path.join(run.runDir, rel), text);

    const before = snapshotTree(run.runDir);
    const calls = installFetchSpy();
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("evaluation-cycle");
    await findTestId("evaluation-report");
    await findTestId("decision-package");
    await findTestId("acceptances-panel");
    await findTestId("hd-report-hd-0001");
    await sleep(160);

    expect(calls.length).toBeGreaterThan(0);
    const fixedEvalFile =
      /^evaluations\/eval-\d{4}\/(plan\.json|request\.json|input-snapshot\.json|decision\.json|evaluation\.md|revision-request\.json|author-response\.json|human-decisions\/hd-\d{4}\.(json|md)|reviews\/(requirement|feasibility|delivery)\.json)$/;
    for (const call of calls) {
      expect(call.method, call.url).toBe("GET");
      expect(call.url.startsWith(`${server.base}/data/`), call.url).toBe(true);
      const pathname = new URL(call.url).pathname;
      const rel = decodeURIComponent(pathname.slice("/data/".length)).replace(/\/+$/, "");
      expect(pathname).not.toContain("/project/");
      expect(pathname).not.toContain("/.se/");
      expect(pathname).not.toContain("/data/control/done");
      expect(pathname).not.toContain(uuid);

      const baseFileAllowed = ["state.json", "graph.json", "events.jsonl", "layout.json", "manifest.json"].includes(rel);
      const dirAllowed = ["artifacts", "logs", "quarantine"].some((dir) => rel === dir || rel.startsWith(`${dir}/`));
      const targetsAllowed = rel === "targets/goal.json" || rel.match(/^targets\/proposal-\d{4}-r\d+\.md$/) !== null;
      const evaluationsAllowed = rel.match(fixedEvalFile) !== null;
      const acceptancesAllowed = rel === "acceptances" || rel.match(/^acceptances\/acceptance-\d{4}\.json$/) !== null;
      const rejectedAllowed = rel === "control/rejected" || rel.startsWith("control/rejected/");
      expect(
        baseFileAllowed || dirAllowed || targetsAllowed || evaluationsAllowed || acceptancesAllowed || rejectedAllowed,
        `request outside whitelist: ${rel}`,
      ).toBe(true);

      expect(rel).not.toContain("unknown.json");
      expect(rel).not.toContain("/extra/");
      expect(rel).not.toContain("other-eval");
      expect(rel).not.toContain("reviews/other");
      expect(rel).not.toContain("targets/other");
      expect(rel).not.toContain("readme.md");
      expect(rel).not.toContain("acceptances/other.json");
      expect(rel).not.toBe("evaluations");
      expect(rel).not.toBe("targets");
    }

    expect(calls.some((c) => new URL(c.url).pathname === "/data/state.json")).toBe(true);
    expect(calls.some((c) => new URL(c.url).pathname === "/data/acceptances/")).toBe(true);
    expect(calls.some((c) => new URL(c.url).pathname === "/data/acceptances/acceptance-0001.json")).toBe(true);
    expect(calls.some((c) => new URL(c.url).pathname === "/data/evaluations/eval-0002/evaluation.md")).toBe(true);
    expect(calls.some((c) => new URL(c.url).pathname === `/data/targets/${R2}.md`)).toBe(true);

    const after = snapshotTree(run.runDir);
    expect(after).toEqual(before);
  });

  it("includes cross-round HumanDecisions and their reports in the cycle, decision package and downstream constraints", async () => {
    const run = setupRun("se-ui-52b-cross-round-hd-");
    const e1FindingId = "eval-0001/feasibility/F01";
    const hd1Md = [
      "# 人工决定报告",
      "",
      "## 决定",
      "要求修改（request_revision）",
      "",
      "## 理由",
      "CROSS-HD1-REPORT 跨轮补充修改",
      "",
      "## 豁免的问题与接受的风险",
      "无。",
      "",
      "## 下游约束",
      "CROSS-HD1-COND",
      "",
      "## 对应自动评价",
      "evaldec-0001",
      "",
    ].join("\n");
    const hd2Md = [
      "# 人工决定报告",
      "",
      "## 决定",
      "接受（accept）",
      "",
      "## 理由",
      "CROSS-HD2-REPORT 接受方案",
      "",
      "## 豁免的问题与接受的风险",
      "无。",
      "",
      "## 下游约束",
      "CROSS-HD2-COND",
      "",
      "## 对应自动评价",
      "evaldec-0002",
      "",
    ].join("\n");
    const hd1 = humanDecisionRecord({
      human_decision_id: "hd-0001",
      evaluation_id: "eval-0001",
      round_no: 1,
      proposal_revision_id: R1,
      proposal_hash: R1_HASH,
      decision: "request_revision",
      reason: "CROSS-HD1-REASON 需要再改一轮",
      required_changes: ["CROSS-HD1-COND"],
      extra_revisions: 1,
      waivers: [],
      conditions: [],
      automation_decision_id: "evaldec-0001",
      command_file: "44444444-4444-4444-8444-444444444444.json",
    });
    const hd2 = humanDecisionRecord({
      human_decision_id: "hd-0002",
      evaluation_id: "eval-0002",
      round_no: 2,
      proposal_revision_id: R2,
      proposal_hash: R2_HASH,
      decision: "accept",
      reason: "CROSS-HD2-REASON 接受最终方案",
      required_changes: ["CROSS-HD2-COND"],
      extra_revisions: 0,
      waivers: [],
      conditions: ["CROSS-HD2-COND"],
      automation_decision_id: "evaldec-0002",
      command_file: "55555555-5555-4555-8555-555555555555.json",
    });
    const evaluation = defaultEvaluation({
      status: "accepted",
      current_round: 2,
      current_evaluation_id: "eval-0002",
      current_proposal_revision_id: R2,
      current_proposal_hash: R2_HASH,
      last_decision_id: "evaldec-0002",
      current_acceptance_id: "acceptance-0001",
      human_decision_ids: ["hd-0001", "hd-0002"],
    });
    writeBase(run, evaluation);
    writeEvaluation(run, {
      evalId: "eval-0001",
      round: 1,
      revisionId: R1,
      proposalHash: R1_HASH,
      revisionsUsed: 0,
      findings: {
        feasibility: [
          findingRecord(e1FindingId, "feasibility", {
            kind: "fixable",
            category: "missing_verification",
            revision: R1,
            claim: "CROSS-E1-CLAIM",
          }),
        ],
      },
      decision: decisionRecord({
        evalId: "eval-0001",
        round: 1,
        revisionId: R1,
        proposalHash: R1_HASH,
        outcome: "revise",
        ruleId: "R7",
        reasonCodes: ["REVISE_BLOCKING_FINDINGS"],
        openBlocking: [e1FindingId],
        budget: { max_revisions: 2, revisions_used: 0, revisions_remaining: 2 },
      }),
      evaluationMd: reportText("eval-0001", "CROSS-E1-REPORT"),
      revisionRequest: revisionRequestRecord(e1FindingId, R1, R1_HASH),
      humanDecisions: [{ json: hd1, md: hd1Md }],
    });
    writeEvaluation(run, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      revisionsUsed: 1,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
        budget: { max_revisions: 2, revisions_used: 1, revisions_remaining: 1 },
      }),
      evaluationMd: reportText("eval-0002", "CROSS-E2-REPORT"),
      humanDecisions: [{ json: hd2, md: hd2Md }],
    });
    writeAcceptance(
      run,
      acceptanceRecord({
        acceptance_kind: "human",
        human_decision_id: "hd-0002",
        proposal_revision_id: R2,
        proposal_hash: R2_HASH,
        proposal_path: `targets/${R2}.md`,
        conditions: ["CROSS-HD2-COND"],
      }),
    );
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("evaluation-cycle");
    await waitFor(() => {
      expect(screen.queryAllByTestId(/^cycle-item-\d+$/).length).toBeGreaterThanOrEqual(6);
    }, { timeout: WAIT });

    const hd1El = await findTestId("human-decision-hd-0001");
    expect(hd1El.getAttribute("data-decision")).toBe("request_revision");
    const hd2El = await findTestId("human-decision-hd-0002");
    expect(hd2El.getAttribute("data-decision")).toBe("accept");
    expect(hd1El.textContent ?? "").toContain("CROSS-HD1-REASON");
    expect(hd2El.textContent ?? "").toContain("CROSS-HD2-REASON");

    const hd1Report = await findTestId("hd-report-hd-0001");
    expect(contentText(hd1Report)).toBe(hd1Md);
    expect(contentText(hd1Report)).toContain("CROSS-HD1-REPORT");
    const hd2Report = await findTestId("hd-report-hd-0002");
    expect(contentText(hd2Report)).toBe(hd2Md);
    expect(contentText(hd2Report)).toContain("CROSS-HD2-REPORT");

    const downstream = await findTestId("downstream-constraints");
    const downstreamText = downstream.textContent ?? "";
    expect(downstreamText).toContain("CROSS-HD1-COND");
    expect(downstreamText).toContain("CROSS-HD2-COND");

    const items = Array.from(screen.queryAllByTestId(/^cycle-item-\d+$/)).sort((a, b) => {
      const ai = Number((a.getAttribute("data-testid") ?? "").split("-")[2]);
      const bi = Number((b.getAttribute("data-testid") ?? "").split("-")[2]);
      return ai - bi;
    });
    const indexOf = (kind: string, refPart: string): number =>
      items.findIndex((el) => el.getAttribute("data-kind") === kind && (el.getAttribute("data-ref") ?? "").includes(refPart));
    const eval1Idx = indexOf("evaluation", "eval-0001");
    const revReqIdx = indexOf("revision-request", "eval-0001");
    const hd1Idx = indexOf("human-decision", "hd-0001");
    const r2Idx = indexOf("proposal", R2);
    const eval2Idx = indexOf("evaluation", "eval-0002");
    const hd2Idx = indexOf("human-decision", "hd-0002");
    const accIdx = indexOf("acceptance", "acceptance-0001");
    for (const [label, index] of [
      ["eval-0001", eval1Idx],
      ["revision-request", revReqIdx],
      ["hd-0001", hd1Idx],
      ["r2", r2Idx],
      ["eval-0002", eval2Idx],
      ["hd-0002", hd2Idx],
      ["acceptance-0001", accIdx],
    ] as Array<[string, number]>) {
      expect(index, `missing cycle item for ${label}`).toBeGreaterThanOrEqual(0);
    }
    expect(hd1Idx).toBeGreaterThan(eval1Idx);
    expect(hd1Idx).toBeGreaterThan(revReqIdx);
    expect(hd1Idx).toBeLessThan(r2Idx);
    expect(hd2Idx).toBeGreaterThan(eval2Idx);
    expect(hd2Idx).toBeLessThan(accIdx);
    expect(
      items.filter((el) => el.getAttribute("data-kind") === "human-decision").map((el) => el.getAttribute("data-ref")),
    ).toEqual(["hd-0001", "hd-0002"]);
  });

  it("refreshes evaluation report, acceptance and cycle preview when evaluation pointers advance on poll", async () => {
    const run = setupRun("se-ui-52b-refresh-");
    const initialEvaluation = defaultEvaluation({
      status: "running",
      current_round: 2,
      current_evaluation_id: "eval-0002",
      current_proposal_revision_id: R2,
      current_proposal_hash: R2_HASH,
      last_decision_id: null,
      current_acceptance_id: null,
      human_decision_ids: [],
    });
    writeBase(run, initialEvaluation);
    writeEvaluation(run, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      decision: null,
      evaluationMd: null,
    });
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await waitAttr("evaluation-report", "data-state", "missing");
    const panel = await findTestId("acceptances-panel");
    await waitText("acceptances-panel", "尚无接受记录");
    expect(panel.textContent ?? "").toContain("尚无接受记录");

    const report = reportText("eval-0002", "REPORT-REFRESH-TOKEN-52B");
    const updatedEvaluation = {
      ...initialEvaluation,
      status: "accepted",
      last_decision_id: "evaldec-0002",
      current_acceptance_id: "acceptance-0001",
    };
    writeJson(
      path.join(run.runDir, "evaluations", "eval-0002", "decision.json"),
      decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
        budget: { max_revisions: 2, revisions_used: 1, revisions_remaining: 1 },
      }),
    );
    writeText(path.join(run.runDir, "evaluations", "eval-0002", "evaluation.md"), report);
    writeAcceptance(run, acceptanceRecord());
    writeJson(
      path.join(run.runDir, "state.json"),
      baseState(run.runId, { evaluation: updatedEvaluation }),
    );

    await waitAttr("evaluation-report", "data-state", "ok");
    const reportTextEl = await findTestId("evaluation-report-text");
    expect(contentText(reportTextEl)).toBe(report);
    const accEl = await waitAttr("acceptance-acceptance-0001", "data-valid", "true");
    expect(accEl.textContent ?? "").toContain("可进入 requirement");

    await waitFor(() => {
      const items = screen.queryAllByTestId(/^cycle-item-\d+$/);
      expect(
        items.some(
          (el) => el.getAttribute("data-kind") === "evaluation" && (el.getAttribute("data-ref") ?? "").includes("eval-0002"),
        ),
      ).toBe(true);
    }, { timeout: WAIT });
    const evalItem = screen
      .queryAllByTestId(/^cycle-item-\d+$/)
      .find(
        (el) => el.getAttribute("data-kind") === "evaluation" && (el.getAttribute("data-ref") ?? "").includes("eval-0002"),
      );
    expect(evalItem).toBeTruthy();
    fireEvent.click(evalItem as HTMLElement);
    await waitFor(() => {
      expect(screen.getByTestId("cycle-preview").textContent ?? "").toContain("REPORT-REFRESH-TOKEN-52B");
    }, { timeout: WAIT });
  });

  it("marks AcceptanceRecords invalid for mismatched proposal_path, decision_id, waiver item shape and goal_ref", async () => {
    const checkInvalid = async (prefix: string, record: Json) => {
      const run = setupRun(prefix);
      writeBase(run, defaultEvaluation({ status: "accepted", current_acceptance_id: "acceptance-0001" }));
      writeEvaluation(run, {
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        decision: decisionRecord({
          evalId: "eval-0002",
          round: 2,
          revisionId: R2,
          proposalHash: R2_HASH,
          outcome: "pass",
          ruleId: "R4",
          reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
        }),
      });
      writeAcceptance(run, record);
      const server = await startTrackedServer(run);
      renderApp(server.base, { pollIntervalMs: POLL });
      const el = await waitAttr("acceptance-acceptance-0001", "data-valid", "false");
      const text = el.textContent ?? "";
      expect(text).toMatch(/失效|不可消费/);
      expect(text).not.toContain("可进入 requirement");
      cleanup();
    };

    // (a) proposal_path 与 proposal_revision_id 不对应。
    await checkInvalid("se-ui-52b-struct-path-", acceptanceRecord({ proposal_path: "targets/elsewhere.md" }));
    // (b) decision_id 与 evaluation_id 不一致。
    await checkInvalid("se-ui-52b-struct-decision-", acceptanceRecord({ decision_id: "evaldec-9999" }));
    // (c) human_waiver 的 waived_blocking_findings 含非对象项。
    await checkInvalid(
      "se-ui-52b-struct-waiver-",
      acceptanceRecord({
        acceptance_kind: "human_waiver",
        human_decision_id: "hd-0001",
        waived_blocking_findings: ["not-a-waiver"],
        conditions: ["STRUCT-COND-01"],
      }),
    );
    // (d1) goal_ref 缺字段。
    await checkInvalid(
      "se-ui-52b-struct-goal-missing-",
      acceptanceRecord({ goal_ref: { goal_id: "goal-0001" } }),
    );
    // (d2) goal_ref 非对象。
    await checkInvalid(
      "se-ui-52b-struct-goal-type-",
      acceptanceRecord({ goal_ref: "not-an-object" }),
    );
  });

  it("never requests traversal paths from request proposal_id or human_decision_ids", async () => {
    const run = setupRun("se-ui-52b-path-injection-");
    const traversal = "../../../../project/secret";
    writeText(path.join(run.runDir, "project", "secret.json"), JSON.stringify({ secret: "LEAK-52B" }));
    writeText(path.join(run.runDir, "project", "secret-r1.md"), "LEAK-52B-R1");
    writeText(path.join(run.runDir, "project", "secret-r2.md"), "LEAK-52B-R2");
    const evaluation = defaultEvaluation({
      status: "accepted",
      current_round: 2,
      current_evaluation_id: "eval-0002",
      current_proposal_revision_id: R2,
      current_proposal_hash: R2_HASH,
      human_decision_ids: [traversal],
      current_acceptance_id: null,
    });
    writeBase(run, evaluation);
    writeEvaluation(run, {
      evalId: "eval-0002",
      round: 2,
      revisionId: R2,
      proposalHash: R2_HASH,
      proposalId: traversal,
      decision: decisionRecord({
        evalId: "eval-0002",
        round: 2,
        revisionId: R2,
        proposalHash: R2_HASH,
        outcome: "pass",
        ruleId: "R4",
        reasonCodes: ["PASS_NO_OPEN_BLOCKING"],
      }),
    });
    const calls = installFetchSpy();
    const server = await startTrackedServer(run);
    renderApp(server.base, { pollIntervalMs: POLL });

    await findTestId("evaluation-panel");
    await sleep(180);
    expect(screen.getByTestId("app")).toBeTruthy();
    expect(screen.getByTestId("app").textContent ?? "").not.toContain("LEAK-52B");

    expect(calls.length).toBeGreaterThan(0);
    const fixedEvalFile =
      /^evaluations\/eval-\d{4}\/(plan\.json|request\.json|input-snapshot\.json|decision\.json|evaluation\.md|revision-request\.json|author-response\.json|human-decisions\/hd-\d{4}\.(json|md)|reviews\/(requirement|feasibility|delivery)\.json)$/;
    for (const call of calls) {
      expect(call.method, call.url).toBe("GET");
      expect(call.url.startsWith(`${server.base}/data/`), call.url).toBe(true);
      const parsed = new URL(call.url);
      expect(parsed.pathname.startsWith("/data/"), call.url).toBe(true);
      expect(call.url).not.toContain("project/secret");
      expect(parsed.pathname).not.toContain("project/secret");
      const rel = decodeURIComponent(parsed.pathname.slice("/data/".length)).replace(/\/+$/, "");
      expect(rel).not.toContain("..");
      const baseFileAllowed = ["state.json", "graph.json", "events.jsonl", "layout.json", "manifest.json"].includes(rel);
      const dirAllowed = ["artifacts", "logs", "quarantine"].some((dir) => rel === dir || rel.startsWith(`${dir}/`));
      const targetsAllowed = rel === "targets/goal.json" || rel.match(/^targets\/proposal-\d{4}-r\d+\.md$/) !== null;
      const evaluationsAllowed = rel.match(fixedEvalFile) !== null;
      const acceptancesAllowed = rel === "acceptances" || rel.match(/^acceptances\/acceptance-\d{4}\.json$/) !== null;
      const rejectedAllowed = rel === "control/rejected" || rel.startsWith("control/rejected/");
      expect(
        baseFileAllowed || dirAllowed || targetsAllowed || evaluationsAllowed || acceptancesAllowed || rejectedAllowed,
        `request outside whitelist: ${rel}`,
      ).toBe(true);
    }
  });
});
