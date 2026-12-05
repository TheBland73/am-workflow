import type { Gate, GroupDetail, MeetingIssue } from "../../api/types";
import type { GateDecide } from "./gates";
import {
  GenericStageSections,
  Pager,
  ProposalSection,
  RequirementSection,
  ReviewSection,
} from "./pipeline-sections";
import type { StageKey, StageRow } from "./shared";
import { gateSection, SECTION_LABEL, sectionClass } from "./shared";

export { StepBar } from "./pipeline-steps";
export {
  GenericStageSections,
  IdeaSection,
  Pager,
  ProposalSection,
  RequirementSection,
  ReviewSection,
} from "./pipeline-sections";

/* ---------- 阶段装配：方案 → 评价 → 需求 → 通用段 + 分页 ---------- */

export type StageActions = {
  onGatesDone: () => void;
  onEditRoster: () => void;
  onDecideGate: GateDecide;
  /** 门卡判定失败（非 409）时催一次重取：让陈旧的确认点有机会被刷新掉。 */
  onResync?: () => void;
};

/**
 * 把「方案之后」的整条阶段链装在一起：纯展示与纯派生，数据、选中态与接口都在页面层。
 * 讨论段在它前面单独装配（聊天室有自己的滚动与输入框）。
 */
export function StageArea({
  detail,
  stageRows,
  stageBodies,
  shownKey,
  proposalBody,
  requirementBody,
  gates,
  actions,
  onSelectStage,
  onCopy,
  onDownload,
  onPatchIssue,
}: {
  detail: GroupDetail;
  stageRows: StageRow[];
  stageBodies: Record<string, string>;
  shownKey: StageKey;
  proposalBody: string;
  requirementBody: string;
  gates: Gate[];
  actions: StageActions;
  onSelectStage: (key: StageKey) => void;
  onCopy: () => void;
  onDownload: () => void;
  onPatchIssue: (issue: MeetingIssue, accepted: boolean) => Promise<void>;
}) {
  const gatesIn = (key: StageKey) => gates.filter((gate) => gateSection(gate) === key);
  const labelOf = (key: StageKey) =>
    stageRows.find((row) => row.key === key)?.label ?? SECTION_LABEL[key] ?? key;
  const waitReason = (key: StageKey): string => {
    const stage = detail.stages.find((item) => String(item.key) === key);
    if (detail.run.status === "failed") return "组会失败，这一段没有产出。";
    if (detail.run.status === "stopped") return "组会已停止，这一段没有产出。";
    if (stage?.state === "blocked") return `「${stage.label}」受阻，先处理上方的确认点。`;
    if (stage?.state === "active") return `「${stage.label}」正在进行，落稿后会出现在这里。`;
    if (stage?.state === "pending") return `还没走到「${stage.label}」：等前一段确认后再落稿。`;
    return "产物还在生成，稍后自动刷新。";
  };

  const issues = detail.meeting?.issues ?? [];
  // 评审结论取「最近一次已判定的评审门」：传给 GateList 的 gates 只有未决门，
  // 用它找 verdict 会在门一判定后就变空。
  const reviewGates = detail.gates.filter((gate) => gateSection(gate) === "review");
  const reviewDecided = [...reviewGates].reverse().find((gate) => gate.status !== "open") ?? null;
  const reviewDecision = ((reviewDecided ?? reviewGates[reviewGates.length - 1])?.decision ?? {}) as Record<string, unknown>;
  const reviewVerdict = String(
    reviewDecision.verdict ?? reviewDecision.result ?? reviewDecision.status ?? "",
  ).trim();

  const shownIndex = stageRows.findIndex((row) => row.key === shownKey);
  const prevRow = shownIndex > 0 ? stageRows[shownIndex - 1] : null;
  const nextRow =
    shownIndex >= 0 && shownIndex < stageRows.length - 1 ? stageRows[shownIndex + 1] : null;

  return (
    <>
      <ProposalSection
        body={proposalBody}
        shown={shownKey === "proposal"}
        className={sectionClass(shownKey, "proposal")}
        label={labelOf("proposal")}
        hint={waitReason("proposal")}
        gates={gatesIn("proposal")}
        onGatesDone={actions.onGatesDone}
        onEditRoster={actions.onEditRoster}
        onDecideGate={actions.onDecideGate}
        onResync={actions.onResync}
      />

      <ReviewSection
        issues={issues}
        verdict={reviewVerdict}
        shown={shownKey === "review"}
        className={sectionClass(shownKey, "review")}
        label={labelOf("review")}
        hint={waitReason("review")}
        gates={gatesIn("review")}
        onPatch={onPatchIssue}
        onGatesDone={actions.onGatesDone}
        onEditRoster={actions.onEditRoster}
        onDecideGate={actions.onDecideGate}
        onResync={actions.onResync}
      />

      <RequirementSection
        body={requirementBody}
        shown={shownKey === "requirement"}
        className={sectionClass(shownKey, "requirement")}
        label={labelOf("requirement")}
        hint={waitReason("requirement")}
        gates={gatesIn("requirement")}
        onCopy={onCopy}
        onDownload={onDownload}
        onGatesDone={actions.onGatesDone}
        onEditRoster={actions.onEditRoster}
        onDecideGate={actions.onDecideGate}
        onResync={actions.onResync}
      />

      <GenericStageSections
        rows={stageRows}
        stageBodies={stageBodies}
        shownKey={shownKey}
        classNameOf={(key) => sectionClass(shownKey, key)}
        hintOf={waitReason}
        gatesOf={gatesIn}
        onGatesDone={actions.onGatesDone}
        onEditRoster={actions.onEditRoster}
        onDecideGate={actions.onDecideGate}
        onResync={actions.onResync}
      />

      <Pager prev={prevRow} next={nextRow} onSelect={onSelectStage} />
    </>
  );
}
