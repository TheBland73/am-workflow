import { describe, expect, it } from "vitest";
import type { Seat } from "../domain";
import { contentHash } from "../domain";
import type { AcceptanceBundle, EvaluationBundle, EvaluationLedger, HumanDecisionBundle, JsonObject, Resource } from "../modules/evaluation/loader";
import {
  assessAcceptance, decisionContext, findingsForReview, newFindings, projectBudget, reportVersionCheck,
  retroRows, summarizeStatus, targetIntegrity,
} from "../modules/evaluation/model";

const ok = <T,>(data: T, path = "fixture.json"): Resource<T> => ({ path, state: "ok", data });
const missing = <T,>(): Resource<T> => ({ path: "fixture.json", state: "error", error: { kind: "missing", reason: "文件不存在" } });
const REV = "proposal-0001-r2";
const TARGET = "# 冻结方案\n\n正文保持原样。\n";
const HASH = contentHash(TARGET);

function acceptance(overrides: JsonObject = {}): AcceptanceBundle {
  return {
    id: "acceptance-0001",
    record: ok({
      schema_version: "se.evaluation.acceptance_record.v1", acceptance_id: "acceptance-0001", cycle_id: "ecycle-0001",
      evaluation_id: "eval-0002", decision_id: "evaldec-0002", acceptance_kind: "auto", proposal_revision_id: REV,
      proposal_hash: HASH, proposal_path: `targets/${REV}.md`, accepted_at: "2026-12-22T12:00:00Z",
      human_decision_id: null, goal_ref: { goal_id: "goal-0001", version: "v1", content_hash: HASH, path: "targets/goal.json" },
      waived_blocking_findings: [], conditions: [], advisory_findings: [], ...overrides,
    }),
  };
}

function human(decision = "request_revision", extra: JsonObject = {}): HumanDecisionBundle {
  return {
    id: "hd-0001",
    record: ok({
      human_decision_id: "hd-0001", evaluation_id: "eval-0002", automation_decision_id: "evaldec-0002",
      decision, reason: "需要再说明验收依据。", required_changes: ["补齐断言", "澄清范围"], conditions: [],
      waivers: [], extra_revisions: 1, ...extra,
    }),
    report: ok("# 人工决定报告\n"),
  };
}

function fixture(overrides: { acceptance?: AcceptanceBundle; human?: HumanDecisionBundle[]; decision?: JsonObject; review?: JsonObject } = {}): EvaluationLedger {
  const request = {
    evaluation_id: "eval-0002", round_no: 2, cycle_id: "ecycle-0001",
    proposal: { revision_id: REV, revision_no: 2, content_hash: HASH, full_text: TARGET },
  };
  const matchedSeat: Record<Seat, Resource<JsonObject>> = {
    requirement: ok(overrides.review ?? {
      seat: "requirement", status: "complete",
      findings: [
        { id: "eval-0002/requirement/F01", seat: "requirement", severity: "blocking", kind: "fixable", status: "open", claim: "这里缺证据" },
        { id: "eval-0002/requirement/F02", seat: "requirement", severity: "advisory", kind: "fixable", status: "open", claim: "建议补一处示例" },
      ],
      prior_finding_reviews: [{ finding_id: "eval-0001/requirement/F01", resolution: "unresolved", reason: "仍未写清。", seat: "requirement" }],
    }),
    feasibility: ok({ seat: "feasibility", status: "complete", findings: [] }),
    delivery: missing(),
  };
  const bundle: EvaluationBundle = {
    id: "eval-0002", request: ok(request), plan: ok({ max_revisions: 2, template_version: "se.evaluation.report.v1" }),
    inputSnapshot: ok({ round_no: 2, proposal_hash: HASH }),
    decision: ok(overrides.decision ?? {
      decision_id: "evaldec-0002", outcome: "pass", next_action: { type: "accept" }, open_blocking_finding_ids: [],
      budget: { revisions_used: 1, revisions_remaining: 1, max_revisions: 2 }, target: { proposal_revision_id: REV },
      prior_finding_results: [{ finding_id: "eval-0001/requirement/F01", resolution: "resolved", reason: "已解决。", seat: "requirement" }],
    }),
    report: ok(`report_type: evaluation\nreport_version: se.evaluation.report.v1\nevaluation_id: eval-0002\n\n# 多智能体评价报告\n\n正文。\n`),
    revisionRequest: ok({ round_no: 2 }), authorResponse: ok({ round_no: 2 }), reviews: matchedSeat,
    targetPath: `targets/${REV}.md`, target: ok(TARGET, `targets/${REV}.md`), humanDecisions: overrides.human ?? [],
  };
  return {
    state: ok({
      cycle_id: "ecycle-0001", status: "accepted", current_evaluation_id: "eval-0002", current_proposal_revision_id: REV,
      current_proposal_hash: HASH, current_acceptance_id: "acceptance-0001", current_round: 2,
      revisions_used: 1, max_revisions: 2, budget_adjustments: [{ human_decision_id: "hd-0001", extra_revisions: 1 }],
    }, "state.json#evaluation"),
    manifest: ok({ evaluation: { template_version: "se.evaluation.report.v1" } }),
    evaluations: [bundle], acceptances: [overrides.acceptance ?? acceptance()], notices: [],
  };
}

