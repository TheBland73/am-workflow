/** Evaluation overview, facts, decision, retrospective (spec-ui §3.3, PLAN §4). */
import {
  asArray,
  asObject,
  budgetView,
  collectAdvisory,
  collectNewFindings,
  collectPriorIds,
  collectRetroResults,
  isEvaluationStatus,
  openBlockingCounts,
  outcomeLabel,
  text,
  type EvaluationData,
  type FileState,
  type JsonObject,
  type RunState,
} from "../../domain";
import { useEvaluationData } from "../../state";
import { CyclePanels } from "./CyclePanels";
import { ReviewCards } from "./ReviewCards";

function fileOk<T>(file: FileState<T>): T | null {
  return file.state === "ok" ? file.data : null;
}

function Facts({ data, evaluation, evaluationId }: {
  data: EvaluationData;
  evaluation: JsonObject;
  evaluationId: string | null;
}) {
  const request = fileOk(data.request);
  const requestGoal = asObject(request?.goal_ref);
  const requestProposal = asObject(request?.proposal);
  const planRef = asObject(request?.plan_ref);
  const decision = fileOk(data.decision);
  const budget = budgetView(decision, evaluation);
  const goalText = request ? `${text(requestGoal?.version)} · ${text(requestGoal?.content_hash)}` : "—";
  const proposalText = requestProposal
    ? `${text(requestProposal.revision_id)} · ${text(requestProposal.content_hash)}`
    : `${text(evaluation.current_proposal_revision_id)} · ${text(evaluation.current_proposal_hash)}`;
  const versionsText = request
    ? `${text(planRef?.plan_id)} · ${text(request.policy_version)} · ${text(request.checklist_version)} · ${text(request.template_version)}`
    : "—";
  const round = request?.round_no ?? evaluation.current_round;
  return (
    <section data-testid="evaluation-detail" data-evaluation-id={evaluationId ?? "—"} className="se-panel">
      <h3 className="se-panel-title">评价详情 {evaluationId ?? "—"}</h3>
      {evaluationId ? <div data-testid={`eval-round-${evaluationId}`}>当前评价：{evaluationId}</div> : null}
      <div data-testid="evaluation-facts">
        <div data-testid="fact-goal">目标版本与哈希：{goalText}</div>
        <div data-testid="fact-proposal">方案版本与哈希：{proposalText}</div>
        <div data-testid="fact-versions">规则与模板版本：{versionsText}</div>
        <div data-testid="fact-round">第 {text(round)} 轮</div>
        <div data-testid="fact-remaining">剩余修改次数：{budget.remaining}</div>
      </div>
    </section>
  );
}

function DecisionCard({ decision }: { decision: FileState<JsonObject> }) {
  if (decision.state === "missing" || decision.state === "unreadable") {
    return (
      <section data-testid="decision-card" data-outcome={decision.state} data-rule-id="—" className="se-panel">
        <h3 className="se-panel-title">规则决定</h3>
        <div>自动结论：—（{decision.state === "missing" ? "not produced" : "unreadable"}）</div>
        <div>状态：{decision.state}</div>
      </section>
    );
  }
  const data = decision.data;
  const label = outcomeLabel(data.outcome);
  const outcomeAttr = label ? String(data.outcome) : "unknown";
  const ruleId = text(data.rule_id);
  const codes = asArray(data.reason_codes).map(String).join("、") || "—";
  const openIds = asArray(data.open_blocking_finding_ids).map(String);
  return (
    <section data-testid="decision-card" data-outcome={outcomeAttr} data-rule-id={ruleId} className="se-panel">
      <h3 className="se-panel-title">规则决定</h3>
      <div>自动结论：{label ?? "— 未知状态值"}</div>
      <div>规则：{ruleId}</div>
      <div>原因代码：{codes}</div>
      <div data-testid="decision-open-blocking">打开阻断项：{openIds.length > 0 ? openIds.join("、") : "无"}</div>
      <div data-testid="decision-counts">{openBlockingCounts(data)}</div>
    </section>
  );
}

function Retrospective({ data, evaluation }: { data: EvaluationData; evaluation: JsonObject }) {
  const decision = fileOk(data.decision);
  const request = fileOk(data.request);
  const reviews = (["requirement", "feasibility", "delivery"] as const).map((seat) => fileOk(data.reviews[seat]));
  const results = collectRetroResults(decision, reviews);
  const priorIds = collectPriorIds(decision, reviews, request);
  const newFindings = collectNewFindings(reviews, priorIds);
  const budget = budgetView(decision, evaluation);
  return (
    <section data-testid="retrospective" className="se-panel">
      <h3 className="se-panel-title">本轮复盘</h3>
      {results.map((item) => (
        <div key={item.findingId} data-testid={`retro-result-${item.findingId}`}>
          {item.findingId} · {item.resolution} · {item.reason}
        </div>
      ))}
      {newFindings.map((finding) => (
        <div key={finding.id} data-testid={`retro-new-${finding.id}`}>
          本轮新问题 · {finding.id} · {text(finding.raw.claim)}
        </div>
      ))}
      <div data-testid="retro-budget">
        预算：上限 {budget.max} · 已用 {budget.used} · 剩余 {budget.remaining} · 人工追加：{budget.adjustments}
      </div>
    </section>
  );
}

