/** 「编排图表」tab：生成流 + 图例/边过滤 + 可编辑画布 + 下方面板拖拽柄。 */
import type { Ref } from "react";
import { Btn, Empty } from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";
import { SplitHandle } from "../../ui/mac/split";
import {
  EDGE_KINDS,
  EDGE_LOOK,
  PlanCanvas,
  type CanvasEdge,
  type CanvasNode,
  type NodeEditPatch,
  type Point,
  type RunNodeBadge,
} from "../../ui/mac/graph/plan-canvas";
import { FAMILY_STYLE, type NodeFamily } from "../../ui/mac/graph/node-visual";
import type { PlanEdgeKind } from "../../api/types";

export interface GraphTabProps {
  genText: string;
  streamRef: Ref<HTMLPreElement>;
  empty: boolean;
  locked: boolean;
  onGenerate: () => void;
  generatingBusy: boolean;
  families: NodeFamily[];
  hiddenKinds: PlanEdgeKind[];
  onToggleKind: (kind: PlanEdgeKind) => void;
  nodeCount: number;
  edgeCount: number;
  canvasFull: boolean;
  onToggleFull: () => void;
  nodes: CanvasNode[];
  edges: CanvasEdge[];
  runBadges?: Record<string, RunNodeBadge>;
  positions: Record<string, Point>;
  selectedId: string | null;
  onSelect: (uid: string | null) => void;
  onOpen: (uid: string) => void;
  onTaskOpen: (uid: string) => void;
  onMove: (uid: string, point: Point) => void;
  onConnect: (from: string, to: string) => void;
  onEdgeDelete: (from: string, to: string, kind?: PlanEdgeKind) => void;
  onNodeEdit: (uid: string, patch: NodeEditPatch) => Promise<void> | void;
  onNodesDelete: (uids: string[]) => void;
  onAddNode: () => void;
  nodeTypes: { type_key: string; name: string }[];
  roles: { role_key: string; name: string }[];
  readonly: boolean;
  undoCount: number;
  onUndo: () => void;
  compiling: boolean;
  onCompile: () => void;
  onResizeLower: (delta: number) => void;
}

export function GraphTab({
  genText, streamRef, empty, locked, onGenerate, generatingBusy,
  families, hiddenKinds, onToggleKind, nodeCount, edgeCount,
  canvasFull, onToggleFull, nodes, edges, runBadges, positions, selectedId,
  onSelect, onOpen, onTaskOpen, onMove, onConnect, onEdgeDelete, onNodeEdit,
  onNodesDelete, onAddNode, nodeTypes, roles, readonly,
  undoCount, onUndo, compiling, onCompile, onResizeLower,
}: GraphTabProps) {
  return (
    <>
      {genText ? (
        <div className="mc-plan-sec">
          <div className="mc-plan-sec-head">
            <b className="mc-plan-sec-title">生成流</b>
            <span className="mc-plan-sec-note">{genText.length} 字</span>
          </div>
          <pre className="mc-plan-stream" ref={streamRef}>{genText}</pre>
        </div>
      ) : null}

      <section className="mc-plan-sec is-bare">

        {empty ? (
          <div className="mc-plan-empty">
            <Empty
              icon="branch"
              title="还没有任务"
              hint="生成后每个设计阶段成一列，节点按阶段纵排，边是依赖。"
              action={locked ? undefined : (
                <Btn primary onClick={onGenerate} disabled={generatingBusy}>
                  生成任务
                </Btn>
              )}
            />
          </div>
        ) : (
          <>
            {/* 图例 + 边过滤：一行解决「这张卡是什么」「这条线是哪一类」两件事 */}
            <div className="mc-plan-gbar">
              <span className="mc-plan-gbar-title">流程图</span>
              <span className="mc-plan-gbar-group">
                <span className="mc-plan-gbar-note">图例</span>
                {families.map((family) => (
                  <span className="mc-plan-gbar-fam" key={family}>
                    <i
                      className="mc-plan-gbar-famdot"
                      style={{ background: FAMILY_STYLE[family].accent }}
                    />
                    {FAMILY_STYLE[family].tag}
                  </span>
                ))}
              </span>
              <span className="mc-plan-gbar-group">
                <span className="mc-plan-gbar-note">连线</span>
                {EDGE_KINDS.map((kind) => {
                  const on = !hiddenKinds.includes(kind);
                  return (
                    <button
                      key={kind}
                      type="button"
                      className={`mc-plan-gbar-kind${on ? "" : " is-off"}`}
                      aria-pressed={on}
                      onClick={() => onToggleKind(kind)}
                    >
                      <i
                        className="mc-plan-gbar-kinddot"
                        style={{ background: EDGE_LOOK[kind].color }}
                      />
                      {kind.toUpperCase()}
                    </button>
                  );
                })}
              </span>
              <span className="mc-plan-gbar-count">
                {nodeCount} nodes · {edgeCount} edges
              </span>
            </div>
            <div className={`mc-plan-canvas-wrap${canvasFull ? " is-full" : ""}`}>
              <PlanCanvas
                nodes={nodes}
                edges={edges}
                runNodes={runBadges}
                hiddenKinds={hiddenKinds}
                positions={positions}
                fitKey={canvasFull ? "full" : "inline"}
                selected={selectedId}
                onSelect={onSelect}
                onOpen={onOpen}
                onTaskOpen={onTaskOpen}
                onMove={onMove}
                onConnect={onConnect}
                onEdgeDelete={onEdgeDelete}
                onNodeEdit={onNodeEdit}
                onNodesDelete={onNodesDelete}
                onAddNode={onAddNode}
                nodeTypes={nodeTypes}
                roles={roles}
                readonly={readonly}
                toolbarExtra={
                  <>
                    {locked ? null : (
                      <>
                        <button
                          type="button"
                          className="mc-plan-canvas-full"
                          onClick={onUndo}
                          disabled={undoCount === 0}
                          title="撤销最近一次图改动（Ctrl/⌘+Z）：删连线、节点属性、布局"
                        >
                          <Icon name="back" size={12} />
                          撤销{undoCount > 0 ? ` ${undoCount}` : ""}
                        </button>
                        <button
                          type="button"
                          className="mc-plan-canvas-compile"
                          onClick={onCompile}
                          disabled={compiling}
                          title="按这份计划编译节点与连线"
                        >
                          <Icon name="branch" size={12} />
                          {compiling ? "Compiling" : "Compile"}
                        </button>
                        <button type="button" className="mc-plan-canvas-full" onClick={onAddNode}>
                          <Icon name="plus" size={12} />
                          新建节点
                        </button>
                      </>
                    )}
                  <button
                    type="button"
                    className="mc-plan-canvas-full"
                    aria-pressed={canvasFull}
                    title={canvasFull ? "退出沉浸（Esc）" : "沉浸：整屏看编排"}
                    onClick={onToggleFull}
                  >
                    <Icon name={canvasFull ? "back" : "open"} size={12} />
                    {canvasFull ? "退出沉浸" : "沉浸"}
                  </button>
                  </>
                }
              />
            </div>
          </>
        )}
      </section>

      <SplitHandle
        orientation="h"
        label="调整活动区高度"
        onDelta={onResizeLower}
      />
    </>
  );
}
