/** 「工作流监视」tab：阶段级画布（只读）。 */
import { Empty } from "../../ui/mac/kit";
import { PlanCanvas, type CanvasEdge, type CanvasNode } from "../../ui/mac/graph/plan-canvas";

export interface FlowTabProps {
  empty: boolean;
  nodes: CanvasNode[];
  edges: CanvasEdge[];
  selected: string | null;
  onSelect: (uid: string | null) => void;
}

export function FlowTab({ empty, nodes, edges, selected, onSelect }: FlowTabProps) {
  return (
    <section className="mc-plan-sec">
      {empty ? (
        <div className="mc-plan-empty">
          <Empty
            icon="branch"
            title="还没有任务"
            hint="生成后这里按阶段汇总整条流水线。"
          />
        </div>
      ) : (
        <div className="mc-plan-canvas-wrap">
          <PlanCanvas
            nodes={nodes}
            edges={edges}
            selected={selected}
            onSelect={onSelect}
            readonly
            wrap={4}
            emptyHint="还没有任务"
          />
        </div>
      )}
    </section>
  );
}