export function EvaluationPanel({ state, manifest }: { state: RunState | null; manifest?: Record<string, unknown> | null }) {
  const raw = state?.evaluation;
  const evaluation = raw && typeof raw === "object" && !Array.isArray(raw) ? raw as JsonObject : null;
  const signature = evaluation
    ? JSON.stringify([
        evaluation.current_evaluation_id, evaluation.current_round,
        evaluation.current_proposal_revision_id, evaluation.current_proposal_hash, evaluation.last_decision_id,
      ])
    : "";
  const data = useEvaluationData(evaluation, signature);
  if (!evaluation) {
    return (
      <section data-testid="evaluation-panel" className="se-panel">
        <h3 className="se-panel-title">评价</h3>
        <div data-testid="evaluation-unavailable">evaluation unavailable</div>
      </section>
    );
  }
  const statusRaw = evaluation.status;
  const statusKnown = isEvaluationStatus(statusRaw);
  const status = statusKnown ? String(statusRaw) : "unknown";
  const expectedIdRaw = typeof evaluation.current_evaluation_id === "string" ? evaluation.current_evaluation_id : "";
  const expectedId = /^eval-\d{4}$/.test(expectedIdRaw) ? expectedIdRaw : null;
  const loadedForCurrent = data.loaded && data.evaluationId === expectedId && expectedId !== null;
  const decisionData = loadedForCurrent ? fileOk(data.decision) : null;
  const decisionLoaded = loadedForCurrent && data.decision.state === "ok";
  const requestData = loadedForCurrent ? fileOk(data.request) : null;
  const reviewFiles = loadedForCurrent
    ? (["requirement", "feasibility", "delivery"] as const).map((seat) => data.reviews[seat])
    : [];
  const reviewData = reviewFiles.map((file) => (file.state === "ok" ? file.data : null));
  const executionFailed = statusKnown && (
    statusRaw === "execution_failed" || asObject(evaluation.waiting_human)?.reason === "execution_failed"
  );
  const label = decisionData ? outcomeLabel(decisionData.outcome) : null;
  const outcomeUnknown = decisionLoaded && label === null;
  const blockingCount = asArray(decisionData?.open_blocking_finding_ids).length;
  let reason = "正在读取评价记录";
  if (decisionLoaded) {
    if (label === "通过") reason = "没有未解决的必须修改问题";
    else if (label === "退回修改") reason = `有 ${blockingCount} 条必须修改问题`;
    else if (label === "等待人工决定") reason = "需要人工决定处理方式";
    else reason = "决定结果未知（未知状态值）";
  } else if (executionFailed) reason = "评审执行失败，方案尚未被评价";
  else if (expectedId === null) {
    reason = statusKnown && statusRaw === "pending"
      ? "尚未开始评价（not evaluated）"
      : "评价尚未开始或缺少有效评价编号";
  } else if (loadedForCurrent && data.decision.state === "missing") reason = "尚未形成正式决定（decision not produced）";
  else if (loadedForCurrent && data.decision.state === "unreadable") reason = "决定记录无法解析";
  const advisory = collectAdvisory(reviewData);
  const warnings: string[] = [];
  if (!statusKnown || outcomeUnknown) warnings.push("未知状态值");
  if (expectedId === null && !(statusKnown && statusRaw === "pending")) warnings.push("缺少有效评价编号");
  if (loadedForCurrent) {
    for (const seat of ["requirement", "feasibility", "delivery"] as const) {
      const fileState = data.reviews[seat].state;
      if (fileState !== "ok") warnings.push(`review ${seat} ${fileState}`);
    }
    if (data.decision.state !== "ok") warnings.push(`decision ${data.decision.state}`);
    if (data.request.state !== "ok") warnings.push(`request ${data.request.state}`);
    if (data.goal.state !== "ok") warnings.push(`goal ${data.goal.state}`);
  }
  const revision = text(evaluation.current_proposal_revision_id, text(asObject(requestData?.proposal)?.revision_id));
  const round = text(requestData?.round_no ?? evaluation.current_round);
  const overviewBudget = budgetView(decisionData, evaluation);
  const progress = `${overviewBudget.used} / ${overviewBudget.max}`;
  const outcomeChinese = label ?? "—";
  return (
    <section data-testid="evaluation-panel" className="se-panel">
      <h3 className="se-panel-title">评价</h3>
      <div data-testid="evaluation-overview" data-status={status} className="se-panel">
        <div>状态：{statusKnown ? status : "— 未知状态值"}</div>
        <div>方案修订：{revision} · 第 {round} 轮 · 修改进度：{progress}</div>
        <div>结果：{outcomeChinese} · {reason}</div>
        <div data-testid="evaluation-advisory">
          建议：{advisory.length > 0
            ? advisory.map((item) => `${item.id} ${text(item.raw.claim)}`).join("；")
            : "无"}
        </div>
        <div data-testid="evaluation-warnings">警告：{warnings.length > 0 ? warnings.join("；") : "无"}</div>
      </div>
      {loadedForCurrent ? (
        <>
          <Facts data={data} evaluation={evaluation} evaluationId={data.evaluationId} />
          <ReviewCards reviews={data.reviews} />
          <DecisionCard decision={data.decision} />
          <Retrospective data={data} evaluation={evaluation} />
          <CyclePanels
            evaluation={evaluation}
            evaluationId={data.evaluationId ?? ""}
            request={requestData}
            decision={data.decision}
            manifest={manifest ?? null}
          />
        </>
      ) : null}
    </section>
  );
}

