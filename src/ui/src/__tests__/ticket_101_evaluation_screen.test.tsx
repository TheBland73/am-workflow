import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { contentHash } from "../domain";
import type { EvaluationBundle, EvaluationLedger, JsonObject, Resource } from "../modules/evaluation/loader";
import { EvaluationScreen } from "../modules/evaluation";

const ok = <T,>(data: T, path = "fixture.json"): Resource<T> => ({ path, state: "ok", data });
const missing = <T,>(): Resource<T> => ({ path: "evaluations/eval-0002/reviews/delivery.json", state: "error", error: { kind: "missing", reason: "文件不存在" } });
const REV = "proposal-0001-r2";
const TARGET = "# 冻结方案\n\n原文不改写。\n";
const HASH = contentHash(TARGET);

function fixture(): EvaluationLedger {
  const bundle: EvaluationBundle = {
    id: "eval-0002",
    request: ok({ evaluation_id: "eval-0002", round_no: 2, cycle_id: "ecycle-0001", proposal: { revision_id: REV, revision_no: 2, content_hash: HASH, full_text: TARGET } }, "evaluations/eval-0002/request.json"),
    plan: ok({ plan_id: "evalplan-0001", max_revisions: 2, template_version: "se.evaluation.report.v1" }),
    inputSnapshot: ok({ round_no: 2, proposal_hash: HASH, request_hash: "sha256:11" }),
    decision: ok({
      decision_id: "evaldec-0002", outcome: "pass", policy_version: "se-evaluation-policy-v1",
      next_action: { type: "accept" }, open_blocking_finding_ids: [], reason_codes: ["all_blocking_cleared"],
      budget: { revisions_used: 1, revisions_remaining: 1, max_revisions: 2 },
      target: { proposal_revision_id: REV, content_hash: HASH },
      prior_finding_results: [{ finding_id: "eval-0001/requirement/F01", resolution: "resolved", reason: "已按证据关闭。", seat: "requirement" }],
    }),
    report: ok([
      "report_type: evaluation", "report_version: se.evaluation.report.v1", "evaluation_id: eval-0002", "",
      "# 多智能体评价报告", "", "## 结论", "", "<script>window.__evalXss=1</script>",
      "<img src=x onerror=\"window.__evalXss=2\">", "<a href=\"javascript:alert(1)\">伪造链接</a>", "", "- **只读**呈现。", "",
    ].join("\n"), "evaluations/eval-0002/evaluation.md"),
    revisionRequest: ok({ round_no: 1 }),
    authorResponse: ok({ round_no: 1 }),
    reviews: {
      requirement: ok({
        review_id: "eval-0002/requirement/R2", seat: "requirement", status: "complete",
        findings: [
          { id: "eval-0002/requirement/F01", seat: "requirement", severity: "blocking", kind: "fixable", status: "open", claim: "这条阻断仍需补证", required_change: "补齐可执行证据", evidence: [{ source: "goal", ref: "G-07", quote: "写入审计" }], target: { artifact: "proposal", quote: "原文片段" } },
          { id: "eval-0002/requirement/F02", seat: "requirement", severity: "advisory", kind: "fixable", status: "open", claim: "建议补一段示例" },
          { id: "eval-0002/requirement/F03", seat: "requirement", severity: "custom-level", kind: "custom-kind", status: "custom-status", claim: "未知枚举必须原样保留" },
        ],
        prior_finding_reviews: [{ finding_id: "eval-0001/requirement/F01", resolution: "resolved", reason: "已按证据关闭。" }],
      }, "evaluations/eval-0002/reviews/requirement.json"),
      feasibility: ok({ review_id: "eval-0002/feasibility/R2", seat: "feasibility", status: "complete", findings: [] }),
      delivery: missing<JsonObject>(),
    },
    targetPath: `targets/${REV}.md`, target: ok(TARGET, `targets/${REV}.md`),
    humanDecisions: [{
      id: "hd-0001",
      record: ok({
        human_decision_id: "hd-0001", evaluation_id: "eval-0002", automation_decision_id: "evaldec-0002",
        decision: "request_revision", extra_revisions: 1, round_no: 1, reason: "验收依据需要写得更具体。",
        required_changes: ["补齐断言", "写明剩余风险"], conditions: ["下一轮必须带证据"], waivers: [], created_at: "2026-12-22T10:00:00Z",
      }, "evaluations/eval-0002/human-decisions/hd-0001.json"),
      report: ok("# 人工决定报告\n\n只读原文。", "evaluations/eval-0002/human-decisions/hd-0001.md"),
    }],
  };
  return {
    state: ok({
      cycle_id: "ecycle-0001", status: "accepted", current_evaluation_id: "eval-0002", current_round: 2,
      current_proposal_revision_id: REV, current_proposal_hash: HASH, current_acceptance_id: "acceptance-0001",
      revisions_used: 1, max_revisions: 2, budget_adjustments: [{ human_decision_id: "hd-0001", extra_revisions: 1 }],
    }, "state.json#evaluation"),
    manifest: ok({ evaluation: { template_version: "se.evaluation.report.v1" } }),
    evaluations: [bundle],
    acceptances: [{
      id: "acceptance-0001",
      record: ok({
        schema_version: "se.evaluation.acceptance_record.v1", acceptance_id: "acceptance-0001", cycle_id: "ecycle-0001",
        evaluation_id: "eval-0002", decision_id: "evaldec-0002", acceptance_kind: "auto", proposal_revision_id: REV,
        proposal_hash: HASH, proposal_path: `targets/${REV}.md`, accepted_at: "2026-12-22T12:00:00Z",
        human_decision_id: null, goal_ref: { goal_id: "goal-0001", version: "v1", content_hash: HASH, path: "targets/goal.json" },
        waived_blocking_findings: [], conditions: [], advisory_findings: [],
      }, "acceptances/acceptance-0001.json"),
    }],
    notices: [],
  };
}

