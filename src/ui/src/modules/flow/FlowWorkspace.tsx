import type { RefObject } from "react";
import type { GraphNodePoint, GraphViewport } from "./GraphCanvas.tsx";
import { GraphCanvas } from "./GraphCanvas.tsx";
import { FlowInspector } from "./Inspector.tsx";
import type { EvidenceIntent, FlowModel, FlowTreeItem, FlowViewName, InspectorModel } from "./model.ts";
import { TreeView } from "./TreeView.tsx";

export interface FlowWorkspaceProps {
  readonly model: FlowModel;
  readonly view: FlowViewName;
  readonly selectedRequested: string | null;
  readonly selectedCanonical: string | null;
  readonly inspector: InspectorModel;
  readonly positions: Readonly<Record<string, GraphNodePoint>>;
  readonly initialViewport: GraphViewport | null;
  readonly revealTick?: number;
  readonly presentationKey?: string;
  readonly inspectorRef?: RefObject<HTMLElement>;
  readonly readOnly: boolean;
  readonly jumpMessage: string | null;
  readonly loading?: boolean;
  readonly sliceMessage?: string | null;
  readonly onSelect: (id: string) => void;
  readonly onMoveNode: (id: string, point: GraphNodePoint) => void;
  readonly onViewportChange: (viewport: GraphViewport) => void;
  readonly onJumpEvidence: (intent: EvidenceIntent) => void;
}

function countsLine(model: FlowModel): string {
  return `${model.counts.nodes} 节点 · ${model.counts.edges} 边 · ${model.counts.tasks} 任务项 · ${model.counts.tickets} 票 · ${model.counts.attempts} 尝试`;
}

export function FlowWorkspace({
  model, view, selectedRequested, selectedCanonical, inspector, positions, initialViewport, revealTick = 0, presentationKey, inspectorRef,
  readOnly, jumpMessage, loading = false, sliceMessage = null, onSelect, onMoveNode, onViewportChange, onJumpEvidence,
}: FlowWorkspaceProps) {
  const selectTreeItem = (item: FlowTreeItem): void => {
    if (item.selectId !== undefined) onSelect(item.selectId);
  };
  return (
    <div className="flow-layout">
      <main className="flow-main">
        {sliceMessage !== null ? <div className="flow-slice-notice" role="status">{sliceMessage}</div> : null}
        {model.warnings.length > 0 ? (
          <details className="flow-warnings">
            <summary>解析提示 {model.warnings.length} 条</summary>
            <ul>{model.warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul>
          </details>
        ) : null}
        {loading ? (
          <div className="flow-loading" role="status" aria-live="polite">
            <span className="flow-loading-mark" aria-hidden="true" />
            <strong>正在读取运行流程</strong>
            <p>等待运行图与状态切片，尚未生成任何节点或边。</p>
          </div>
        ) : view === "graph" ? (
          model.nodes.length > 0 ? (
            <GraphCanvas
              key={`${model.source}:${presentationKey ?? ""}`}
              model={model}
              positions={positions}
              selectedId={selectedCanonical}
              initialViewport={initialViewport}
              revealTick={revealTick}
              readOnly={readOnly}
              presentationKey={presentationKey}
              onSelect={onSelect}
              onMoveNode={onMoveNode}
              onViewportChange={onViewportChange}
            />
          ) : (
            <div className="flow-empty">
              <span className="flow-kicker">EMPTY GRAPH</span>
              <h3>运行图暂无可显示的节点</h3>
              <p>{model.source === "state-only" ? "当前只加载到 state 切片；这里不把任务项伪造成节点或边。可切换到「结构化树」查看任务项。" : "运行图切片没有提供节点。可切换到「结构化树」查看任务项、票与尝试。"}</p>
            </div>
          )
        ) : (
          <div className="flow-tree-panel">
            <div className="flow-tree-panel-head">
              <span>结构化树</span>
              <small>{model.source === "state-only" ? "仅 state 任务项，未合成图结构" : "任务项按阶段 / 票 / 尝试 / 依赖分组"}</small>
            </div>
            <TreeView tree={model.tree} selectedCanonical={selectedCanonical} onSelect={onSelect} />
          </div>
        )}
      </main>
      <FlowInspector inspector={inspector} jumpMessage={jumpMessage} asideRef={inspectorRef} onSelect={onSelect} onJumpEvidence={onJumpEvidence} />
    </div>
  );
}

export function FlowHeader({
  model, view, selectedRequested, onViewChange,
}: {
  readonly model: FlowModel;
  readonly view: FlowViewName;
  readonly selectedRequested: string | null;
  readonly onViewChange: (view: FlowViewName) => void;
}) {
  return (
    <header className="flow-header">
      <div className="flow-header-copy">
        <span className="flow-kicker">FLOW / READ-ONLY INSPECTION</span>
        <h1 id="flow-title">运行流程</h1>
        <p>沿节点、任务项、票和尝试检查运行证据。图与树共享同一份投影；检查器只读取当前运行。</p>
        <div className="flow-meta-line">
          <span className={`flow-source-badge is-${model.source}`}>{model.source === "graph" ? "权威运行图" : model.source === "state-only" ? "仅 state 降级" : "暂无流程数据"}</span>
          <span>{countsLine(model)}</span>
          {selectedRequested !== null ? <span className="flow-selected-ref">当前引用 <code>{selectedRequested}</code></span> : null}
        </div>
      </div>
      <div className="flow-view-switch" role="group" aria-label="流程视图">
        <button type="button" aria-pressed={view === "graph"} className={view === "graph" ? "is-active" : ""} onClick={() => onViewChange("graph")}>
          <span>01</span><strong>运行图</strong><small>节点与边</small>
        </button>
        <button type="button" aria-pressed={view === "tree"} className={view === "tree" ? "is-active" : ""} onClick={() => onViewChange("tree")}>
          <span>02</span><strong>结构化树</strong><small>任务 / 票 / 尝试 / 依赖</small>
        </button>
      </div>
    </header>
  );
}
