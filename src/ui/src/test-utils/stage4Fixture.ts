/**
 * #54 stage4-e2e 一次性共享夹具：在临时 run 目录写入覆盖全部阶段 4 视图的数据。
 * 仅测试辅助，不进入生产打包；测试结束由 RunDir.cleanup 清理。
 */
import { createHash } from "node:crypto";
import * as path from "node:path";

import { createRunDir, writeJson, writeText, type RunDir } from "./harness";

type Json = Record<string, unknown>;

export const STAGE4_IDS = {
  cycle: "ecycle-0001",
  r1: "proposal-0001-r1",
  r2: "proposal-0001-r2",
  eval1: "eval-0001",
  eval2: "eval-0002",
  hd1: "hd-0001",
  acceptanceValid: "acceptance-0001",
  acceptanceInvalid: "acceptance-0002",
  planId: "evalplan-0001",
  goalVersion: "goal-version-v7",
  logTicket: "T2.1-a1-N_code",
  runningTicket: "T2.2-a1-N_code",
  runningTask: "T2.2",
  runningNode: "N_gate",
  needsHumanTask: "T1.2",
  needsHumanTicket: "T1.2-a2-N_code",
  needsHumanNode: "N_fix",
  rejectedUuid: "33333333-3333-4333-8333-333333333333",
} as const;

export const STAGE4_TOKENS = {
  r1: "R1-FROZEN-TOKEN-54",
  r2: "R2-FROZEN-TOKEN-54",
  e1Report: "E1-REPORT-TOKEN-54",
  e2Report: "E2-REPORT-TOKEN-54",
  revReq: "REVREQ-TOKEN-54",
  author: "AUTHOR-TOKEN-54",
  hdReport: "HD-REPORT-TOKEN-54",
  hdReason: "HD-REASON-TOKEN-54",
  hdRequired: "HD-REQ-CHANGE-54",
  hdWaiverRisk: "HD-WAIVER-RISK-54",
  hdWaiverCondition: "HD-WAIVER-COND-54",
  missingMaterial: "离线冲突验收项",
  currentClaim: "CURRENT-CLAIM-54",
  advisoryClaim: "ADVISORY-CLAIM-54",
  oldReqClaim: "OLD-CLAIM-REQ-54",
  reasonCode: "HUMAN_OWNER_DECISION",
  ruleId: "R2",
  logStdout: "STDOUT-TOKEN-54",
  logTxt: "RESULT-TXT-54",
  changelogCommit1: "commit-54-a1",
  changelogCommit2: "commit-54-a2",
  policy: "se-evaluation-policy-v1",
  checklist: "se-evaluation-checks-v1",
  template: "se.evaluation.report.v1",
} as const;

export const STAGE4_FINDINGS = {
  oldReq: "eval-0001/requirement/F01",
  oldFeas: "eval-0001/feasibility/F01",
  oldDelivery: "eval-0001/delivery/F01",
  req: "eval-0002/requirement/F01",
  feas: "eval-0002/feasibility/F01",
  delivery: "eval-0002/delivery/F01",
} as const;

export const STAGE4_NODE_IDS = [
  "N_start",
  "N_plan",
  "N_code",
  "N_gate",
  "N_review",
  "N_dec",
  "N_eval",
  "N_fix",
  "N_end",
] as const;

export const STAGE4_SEATS = ["requirement", "feasibility", "delivery"] as const;
type Seat = (typeof STAGE4_SEATS)[number];

/** CRLF 夹具：AcceptanceRecord 的 proposal_hash 必须按 CRLF→LF 归一后的 UTF-8 文本计算。 */
const R1_TEXT = "# proposal-0001 r1\r\n\r\nR1-FROZEN-TOKEN-54\r\n第二行 r1\r\n";
const R2_TEXT = "# proposal-0001 r2\r\n\r\nR2-FROZEN-TOKEN-54\r\n第二行 r2\r\n";

export function sha256Text(text: string): string {
  const normalized = text.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  return `sha256:${createHash("sha256").update(normalized, "utf8").digest("hex")}`;
}

export const STAGE4_HASHES = {
  r1: sha256Text(R1_TEXT),
  r2: sha256Text(R2_TEXT),
  goal: sha256Text(`${JSON.stringify(goalRecord(), null, 2)}\n`),
  plan: sha256Text(`${JSON.stringify(planRecord(), null, 2)}\n`),
} as const;

function goalRecord(): Json {
  return {
    schema_version: "se.evaluation.goal.v1",
    goal_id: "goal-0001",
    idea: "为现有流程增加评价门并验收阶段 4 可视化",
    confirmed_goals: [{ id: "G-01", statement: "方案必须覆盖范围外边界" }],
    scope: { in: ["评价面板与人工干预"], out: ["不做流程编辑"] },
    constraints: [{ id: "CON-01", statement: "界面只读 state 与评价记录" }],
    decision_criteria: [{ id: "DC-01", statement: "阻断项清零或有书面豁免" }],
    acceptance_expectations: [{ id: "AE-01", statement: "三席评审齐全" }],
    clarifications: [],
    open_questions: [],
  };
}