describe("#101 read-only evaluation dossier screen", () => {
  it("renders the accepted evidence, three seats, verdict, retro, human trace and source without write controls", () => {
    const ledger = fixture();
    const onSelect = vi.fn();
    const { container } = render(<EvaluationScreen ledger={ledger} runId="run-101" onSelect={onSelect} currentHref="/runs/run-101?tab=evaluation&evaluationId=eval-0002" />);
    const root = screen.getByRole("article", { name: "评价档案" });
    expect(within(screen.getByRole("complementary", { name: "运行当前评价状态" })).getByText("已接受 · 接受依据有效")).toBeInTheDocument();
    const status = screen.getByRole("complementary", { name: "运行当前评价状态" });
    expect(status.querySelector(".ev-status__summary")).toHaveTextContent("已接受 · 接受依据有效");
    expect(container.querySelector(".ev-rail")).toBeNull();
    expect(container.querySelector(".ev-workspace > .ev-main")).not.toBeNull();
    expect(screen.getByRole("navigation", { name: "评价轮次" })).toBeInTheDocument();
    expect(within(screen.getByRole("article", { name: "修订预算" })).getByText("3")).toBeInTheDocument();

    const requirement = screen.getByRole("article", { name: "评审席位：需求与范围" });
    expect(within(requirement).getByText("这条阻断仍需补证")).toBeInTheDocument();
    expect(requirement.querySelector(".ev-review__counts")).toHaveTextContent("1 条阻断项");
    expect(requirement.querySelector(".ev-review__counts")).toHaveTextContent("1 条建议项");
    expect(within(requirement).getByText("custom-level")).toBeInTheDocument();
    expect(within(requirement).getAllByText("custom-status")).toHaveLength(2);
    expect(within(requirement).getByText("补齐可执行证据")).toBeInTheDocument();
    expect(within(screen.getByRole("article", { name: "评审席位：交付与验证" })).getByText("本席位评审记录不存在")).toBeInTheDocument();

    const decision = screen.getByRole("article", { name: "自动评价决定" });
    expect(within(decision).getByText("通过")).toBeInTheDocument();
    expect(within(decision).getByText("可进入接受")).toBeInTheDocument();
    expect(within(decision).getByText(REV)).toBeInTheDocument();
    expect(within(decision).getByText("all_blocking_cleared")).toBeInTheDocument();
    expect(within(screen.getByRole("article", { name: "往轮问题复盘" })).getByText("已按证据关闭。")).toBeInTheDocument();

    const human = screen.getByRole("article", { name: "人工决定 hd-0001" });
    expect(within(human).getByText("要求修改")).toBeInTheDocument();
    expect(within(human).getByText("补齐断言")).toBeInTheDocument();
    expect(within(human).getByText("下一轮必须带证据")).toBeInTheDocument();
    const acceptance = screen.getByRole("article", { name: "接受记录 acceptance-0001" });
    expect(within(acceptance).getByText("有效 · 当前可消费")).toBeInTheDocument();
    expect(within(acceptance).getByText("自动接受")).toBeInTheDocument();

    expect(screen.getByText("冻结输入指纹").parentElement).toHaveTextContent("2 项");
    expect(screen.getByText("模板版本一致")).toBeInTheDocument();
    expect(screen.getByText("哈希吻合")).toBeInTheDocument();
    expect(container.querySelector("pre.ev-target__text")).toHaveTextContent("原文不改写");
    expect(container.querySelector('pre[aria-label="评价请求 原始 JSON"]')).toHaveTextContent('"evaluation_id": "eval-0002"');

    const paper = container.querySelector(".ev-paper:not(.ev-paper--nested)")!;
    expect(paper).toHaveTextContent("<script>window.__evalXss=1</script>");
    expect(paper).toHaveTextContent("<img src=x onerror=\"window.__evalXss=2\">");
    expect(paper).toHaveTextContent("<a href=\"javascript:alert(1)\">伪造链接</a>");
    expect(paper.querySelector("script,img,a")).toBeNull();
    expect((window as unknown as { __evalXss?: number }).__evalXss).toBeUndefined();
    expect(root.querySelectorAll("button,input,select,textarea,form")).toHaveLength(0);

    const round = within(screen.getByRole("navigation", { name: "评价轮次" })).getByRole("link", { name: /eval-0002/ });
    expect(round).toHaveAttribute("href", "/runs/run-101?tab=evaluation&evaluationId=eval-0002&round=2");
    fireEvent.click(round);
    expect(onSelect).toHaveBeenCalledWith("eval-0002");
  });

  it("keeps invalid acceptance and template mismatches visibly separate from a valid state name", () => {
    const ledger = fixture();
    const changed = structuredClone(ledger) as EvaluationLedger;
    const bundle = changed.evaluations[0]!;
    const raw = (changed.state as { data: JsonObject }).data;
    raw.current_proposal_revision_id = "proposal-0001-r9";
    raw.current_proposal_hash = `sha256:${"f".repeat(64)}`;
    (changed.manifest as { data: JsonObject }).data.evaluation = { template_version: "se.evaluation.report.v9" };
    (bundle.target as { data: string }).data = "# 被改写的冻结原文\n";
    render(<EvaluationScreen ledger={changed} runId="run-101" />);
    expect(within(screen.getByRole("complementary", { name: "运行当前评价状态" })).getByText("接受依据无效，不能消费")).toBeInTheDocument();
    const acceptance = screen.getByRole("article", { name: "接受记录 acceptance-0001" });
    expect(within(acceptance).getByText("失效 · 不可消费")).toBeInTheDocument();
    expect(acceptance).toHaveTextContent("不是当前方案修订版");
    expect(acceptance).toHaveTextContent("哈希不匹配当前方案指针");
    expect(screen.getByText("模板版本待核对")).toBeInTheDocument();
    expect(screen.getByText("未通过核对")).toBeInTheDocument();
    expect(screen.getByText("冻结方案原文与 request.json 记录的哈希不一致；只展示原文，不把它当成已核验的新版本。")).toBeInTheDocument();
  });

  it("explains absent pointers, empty rounds, invalid requested rounds and missing state without claiming pass", () => {
    const ledger = fixture();
    const { rerender } = render(<EvaluationScreen ledger={ledger} runId="run-101" requestedId="eval-0099" />);
    expect(screen.getByRole("alert")).toHaveTextContent("这份档案不在这轮里");
    expect(screen.queryByRole("article", { name: "自动评价决定" })).toBeNull();

    const noState: EvaluationLedger = {
      ...ledger, evaluations: [], acceptances: [],
      state: { path: "state.json#evaluation", state: "error", error: { kind: "unreadable", reason: "state.json 缺少 evaluation 状态对象" } },
    };
    rerender(<EvaluationScreen ledger={noState} runId="run-101" />);
    expect(screen.getByRole("complementary", { name: "运行当前评价状态" })).toHaveTextContent("当前评价状态未能读取");
    expect(screen.getByRole("note")).toHaveTextContent("state.json 缺少 evaluation 状态对象");
    expect(screen.getByRole("region", { name: "尚无评价记录" })).toHaveTextContent("evaluations/eval-NNNN/");
    expect(screen.queryByText("通过")).toBeNull();

    rerender(<EvaluationScreen ledger={ledger} runId="run-101" requestedId="eval-0002" invalidRound="2.5" />);
    expect(screen.getByText(/不是有效轮次，已忽略该筛选/)).toBeInTheDocument();
    rerender(<EvaluationScreen ledger={null} loading />);
    expect(screen.getByRole("status")).toHaveTextContent("正在翻阅评价档案");
    rerender(<EvaluationScreen ledger={null} error="网络断开" />);
    expect(screen.getByRole("alert")).toHaveTextContent("评价档案未能打开");
    expect(screen.getByRole("alert")).toHaveTextContent("网络断开");
  });

  it("keeps findings and source records collapsed by default without the removed overview callout", () => {
    const { container } = render(<EvaluationScreen ledger={fixture()} runId="run-101" />);
    expect(container.querySelector(".ev-glance")).toBeNull();
    expect(container.querySelector(".ev-attention")).toBeNull();

    const finding = container.querySelector<HTMLDetailsElement>(".ev-finding")!;
    expect(finding.open).toBe(false);
    expect(finding.querySelector("summary")).toHaveTextContent("这条阻断仍需补证");
    expect(finding.querySelector(".ev-finding__body")).toHaveTextContent("补齐可执行证据");

    const target = container.querySelector<HTMLDetailsElement>(".ev-target")!;
    expect(target.open).toBe(false);
    expect(target.querySelector("summary")).toHaveTextContent("展开冻结方案原文");
    expect(container.querySelector<HTMLDetailsElement>(".ev-raw")!.open).toBe(false);
  });
});
