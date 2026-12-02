/** 视图切换条：四个 tab 的计数与图表侧的辅助动作。 */
import { Tabs } from "../../ui/mac/kit";
import type { PlanTab } from "./columns";

export interface PlanViewBarProps {
  tab: PlanTab;
  onTab: (tab: PlanTab) => void;
  stageCount: number;
  activityCount: number;
  nodeCount: number;
  edgeCount: number;
  stageEdgeCount: number;
  focused: boolean;
  onClearFocus: () => void;
  onResetLayout: () => void;
  locked: boolean;
}

export function PlanViewBar({
  tab, onTab, stageCount, activityCount, nodeCount, edgeCount, stageEdgeCount,
  focused, onClearFocus, onResetLayout, locked,
}: PlanViewBarProps) {
  return (
    <div className="mc-plan-viewbar">
      <Tabs
        items={[
          { value: "tasks", label: "任务明细" },
          /* 计数一律取画布真正画出来的量：阶段 = 阶段卡数，任务 = 卡片数，
             不再用 tasks.length，避免「tab 写 19、画布画 18」。 */
          { value: "flow", label: "工作流监视", count: stageCount },
          { value: "activity", label: "具体活动", count: activityCount },
          { value: "graph", label: "编排图表", count: nodeCount },
        ]}
        value={tab}
        onChange={onTab}
      />
      <div className="mc-plan-viewbar-meta">
        <span className="mc-plan-sec-note">
          {tab === "graph"
            ? `${edgeCount} 条依赖`
            : tab === "flow"
              ? `${stageEdgeCount} 条阶段依赖`
              : ""}
        </span>
        {tab === "graph" && focused ? (
          <button type="button" className="mc-plan-link" onClick={onClearFocus}>
            清除聚焦
          </button>
        ) : null}
        {tab === "graph" ? (
          <button
            type="button"
            className="mc-plan-link"
            onClick={onResetLayout}
            disabled={locked}
          >
            重置排布
          </button>
        ) : null}
      </div>
    </div>
  );
}