function planRecord(): Json {
  return {
    schema_version: "se.evaluation.plan.v1",
    plan_id: STAGE4_IDS.planId,
    policy_version: STAGE4_TOKENS.policy,
    checklist_version: STAGE4_TOKENS.checklist,
    template_version: STAGE4_TOKENS.template,
    max_revisions: 2,
    seats: [...STAGE4_SEATS],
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

function manifest(runId: string): Json {
  return {
    run_id: runId,
    sealed_at: null,
    roles: [
      { role: "pm", model: "deepseek-v4.1-flash", executor: "direct" },
      { role: "architect", model: "deepseek-v4.1-flash", executor: "direct" },
      { role: "planner", model: "deepseek-v4.1-flash", executor: "direct" },
      { role: "coder", model: "deepseek-v4.1-flash", executor: "cli" },
      { role: "tester", model: "deepseek-v4.1-flash", executor: "direct" },
      { role: "reviewer", model: "deepseek-v4.1-flash", executor: "direct" },
      { role: "fixer", model: "deepseek-v4.1-flash", executor: "cli" },
      { role: "evaluator", model: "claude-opus-5-5", executor: "direct" },
    ],
    versions: { harness: "claude 2.1.341", git: "2.52.0" },
    evaluation: {
      cycle_id: STAGE4_IDS.cycle,
      policy_version: STAGE4_TOKENS.policy,
      template_version: STAGE4_TOKENS.template,
      checklist_version: STAGE4_TOKENS.checklist,
      max_revisions: 2,
    },
  };
}

function stage4Graph(): Json {
  return {
    template_frozen_at: "2026-12-19T10:00:00Z",
    task_graph_sealed_at: "2026-12-19T10:00:02Z",
    workflow: {
      nodes: [
        { id: "N_start", type: "start", label: "Start" },
        { id: "N_plan", type: "execute", label: "Plan", role: "planner" },
        { id: "N_code", type: "execute", label: "Code", role: "coder" },
        { id: "N_gate", type: "gate", label: "Gate" },
        { id: "N_review", type: "review", label: "Review", role: "reviewer" },
        { id: "N_dec", type: "decision", label: "Decide" },
        { id: "N_eval", type: "evaluation", label: "Evaluation", role: "evaluator" },
        { id: "N_fix", type: "execute", label: "Fix", role: "fixer" },
        { id: "N_end", type: "end", label: "End" },
      ],
      edges: [
        { from: "N_start", to: "N_plan" },
        { from: "N_plan", to: "N_gate", condition: "ready" },
        { from: "N_code", to: "N_gate" },
        { from: "N_gate", to: "N_review", condition: "pass" },
        { from: "N_code", to: "N_code", condition: "retry" },
        { from: "N_review", to: "N_dec", condition: "confirmed" },
        { from: "N_dec", to: "N_code", condition: "revise" },
        { from: "N_review", to: "N_eval", condition: "confirmed" },
        { from: "N_eval", to: "N_end" },
        { from: "N_fix", to: "N_code", condition: "fixed" },
      ],
      playbooks: {
        planning: { entry: "N_start", nodes: [] },
        coding: { entry: "N_code", nodes: [] },
      },
    },
    tasks: [
      { id: "T1.1", phase: "planning", kind: "doc", playbook: "planning", deps: [] },
      { id: "T1.2", phase: "planning", kind: "doc", playbook: "planning", deps: ["T1.1"] },
      { id: "T2.1", phase: "coding", kind: "coding", playbook: "coding", deps: ["T1.1"] },
      { id: "T2.2", phase: "coding", kind: "coding", playbook: "coding", deps: ["T2.1"] },
      { id: "T2.3", phase: "coding", kind: "coding", playbook: "coding", deps: ["T2.2"] },
      { id: "T2.4", phase: "coding", kind: "coding", playbook: "coding", deps: ["T2.3"] },
      { id: "T2.5", phase: "coding", kind: "coding", playbook: "coding", deps: ["T2.4"] },
      { id: "T2.6", phase: "coding", kind: "coding", playbook: "coding", deps: ["T2.5"] },
    ],
  };
}

function stage4Layout(): Json {
  return {
    viewport: { x: 12, y: -8, zoom: 1.25 },
    nodes: {
      N_start: { x: 60, y: 160 },
      N_plan: { x: 140, y: 120 },
      N_code: { x: 140, y: 280 },
      N_gate: { x: 380, y: 200 },
      N_review: { x: 620, y: 200 },
      N_dec: { x: 860, y: 200 },
    },
  };
}

function stage4Tasks(): Array<Json & { id: string }> {
  return [
    {
      id: "T1.1", phase: "planning", kind: "doc", status: "DONE", attempt: 1,
      attempts: [{ attempt_no: 1, entry_node: "N_plan", ticket_ids: ["T1.1-a1-N_plan"], outcome: "PASS" }],
    },
    {
      id: "T1.2", phase: "planning", kind: "doc", status: "NEEDS_HUMAN", attempt: 2,
      attempts: [
        { attempt_no: 1, entry_node: "N_fix", ticket_ids: ["T1.2-a1-N_code"], outcome: "FAIL_CONTRACT" },
        { attempt_no: 2, entry_node: "N_fix", ticket_ids: ["T1.2-a2-N_code"], outcome: "NEEDS_HUMAN" },
      ],
      quarantine: "quarantine/T1.2",
    },
    {
      id: "T2.1", phase: "coding", kind: "coding", status: "DONE", attempt: 1,
      attempts: [{ attempt_no: 1, entry_node: "N_code", ticket_ids: ["T2.1-a1-N_code"], outcome: "PASS" }],
    },
    {
      id: "T2.2", phase: "coding", kind: "coding", status: "RUNNING", attempt: 1,
      attempts: [{ attempt_no: 1, entry_node: "N_gate", ticket_ids: ["T2.2-a1-N_code"] }],
    },
    {
      id: "T2.3", phase: "coding", kind: "coding", status: "READY", attempt: 1,
      attempts: [{ attempt_no: 1, entry_node: "N_review", ticket_ids: ["T2.3-a1-N_code"] }],
    },
    {
      id: "T2.4", phase: "coding", kind: "coding", status: "FAILED", attempt: 1,
      attempts: [{ attempt_no: 1, entry_node: "N_dec", ticket_ids: ["T2.4-a1-N_code"], outcome: "FAILED_DRIFT" }],
    },
    {
      id: "T2.5", phase: "coding", kind: "coding", status: "BLOCKED", attempt: 1,
      attempts: [{ attempt_no: 1, entry_node: "N_fix", ticket_ids: ["T2.5-a1-N_code"], outcome: "FAIL_INTERRUPTED" }],
    },
    { id: "T2.6", phase: "coding", kind: "coding", status: "TODO", attempt: 0, attempts: [] },
  ];
}

function stage4Tickets(): Array<Json & { id: string }> {
  return [
    { id: "T1.1-a1-N_plan", task_id: "T1.1", attempt_no: 1, node_id: "N_plan", kind: "doc", role: "planner", executor: "direct", status: "DONE" },
    { id: "T1.2-a1-N_code", task_id: "T1.2", attempt_no: 1, node_id: "N_fix", kind: "doc", role: "planner", executor: "direct", status: "FAILED" },
    { id: "T1.2-a2-N_code", task_id: "T1.2", attempt_no: 2, node_id: "N_fix", kind: "doc", role: "planner", executor: "direct", status: "NEEDS_HUMAN" },
    { id: "T2.1-a1-N_code", task_id: "T2.1", attempt_no: 1, node_id: "N_code", kind: "coding", role: "coder", executor: "cli", status: "DONE" },
    { id: "T2.2-a1-N_code", task_id: "T2.2", attempt_no: 1, node_id: "N_gate", kind: "coding", role: "coder", executor: "cli", status: "RUNNING" },
    { id: "T2.3-a1-N_code", task_id: "T2.3", attempt_no: 1, node_id: "N_review", kind: "coding", role: "coder", executor: "cli", status: "QUEUED" },
    { id: "T2.4-a1-N_code", task_id: "T2.4", attempt_no: 1, node_id: "N_dec", kind: "coding", role: "coder", executor: "cli", status: "FAILED_DRIFT" },
    { id: "T2.5-a1-N_code", task_id: "T2.5", attempt_no: 1, node_id: "N_fix", kind: "coding", role: "fixer", executor: "cli", status: "INTERRUPTED" },
  ];
}

export function stage4Evaluation(overrides: Json = {}): Json {
  return {
    cycle_id: STAGE4_IDS.cycle,
    status: "accepted",
    current_round: 2,
    current_evaluation_id: STAGE4_IDS.eval2,
    current_proposal_revision_id: STAGE4_IDS.r2,
    current_proposal_hash: STAGE4_HASHES.r2,
    revisions_used: 1,
    max_revisions: 2,
    last_decision_id: "evaldec-0002",
    current_acceptance_id: STAGE4_IDS.acceptanceValid,
    waiting_human: null,
    human_decision_ids: [STAGE4_IDS.hd1],
    budget_adjustments: [],
    ...overrides,
  };
}

export interface Stage4StateOptions {
  status?: string;
  taskStatuses?: Record<string, string>;
  ticketStatuses?: Record<string, string>;
  evaluationOverrides?: Json;
  seq?: number;
}

export function createStage4State(runId: string, options: Stage4StateOptions = {}): Json {
  const tasks = stage4Tasks().map((task) => {
    const status = options.taskStatuses?.[task.id];
    return status === undefined ? task : { ...task, status };
  });
  const tickets = stage4Tickets().map((ticket) => {
    const status = options.ticketStatuses?.[ticket.id];
    return status === undefined ? ticket : { ...ticket, status };
  });
  return {
    run_id: runId,
    seq: options.seq ?? 13,
    status: options.status ?? "running",
    project_path: `runs/${runId}/project`,
    tasks,
    tickets,
    running: tickets.filter((ticket) => ticket.status === "RUNNING").map((ticket) => String(ticket.id)),
    queue: tickets.filter((ticket) => ticket.status === "QUEUED").map((ticket) => String(ticket.id)),
    quarantine: [STAGE4_IDS.needsHumanTask],
    evaluation: stage4Evaluation(options.evaluationOverrides),
  };
}

export function writeStage4State(run: RunDir, options: Stage4StateOptions = {}): void {
  writeJson(path.join(run.runDir, "state.json"), createStage4State(run.runId, options));
}

function eventLine(runId: string, seq: number, event: string, extra: Json = {}): Json {
  return { seq, ts: "2026-12-19T10:00:00Z", run_id: runId, event, ...extra };
}

export function stage4EventsText(runId: string): string {
  const base = [
    eventLine(runId, 1, "run_started", { project_path: `runs/${runId}/project`, max_concurrency: 1 }),
    eventLine(runId, 2, "template_frozen", { template_frozen_at: "2026-12-19T10:00:00Z", node_count: 9, edge_count: 10 }),
    eventLine(runId, 3, "task_created", { task_id: "T1.1", phase: "planning", kind: "doc", deps: [], playbook: "planning" }),
    eventLine(runId, 4, "task_created", { task_id: "T2.1", phase: "coding", kind: "coding", deps: ["T1.1"], playbook: "coding" }),
    eventLine(runId, 5, "ticket_selected", { task_id: "T2.1", ticket: STAGE4_IDS.logTicket, node: "N_code", kind: "coding", role: "coder", executor: "cli", reason: "ready" }),
    eventLine(runId, 6, "ticket_dispatched", { task_id: "T2.1", ticket: STAGE4_IDS.logTicket, node: "N_code", kind: "coding", role: "coder", executor: "cli", attempt: 1, pid: null, input_hash: "sha256:input" }),
    eventLine(runId, 7, "ticket_finished", { task_id: "T2.1", ticket: STAGE4_IDS.logTicket, status: "DONE", attempt: 1, exit_code: 0, duration_ms: 120 }),
    eventLine(runId, 8, "outcome_derived", { task_id: "T2.1", attempt: 1, outcome: "PASS", ticket: STAGE4_IDS.logTicket }),
    eventLine(runId, 9, "goal_snapshot_frozen", { goal_id: "goal-0001", version: STAGE4_IDS.goalVersion, content_hash: STAGE4_HASHES.goal, path: "targets/goal.json" }),
    eventLine(runId, 10, "evaluation_round_started", { evaluation_id: STAGE4_IDS.eval2, cycle_id: STAGE4_IDS.cycle, round_no: 2, proposal_revision_id: STAGE4_IDS.r2, proposal_hash: STAGE4_HASHES.r2 }),
    eventLine(runId, 11, "evaluation_review_completed", { evaluation_id: STAGE4_IDS.eval2, round_no: 2, seat: "requirement", review_id: "eval-0002/requirement/R2", review_hash: "sha256:review" }),
    eventLine(runId, 12, "evaluation_decision_recorded", { evaluation_id: STAGE4_IDS.eval2, round_no: 2, decision_id: "evaldec-0002", outcome: "needs_human", rule_id: STAGE4_TOKENS.ruleId, reason_codes: [STAGE4_TOKENS.reasonCode] }),
    eventLine(runId, 13, "startup_reconciled", { interrupted_tickets: ["T2.5-a1-N_code"], cleaned_worktrees: [], orphan_pids: [], quarantines: [STAGE4_IDS.needsHumanTask], attempt_not_reset: true }),
  ];
  const lines = [
    ...base.map((item) => JSON.stringify(item)),
    // 与 state.tickets 状态冲突的 ticket_finished 被折叠，不进入可见时间线。
    JSON.stringify(eventLine(runId, 12, "ticket_finished", { task_id: "T2.1", ticket: STAGE4_IDS.logTicket, status: "FAILED", attempt: 1 })),
    // 完全相同的重复记录只计数、不重复渲染。
    JSON.stringify(base[0]),
    // seq 大于 state.seq 的未确认事件。
    JSON.stringify(eventLine(runId, 14, "run_status_changed", { from: "running", to: "paused", reason: "fixture-unconfirmed", needs_human_count: 1 })),
    // 未知事件名、run_id 不匹配、坏行分别计数。
    JSON.stringify({ seq: 15, ts: "2026-12-19T10:00:00Z", run_id: runId, event: "mystery_event" }),
    JSON.stringify({ seq: 16, ts: "2026-12-19T10:00:00Z", run_id: "another-run", event: "run_completed", sealed: true }),
    "{ this line is not valid json",
  ];
  return `${lines.join("\n")}\n`;
}

function frontmatter(fields: Record<string, string | string[]>, body: string): string {
  const lines = ["---"];
  for (const [key, value] of Object.entries(fields)) {
    lines.push(Array.isArray(value) ? `${key}: [${value.join(", ")}]` : `${key}: ${value}`);
  }
  lines.push("---", "", body);
  return lines.join("\n");
}

function artifactDoc(docStatus: string | undefined, type: string, body: string): string {
  const fields: Record<string, string | string[]> = {
    doc_id: `${type}-54`,
    type,
    version: "v1-54",
    depends_on: [],
    author_role: "planner",
    created_at: "2026-12-19T10:00:00Z",
  };
  if (docStatus !== undefined) fields.doc_status = docStatus;
  return frontmatter(fields, body);
}

function writeArtifacts(runDir: string): void {
  const dir = path.join(runDir, "artifacts");
  const docs: Array<[string, string, string | undefined]> = [
    ["proposal.md", "proposal", "draft"],
    ["requirement.md", "requirement", "approved"],
    ["spec.md", "spec", "frozen"],
    // 非法 doc_status：界面必须显示 — + 警告，不发明第四态。
    ["design.md", "design", "archived"],
    ["task.md", "task", "approved"],
    ["test.md", "test", "frozen"],
    ["discussion.md", "discussion", "approved"],
    ["CHANGELOG.md", "changelog", "frozen"],
  ];
  for (const [name, type, status] of docs) {
    writeText(path.join(dir, name), artifactDoc(status, type, `# ${type}\nARTIFACT-${type.toUpperCase()}-54\n`));
  }
  const rows = [
    {
      seq: 1, ts: "2026-12-19T10:00:10Z", task_id: "T1.1", ticket_id: "T1.1-a1-N_plan", attempt: 1,
      agent_role: "planner", status: "SUCCESS", files_modified: [{ path: "docs/proposal.md", change: "created" }],
      reason: "TC-01", commit: STAGE4_TOKENS.changelogCommit1, source: "doc",
    },
    {
      seq: 2, ts: "2026-12-19T10:00:20Z", task_id: "T2.1", ticket_id: STAGE4_IDS.logTicket, attempt: 1,
      agent_role: "coder", status: "SUCCESS", files_modified: [{ path: "src/app.py", change: "created" }],
      reason: "TC-02", commit: STAGE4_TOKENS.changelogCommit2, source: "code",
    },
  ];
  writeText(path.join(dir, "changelog.ndjson"), `${rows.map((row) => JSON.stringify(row)).join("\n")}\n`);
  writeText(
    path.join(dir, "review", "T2.1.md"),
    artifactDoc("approved", "review", "# review T2.1\nREVIEW-CONFIRMED-54\n"),
  );
}

function finding(
  id: string,
  seat: Seat,
  revision: string,
  options: Json = {},
): Json {
  return {
    id,
    seat,
    severity: "blocking",
    kind: "fixable",
    category: "scope_gap",
    target: { artifact: "proposal", revision, anchor: "## 范围", quote: "方案原句" },
    claim: `claim-${id}`,
    evidence: [{ source: "proposal", ref: `${id}#scope`, quote: `evidence-${id}` }],
    rationale: `rationale-${id}`,
    missing_material: "",
    required_change: `required-change-${id}`,
    affected_goal_or_rule: "DC-01",
    status: "open",
    ...options,
  };
}

function decision(
  evalId: string,
  round: number,
  revision: string,
  proposalHash: string,
  options: Json,
): Json {
  return {
    schema_version: "se.evaluation.decision.v1",
    decision_id: `evaldec-000${round}`,
    cycle_id: STAGE4_IDS.cycle,
    evaluation_id: evalId,
    round_no: round,
    target: { proposal_revision_id: revision, content_hash: proposalHash },
    policy_version: STAGE4_TOKENS.policy,
    execution_status: "complete",
    outcome: "revise",
    reason_codes: [],
    rule_id: "R1",
    open_blocking_finding_ids: [],
    advisory_finding_ids: [],
    prior_finding_results: [],
    budget: {
      max_revisions: 2,
      revisions_used: Math.max(0, round - 1),
      revisions_remaining: Math.max(0, 3 - round),
    },
    next_action: { type: "revise" },
    ...options,
  };
}

function requestRecord(
  runId: string,
  evalId: string,
  round: number,
  revisionId: string,
  revisionNo: number,
  proposalHash: string,
  fullText: string,
  priorBlocking: unknown[],
): Json {
  const plan = planRecord();
  return {
    schema_version: "se.evaluation.request.v1",
    run_id: runId,
    evaluation_id: evalId,
    cycle_id: STAGE4_IDS.cycle,
    round_no: round,
    revisions_used: round - 1,
    template_version: STAGE4_TOKENS.template,
    policy_version: STAGE4_TOKENS.policy,
    checklist_version: STAGE4_TOKENS.checklist,
    goal_ref: {
      goal_id: "goal-0001",
      version: STAGE4_IDS.goalVersion,
      content_hash: STAGE4_HASHES.goal,
      path: "targets/goal.json",
    },
    goal_snapshot: goalRecord(),
    plan_ref: { plan_id: STAGE4_IDS.planId, policy_version: STAGE4_TOKENS.policy, content_hash: STAGE4_HASHES.plan },
    plan,
    proposal: {
      proposal_id: "proposal-0001",
      revision_id: revisionId,
      revision_no: revisionNo,
      path: `targets/${revisionId}.md`,
      content_hash: proposalHash,
      full_text: fullText,
    },
    seats: [...STAGE4_SEATS],
    prior_blocking_findings: priorBlocking,
    author_response: null,
    discussion_open_questions: [],
    revision_request_ref: null,
    author_response_ref: null,
  };
}

function inputSnapshot(
  runId: string,
  evalId: string,
  round: number,
  revisionId: string,
  proposalHash: string,
): Json {
  return {
    schema_version: "se.evaluation.input_snapshot.v1",
    run_id: runId,
    evaluation_id: evalId,
    cycle_id: STAGE4_IDS.cycle,
    round_no: round,
    request_ref: `evaluations/${evalId}/request.json`,
    request_hash: sha256Text(`${evalId}-request`),
    goal_hash: STAGE4_HASHES.goal,
    plan_hash: STAGE4_HASHES.plan,
    proposal_revision_id: revisionId,
    proposal_hash: proposalHash,
    prior_findings_hash: sha256Text(`${evalId}-prior`),
    author_response_hash: round > 1 ? sha256Text(`${evalId}-author`) : null,
    input_hash: sha256Text(`${evalId}-input`),
  };
}

function reviewRecord(
  evalId: string,
  round: number,
  seat: Seat,
  revisionId: string,
  proposalHash: string,
  findings: Json[],
  priorReviews: Json[] = [],
): Json {
  return {
    schema_version: "se.evaluation.review.v1",
    review_id: `${evalId}/${seat}/R${round}`,
    evaluation_id: evalId,
    cycle_id: STAGE4_IDS.cycle,
    round_no: round,
    seat,
    target: { proposal_revision_id: revisionId, content_hash: proposalHash },
    plan_ref: { plan_id: STAGE4_IDS.planId, content_hash: STAGE4_HASHES.plan },
    status: "complete",
    findings,
    prior_finding_reviews: priorReviews,
    notes: [],
  };
}

function reportText(evalId: string, token: string): string {
  return [
    "report_type: evaluation",
    `report_version: ${STAGE4_TOKENS.template}`,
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
    `${evalId} 评价报告结束`,
    "",
  ].join("\n");
}

function writeEvaluation1(runDir: string, runId: string): void {
  const evalDir = path.join(runDir, "evaluations", STAGE4_IDS.eval1);
  const R1 = STAGE4_IDS.r1;
  writeJson(path.join(evalDir, "plan.json"), planRecord());
  writeJson(path.join(evalDir, "request.json"), requestRecord(runId, STAGE4_IDS.eval1, 1, R1, 1, STAGE4_HASHES.r1, R1_TEXT, []));
  writeJson(path.join(evalDir, "input-snapshot.json"), inputSnapshot(runId, STAGE4_IDS.eval1, 1, R1, STAGE4_HASHES.r1));
  const findingsBySeat: Record<Seat, Json[]> = {
    requirement: [finding(STAGE4_FINDINGS.oldReq, "requirement", R1, { claim: STAGE4_TOKENS.oldReqClaim })],
    feasibility: [finding(STAGE4_FINDINGS.oldFeas, "feasibility", R1, { severity: "blocking", kind: "owner_decision", category: "tradeoff" })],
    delivery: [finding(STAGE4_FINDINGS.oldDelivery, "delivery", R1, { severity: "advisory" })],
  };
  for (const seat of STAGE4_SEATS) {
    writeJson(
      path.join(evalDir, "reviews", `${seat}.json`),
      reviewRecord(STAGE4_IDS.eval1, 1, seat, R1, STAGE4_HASHES.r1, findingsBySeat[seat]),
    );
  }
  writeJson(
    path.join(evalDir, "decision.json"),
    decision(STAGE4_IDS.eval1, 1, R1, STAGE4_HASHES.r1, {
      outcome: "revise",
      rule_id: "R1",
      reason_codes: ["BLOCKING_FIXABLE", "OWNER_DECISION"],
      open_blocking_finding_ids: [STAGE4_FINDINGS.oldReq, STAGE4_FINDINGS.oldFeas],
      advisory_finding_ids: [STAGE4_FINDINGS.oldDelivery],
      next_action: { type: "revise" },
    }),
  );
  writeJson(path.join(evalDir, "revision-request.json"), {
    schema_version: "se.evaluation.revision_request.v1",
    request_id: "revreq-0001",
    evaluation_id: STAGE4_IDS.eval1,
    cycle_id: STAGE4_IDS.cycle,
    round_no: 1,
    target: { proposal_revision_id: R1, content_hash: STAGE4_HASHES.r1 },
    budget: { max_revisions: 2, revisions_used: 0, revisions_remaining: 2 },
    items: [{
      finding_id: STAGE4_FINDINGS.oldReq,
      seat: "requirement",
      severity: "blocking",
      kind: "fixable",
      summary: `${STAGE4_TOKENS.revReq} 修改摘要`,
      evidence: [{ source: "proposal", ref: `${R1}#scope`, quote: "r1 原句" }],
      target: { artifact: "proposal", revision: R1, anchor: "## 范围", quote: "方案原句" },
      required_change: "补充范围外边界与冲突处理",
      resolved_when: "原提出席位复核确认已解决",
      blocking: true,
    }],
  });
  writeJson(path.join(evalDir, "author-response.json"), {
    schema_version: "se.evaluation.author_response.v1",
    evaluation_id: STAGE4_IDS.eval1,
    cycle_id: STAGE4_IDS.cycle,
    round_no: 1,
    proposal_revision_id: STAGE4_IDS.r2,
    human_decision_id: null,
    items: [{
      finding_id: STAGE4_FINDINGS.oldReq,
      action: "fixed",
      statement: `${STAGE4_TOKENS.author} 已补充冲突判定与恢复场景`,
      evidence: [{ source: "proposal", ref: `${STAGE4_IDS.r2}#scope`, quote: STAGE4_TOKENS.r2 }],
      change_location: "§3.2 数据同步",
    }],
  });
  writeText(path.join(evalDir, "evaluation.md"), reportText(STAGE4_IDS.eval1, STAGE4_TOKENS.e1Report));
}

function writeEvaluation2(runDir: string, runId: string): void {
  const evalDir = path.join(runDir, "evaluations", STAGE4_IDS.eval2);
  const R2 = STAGE4_IDS.r2;
  writeJson(path.join(evalDir, "plan.json"), planRecord());
  writeJson(
    path.join(evalDir, "request.json"),
    requestRecord(runId, STAGE4_IDS.eval2, 2, R2, 2, STAGE4_HASHES.r2, R2_TEXT, [
      { id: STAGE4_FINDINGS.oldReq, seat: "requirement", severity: "blocking", status: "open" },
      { id: STAGE4_FINDINGS.oldFeas, seat: "feasibility", severity: "blocking", status: "open" },
    ]),
  );
  writeJson(path.join(evalDir, "input-snapshot.json"), inputSnapshot(runId, STAGE4_IDS.eval2, 2, R2, STAGE4_HASHES.r2));
  const reviewerPrior: Record<Seat, Json[]> = {
    requirement: [{
      finding_id: STAGE4_FINDINGS.oldReq, resolution: "resolved", reason: "已补充范围外说明",
      evidence: [{ source: "proposal", ref: `${R2}#scope`, quote: STAGE4_TOKENS.r2 }],
    }],
    feasibility: [{
      finding_id: STAGE4_FINDINGS.oldFeas, resolution: "unresolved", reason: "仍缺少回滚演练证据",
      evidence: [{ source: "proposal", ref: `${R2}#rollback`, quote: "只有概要" }],
    }],
    delivery: [{
      finding_id: STAGE4_FINDINGS.oldDelivery, resolution: "withdrawn", reason: "评审确认该意见依据不足",
      evidence: [{ source: "discussion", ref: "disc-02", quote: "评审撤回说明" }],
    }],
  };
  const findingsBySeat: Record<Seat, Json[]> = {
    requirement: [finding(STAGE4_FINDINGS.req, "requirement", R2, {
      severity: "blocking",
      kind: "owner_decision",
      category: "scope_choice",
      claim: STAGE4_TOKENS.currentClaim,
      missing_material: `${STAGE4_TOKENS.missingMaterial} 的明确取舍`,
    })],
    feasibility: [finding(STAGE4_FINDINGS.feas, "feasibility", R2, {
      severity: "blocking",
      kind: "fixable",
      category: "rollback_gap",
      claim: "缺少回滚演练证据",
    })],
    delivery: [finding(STAGE4_FINDINGS.delivery, "delivery", R2, {
      severity: "advisory",
      kind: "fixable",
      category: "delivery_gap",
      claim: STAGE4_TOKENS.advisoryClaim,
    })],
  };
  for (const seat of STAGE4_SEATS) {
    writeJson(
      path.join(evalDir, "reviews", `${seat}.json`),
      reviewRecord(STAGE4_IDS.eval2, 2, seat, R2, STAGE4_HASHES.r2, findingsBySeat[seat], reviewerPrior[seat]),
    );
  }
  writeJson(
    path.join(evalDir, "decision.json"),
    decision(STAGE4_IDS.eval2, 2, R2, STAGE4_HASHES.r2, {
      outcome: "needs_human",
      rule_id: STAGE4_TOKENS.ruleId,
      reason_codes: [STAGE4_TOKENS.reasonCode, "BLOCKING_OPEN"],
      open_blocking_finding_ids: [STAGE4_FINDINGS.req, STAGE4_FINDINGS.feas],
      advisory_finding_ids: [STAGE4_FINDINGS.delivery],
      prior_finding_results: [
        { finding_id: STAGE4_FINDINGS.oldReq, seat: "requirement", resolution: "resolved", closed: true, reason: "已补充范围外说明" },
        { finding_id: STAGE4_FINDINGS.oldFeas, seat: "feasibility", resolution: "unresolved", closed: false, reason: "仍缺少回滚演练证据" },
        { finding_id: STAGE4_FINDINGS.oldDelivery, seat: "delivery", resolution: "withdrawn", closed: true, reason: "评审确认该意见依据不足" },
      ],
      budget: { max_revisions: 2, revisions_used: 1, revisions_remaining: 1 },
      next_action: { type: "needs_human" },
    }),
  );
  writeJson(path.join(evalDir, "human-decisions", `${STAGE4_IDS.hd1}.json`), {
    schema_version: "se.evaluation.human_decision.v1",
    human_decision_id: STAGE4_IDS.hd1,
    evaluation_id: STAGE4_IDS.eval2,
    cycle_id: STAGE4_IDS.cycle,
    round_no: 2,
    proposal_revision_id: R2,
    proposal_hash: STAGE4_HASHES.r2,
    decision: "accept",
    reason: `${STAGE4_TOKENS.hdReason} 已知风险可接受，按条件进入需求阶段`,
    required_changes: [STAGE4_TOKENS.hdRequired, STAGE4_TOKENS.hdWaiverCondition],
    extra_revisions: 0,
    waivers: [{
      finding_id: STAGE4_FINDINGS.req,
      reason: "需求阶段补充显式验收项即可控制风险",
      accepted_risk: STAGE4_TOKENS.hdWaiverRisk,
      conditions: [STAGE4_TOKENS.hdWaiverCondition],
    }],
    conditions: [STAGE4_TOKENS.hdRequired, STAGE4_TOKENS.hdWaiverCondition],
    automation_decision_id: "evaldec-0002",
    command_file: "22222222-2222-4222-8222-222222222222.json",
    created_at: "2026-12-19T10:00:00Z",
  });
  writeText(
    path.join(evalDir, "human-decisions", `${STAGE4_IDS.hd1}.md`),
    [
      "# 人工决定报告",
      "",
      "## 决定",
      "接受（accept）",
      "",
      "## 理由",
      `${STAGE4_TOKENS.hdReason} 已知风险可接受`,
      "",
      "## 豁免的问题与接受的风险",
      `${STAGE4_TOKENS.hdWaiverRisk} 需要下游约束兜底`,
      "",
      "## 下游约束",
      `${STAGE4_TOKENS.hdRequired} 与 ${STAGE4_TOKENS.hdWaiverCondition}`,
      "",
      "## 对应自动评价",
      "evaldec-0002",
      "",
      STAGE4_TOKENS.hdReport,
      "",
    ].join("\n"),
  );
  writeText(path.join(evalDir, "evaluation.md"), reportText(STAGE4_IDS.eval2, STAGE4_TOKENS.e2Report));
}

function writeAcceptances(runDir: string): void {
  writeJson(path.join(runDir, "acceptances", `${STAGE4_IDS.acceptanceValid}.json`), {
    schema_version: "se.evaluation.acceptance_record.v1",
    acceptance_id: STAGE4_IDS.acceptanceValid,
    cycle_id: STAGE4_IDS.cycle,
    evaluation_id: STAGE4_IDS.eval2,
    decision_id: "evaldec-0002",
    human_decision_id: STAGE4_IDS.hd1,
    acceptance_kind: "human_waiver",
    proposal_revision_id: STAGE4_IDS.r2,
    proposal_hash: STAGE4_HASHES.r2,
    proposal_path: `targets/${STAGE4_IDS.r2}.md`,
    goal_ref: {
      goal_id: "goal-0001",
      version: STAGE4_IDS.goalVersion,
      content_hash: STAGE4_HASHES.goal,
      path: "targets/goal.json",
    },
    waived_blocking_findings: [{
      finding_id: STAGE4_FINDINGS.req,
      seat: "requirement",
      claim: STAGE4_TOKENS.currentClaim,
      risk: STAGE4_TOKENS.hdWaiverRisk,
      reason: "需求阶段补充显式验收项即可控制风险",
      conditions: [STAGE4_TOKENS.hdWaiverCondition],
    }],
    conditions: [STAGE4_TOKENS.hdRequired, STAGE4_TOKENS.hdWaiverCondition],
    advisory_findings: [{
      finding_id: STAGE4_FINDINGS.delivery,
      seat: "delivery",
      claim: STAGE4_TOKENS.advisoryClaim,
      required_change: "交付阶段补充验证记录",
    }],
    accepted_at: "2026-12-19T10:10:00Z",
  });
  writeJson(path.join(runDir, "acceptances", `${STAGE4_IDS.acceptanceInvalid}.json`), {
    schema_version: "se.evaluation.acceptance_record.v1",
    acceptance_id: STAGE4_IDS.acceptanceInvalid,
    cycle_id: STAGE4_IDS.cycle,
    evaluation_id: STAGE4_IDS.eval1,
    decision_id: "evaldec-0001",
    human_decision_id: null,
    acceptance_kind: "auto",
    proposal_revision_id: STAGE4_IDS.r1,
    proposal_hash: STAGE4_HASHES.r1,
    proposal_path: `targets/${STAGE4_IDS.r1}.md`,
    goal_ref: {
      goal_id: "goal-0001",
      version: STAGE4_IDS.goalVersion,
      content_hash: STAGE4_HASHES.goal,
      path: "targets/goal.json",
    },
    waived_blocking_findings: [],
    conditions: [],
    advisory_findings: [],
    accepted_at: "2026-12-19T10:04:00Z",
  });
}

function writeLogs(runDir: string): void {
  const logDir = path.join(runDir, "logs", STAGE4_IDS.logTicket);
  writeJson(path.join(logDir, "result.json"), {
    ticket_id: STAGE4_IDS.logTicket,
    task_id: "T2.1",
    status: "DONE",
    outcome: "PASS",
    exit_code: 0,
  });
  writeText(path.join(logDir, "stdout.log"), `${STAGE4_TOKENS.logStdout} line 1\n${STAGE4_TOKENS.logStdout} line 2\n`);
  writeText(path.join(logDir, "run.txt"), `${STAGE4_TOKENS.logTxt}\n`);
}

/** 建立临时 run 目录并写入整套阶段 4 夹具；调用方负责登记 cleanup。 */
export function createStage4Run(prefix = "se-ui-54-"): RunDir {
  const run = createRunDir(prefix);
  const runDir = run.runDir;
  writeJson(path.join(runDir, "manifest.json"), manifest(run.runId));
  writeJson(path.join(runDir, "graph.json"), stage4Graph());
  writeStage4State(run);
  writeJson(path.join(runDir, "layout.json"), stage4Layout());
  writeText(path.join(runDir, "events.jsonl"), stage4EventsText(run.runId));
  writeJson(path.join(runDir, "targets", "goal.json"), goalRecord());
  writeText(path.join(runDir, "targets", `${STAGE4_IDS.r1}.md`), R1_TEXT);
  writeText(path.join(runDir, "targets", `${STAGE4_IDS.r2}.md`), R2_TEXT);
  writeArtifacts(runDir);
  writeLogs(runDir);
  writeText(path.join(runDir, "quarantine", STAGE4_IDS.needsHumanTask, "leak.txt"), "3\r\n");
  writeEvaluation1(runDir, run.runId);
  writeEvaluation2(runDir, run.runId);
  writeAcceptances(runDir);
  writeJson(
    path.join(runDir, "control", "rejected", `${STAGE4_IDS.rejectedUuid}.json`),
    { type: "rerun-ticket", task_id: STAGE4_IDS.runningTask },
  );
  writeJson(
    path.join(runDir, "control", "rejected", `${STAGE4_IDS.rejectedUuid}.reason.json`),
    { code: "TASK_RUNNING", message: "T2.2 still has a RUNNING ticket", at: "2026-12-19T10:12:00Z" },
  );
  return run;
}
