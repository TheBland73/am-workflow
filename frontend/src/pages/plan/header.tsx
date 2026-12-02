/** 计划页头部：标题 + 状态胶囊 + 版本选择 + 动作按钮组。 */
import type { PlanHeader } from "../../api/types";
import type { SnapshotOption } from "../../ui/mac/snapshot-picker";
import { Btn, Dot, IconButton, PageHeader } from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";
import { SnapshotPicker } from "../../ui/mac/snapshot-picker";
import { absTime, relTime } from "../../ui/mac/run-format";
import { PLAN_TONE, STATUS_LABEL } from "./format";

export interface PlanPageHeaderProps {
  plan: PlanHeader;
  planId: string;
  snapshots: SnapshotOption[];
  snapshotVersion: number;
  viewing: number | null;
  onViewing: (version: number | null) => void;
  onBack: () => void;
  onRefresh: () => void;
  onOpenSource: () => void;
  onEditTask: () => void;
  locked: boolean;
  hasSelection: boolean;
  onValidate: () => void;
  validating: boolean;
  empty: boolean;
  onOpenTeam: () => void;
  generating: boolean;
  onCancel: () => void;
  cancelling: boolean;
  onGenerate: () => void;
  generatingBusy: boolean;
  taskCount: number;
  onOpenRun: () => void;
  canCommit: boolean;
  onCommit: () => void;
  onArchive: () => void;
  archiving: boolean;
}

export function PlanPageHeader({
  plan, planId, snapshots, snapshotVersion, viewing, onViewing,
  onBack, onRefresh, onOpenSource, onEditTask, locked, hasSelection,
  onValidate, validating, empty, onOpenTeam,
  generating, onCancel, cancelling, onGenerate, generatingBusy, taskCount,
  onOpenRun, canCommit, onCommit, onArchive, archiving,
}: PlanPageHeaderProps) {
  return (
    <PageHeader
      title={plan.product_name || "未命名计划"}
      facts={(
        <>
          <span className="mc-run-status">
            <Dot tone={PLAN_TONE[plan.status] ?? "idle"} />
            {STATUS_LABEL[plan.status]}
          </span>
          <SnapshotPicker
            items={snapshots}
            current={snapshotVersion}
            viewing={viewing}
            onSelect={onViewing}
            onReset={() => onViewing(null)}
          />
          <span title={absTime(plan.updated_at)}>更新于 {relTime(plan.updated_at)}</span>
        </>
      )}
      right={(
        <div className="mc-plan-tools">
          <IconButton icon="back" label="返回计划列表" onClick={onBack} />
          <IconButton
            icon="refresh"
            label="刷新"
            onClick={onRefresh}
          />
          <IconButton icon="file" label="设计来源" onClick={onOpenSource} />
          <Btn onClick={onEditTask} disabled={locked || !hasSelection}>
            编辑任务
          </Btn>
          <Btn onClick={onValidate} disabled={validating || empty}>
            <Icon name="bolt" size={12} />校验
          </Btn>
          {/* 团队配置只有这一个入口：就地打开面板，一次配完当前计划的全部节点 */}
          <Btn onClick={onOpenTeam}>团队配置</Btn>
          {generating ? (
            <Btn onClick={onCancel} disabled={cancelling}>
              <Icon name="stop" size={12} />取消生成
            </Btn>
          ) : !locked ? (
            <Btn primary={empty} onClick={onGenerate} disabled={generatingBusy}>
              <Icon name="bolt" size={12} />{taskCount > 0 ? "重新生成" : "生成任务"}
            </Btn>
          ) : null}
          {plan.run_id ? (
            <Btn onClick={onOpenRun}>
              <Icon name="play" size={12} />打开运行
            </Btn>
          ) : null}
          {canCommit ? (
            <Btn primary onClick={onCommit}>
              <Icon name="check" size={12} />提交计划
            </Btn>
          ) : null}
          {!locked ? (
            <IconButton
              icon="trash"
              label="归档计划"
              onClick={onArchive}
              disabled={archiving}
            />
          ) : null}
        </div>
      )}
    />
  );
}