describe("#101 evaluation projections preserve evidence and distinguish incomplete records", () => {
  it("accepts only a structurally valid record with matching frozen hash and current pointers", () => {
    const ledger = fixture();
    expect(assessAcceptance(ledger.acceptances[0]!, (ledger.state as { data: JsonObject }).data, ledger).valid).toBe(true);
    expect(summarizeStatus((ledger.state as { data: JsonObject }).data, ledger)).toMatchObject({ statusLabel: "已接受", tone: "ok", headline: "已接受 · 接受依据有效" });

    const hashBad = fixture({ acceptance: acceptance({ proposal_hash: `sha256:${"0".repeat(64)}` }) });
    expect(assessAcceptance(hashBad.acceptances[0]!, (hashBad.state as { data: JsonObject }).data, hashBad).errors.join(" ")).toContain("冻结方案哈希不匹配");
    expect(summarizeStatus((hashBad.state as { data: JsonObject }).data, hashBad)).toMatchObject({ statusLabel: "已接受", tone: "danger", headline: "接受依据无效，不能消费" });

    const wrongPointer = fixture();
    const raw = (wrongPointer.state as { data: JsonObject }).data;
    expect(assessAcceptance(wrongPointer.acceptances[0]!, { ...raw, current_acceptance_id: "acceptance-0009" }, wrongPointer).valid).toBe(false);
    expect(summarizeStatus({ ...raw, current_acceptance_id: null }, wrongPointer)).toMatchObject({ tone: "danger", headline: "状态记为已接受，却缺少当前接受记录" });
    expect(assessAcceptance(wrongPointer.acceptances[0]!, { ...raw, current_proposal_revision_id: "proposal-0001-r3" }, wrongPointer).valid).toBe(false);
  });

  it("keeps waiting, failure, pending and unknown states distinct instead of collapsing them into pass", () => {
    const ledger = fixture();
    const raw = (ledger.state as { data: JsonObject }).data;
    expect(summarizeStatus({ ...raw, status: "execution_failed", current_acceptance_id: null }, ledger)).toMatchObject({ statusLabel: "执行失败", tone: "danger" });
    expect(summarizeStatus({ ...raw, status: "waiting_human", current_acceptance_id: null, waiting_human: { reason: "needs_human" } }, ledger)).toMatchObject({ statusLabel: "等待人工决定", tone: "human" });
    expect(summarizeStatus({ ...raw, status: "waiting_human", current_acceptance_id: null, waiting_human: { reason: "execution_failed" } }, ledger)).toMatchObject({ tone: "danger" });
    expect(summarizeStatus({ ...raw, status: "waiting_human", current_acceptance_id: null, waiting_human: null }, ledger)).toMatchObject({ tone: "unknown", known: true });
    expect(summarizeStatus({ ...raw, status: "pending", current_acceptance_id: null }, ledger)).toMatchObject({ statusLabel: "尚未开始", tone: "neutral" });
    expect(summarizeStatus({ ...raw, status: "running", current_acceptance_id: null }, ledger)).toMatchObject({ statusLabel: "评价进行中", tone: "active" });
    expect(summarizeStatus({ ...raw, status: "terminated", current_acceptance_id: null }, ledger)).toMatchObject({ tone: "danger" });
    expect(summarizeStatus({ ...raw, status: "mystery", current_acceptance_id: null }, ledger)).toMatchObject({ statusLabel: "评价状态未识别", tone: "unknown", raw: "mystery" });
    expect(summarizeStatus({ ...raw, status: "pending", current_acceptance_id: null }, ledger)).not.toMatchObject({ tone: "ok" });
  });

  it("reports budget adjustments once and leaves recorded decision/state values and missing records visible", () => {
    const ledger = fixture();
    const raw = (ledger.state as { data: JsonObject }).data;
    expect(projectBudget(raw, ledger.evaluations[0]!, ledger)).toMatchObject({
      baseMax: "2", added: "1", effectiveMax: "3", used: "1", recordedRemaining: "1", adjustments: "hd-0001 +1",
    });
    // A human record is a fallback only when the state has no adjustments array.
    const withHuman = ledger.evaluations[0]!;
    const fallback = { ...withHuman, humanDecisions: [human()] };
    expect(projectBudget({ ...raw, budget_adjustments: undefined }, fallback, { ...ledger, evaluations: [fallback] })).toMatchObject({ added: "1", effectiveMax: "3" });
    const both = projectBudget({ ...raw, budget_adjustments: [{ human_decision_id: "hd-0001", extra_revisions: 1 }] }, fallback, ledger);
    expect(both.added).toBe("1");
    const missingDecision = { ...withHuman, decision: missing<JsonObject>(), plan: missing<JsonObject>() };
    expect(projectBudget({ ...raw, budget_adjustments: [] }, missingDecision, ledger)).toMatchObject({ baseMax: "2", effectiveMax: "2", used: "1", recordedRemaining: "1" });
  });

  it("verifies report template version and target hash without rewriting either original", () => {
    const ledger = fixture();
    expect(targetIntegrity(ledger.evaluations[0]!)).toMatchObject({ ok: true, expected: HASH, actual: HASH });
    expect(reportVersionCheck(ledger.evaluations[0]!, ledger)).toMatchObject({ ok: true, expected: "se.evaluation.report.v1", actual: "se.evaluation.report.v1" });
    const mismatch: EvaluationLedger = {
      ...ledger,
      manifest: ok({ evaluation: { template_version: "se.evaluation.report.v9" } }),
      evaluations: [{ ...ledger.evaluations[0]!, target: ok("# 被改写\n") }],
    };
    expect(targetIntegrity(mismatch.evaluations[0]!)).toMatchObject({ ok: false });
    expect(reportVersionCheck(mismatch.evaluations[0]!, mismatch)).toMatchObject({ ok: false, expected: "se.evaluation.report.v9", actual: "se.evaluation.report.v1" });
  });

  it("merges retrospective evidence with source tags, flags disagreement, and lists only new findings", () => {
    const ledger = fixture();
    const rows = retroRows(ledger.evaluations[0]!);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ findingId: "eval-0001/requirement/F01", conflict: true });
    expect(rows[0]!.sources).toEqual(["decision.prior_finding_results", "reviews.requirement.prior_finding_reviews"]);
    expect(newFindings(ledger.evaluations[0]!).map((item) => item.id)).toEqual([
      "eval-0002/requirement/F01", "eval-0002/requirement/F02",
    ]);
    const review = ledger.evaluations[0]!.reviews.requirement;
    expect(findingsForReview(review.state === "ok" ? review.data : null).warning).toBeNull();
    expect(findingsForReview({ seat: "requirement" }).warning).toContain("不能确认没有发现问题");
    expect(findingsForReview(null)).toEqual({ items: [], warning: null });
  });

  it("projects rule outcomes and next actions, and recognizes human decision kinds without inventing unknown values", () => {
    const ledger = fixture();
    expect(decisionContext(ledger.evaluations[0]!)).toMatchObject({ outcome: "pass", outcomeText: "通过", known: true, nextAction: "accept" });
    const waiting = fixture({ decision: { outcome: "needs_human", next_action: { type: "needs_human" }, open_blocking_finding_ids: ["eval-0002/requirement/F01", "eval-0002/delivery/F01"] } });
    expect(decisionContext(waiting.evaluations[0]!)).toMatchObject({ outcomeText: "等待人工决定", nextAction: "needs_human", blockingLine: "来自：1 条需求意见、1 条交付意见" });
    const unknown = fixture({ decision: { outcome: "surprise", next_action: { type: "mystery" } } });
    expect(decisionContext(unknown.evaluations[0]!)).toMatchObject({ known: false, outcomeText: null });
  });
});
