/**
 * 运行页左侧栏：人工门卡、进度、阶段列表。
 *
 * 阶段展开状态（closedPhases）与左栏宽度都留在 RunPage：前者来自用户的点击、
 * 后者要写进 localStorage，都是页面级状态，这里只按属性渲染。
 */
import type { Gate, Node, Snapshot } from "../../api/types";
import { Icon } from "../../ui/mac/icons";
import { Dot } from "../../ui/mac/kit";
import { CheckpointCard } from "../../ui/mac/checkpoint-card";
import { gateCardKind } from "../group/shared";
import { GateCard } from "./gate-card";
import { nodeTone } from "./format";

export function SideRail(p: {
  openGate: Gate | null;
  snapshot: Snapshot;
  held: Set<string>;
  doneCount: number;
  nodes: Node[];
  phaseCells: { phase: string; label: string; done: number; total: number; here: boolean; wait?: boolean }[];
  closedPhases: string[];
  setClosedPhases: (update: (previous: string[]) => string[]) => void;
  numbered: (node: Node) => string;
  openNode: (node: Node) => void;
  onRefresh: () => void;
}) {
  const { openGate, snapshot, held, doneCount, nodes, phaseCells, closedPhases, setClosedPhases, numbered, openNode, onRefresh } = p;
  /** 历史门 kind 为空但其实是会议升级门：靠节点类型兜底，别让它掉回工件卡。 */
  const openKind = gateCardKind(openGate);
  return (
    <>
          {openGate && openKind ? (
            <CheckpointCard
              gate={{ ...openGate, kind: openKind }}
              onDone={onRefresh}
              onResync={onRefresh}
            />
          ) : (
            <GateCard
              snapshot={snapshot}
              gate={openGate}
              heldCount={held.size}
              onDecided={onRefresh}
            />
          )}

          <section className="mc-side-sec">
            <div className="mc-side-head">
              <span className="mc-side-title">进度</span>
              <span className="mc-mono">{Math.round((doneCount / Math.max(1, nodes.length)) * 100)}%</span>
            </div>
            <div className="mc-prog">
              <i style={{ width: `${Math.round((doneCount / Math.max(1, nodes.length)) * 100)}%` }} />
            </div>
            <p className="mc-side-note">
              {doneCount} / {nodes.length} 节点完成
              {held.size ? ` · ${held.size} 被暂停` : ""}
            </p>
          </section>

          <section className="mc-side-sec">
            <div className="mc-side-head">
              <span className="mc-side-title">阶段</span>
              <span className="mc-side-note">
                {phaseCells.filter((cell) => cell.total > 0 && cell.done === cell.total).length} / {phaseCells.length} 完成
              </span>
            </div>
            <div className="mc-phase-groups">
              {phaseCells.map((cell, index) => {
                const expanded = !closedPhases.includes(cell.phase);
                const list = nodes.filter((node) => node.phase === cell.phase);
                return (
                  <div className="mc-phase-group" key={cell.phase}>
                    <button
                      type="button"
                      className={`mc-phase-card${cell.here ? " is-here" : ""}`}
                      aria-expanded={expanded}
                      onClick={() => setClosedPhases((previous) => (previous.includes(cell.phase)
                        ? previous.filter((item) => item !== cell.phase)
                        : [...previous, cell.phase]))}
                    >
                      <Icon name={expanded ? "down" : "right"} size={10} className="mc-phase-caret" />
                      <span className="mc-phase-card-name">
                        {String(index + 1).padStart(2, "0")}
                        {" "}
                        {cell.label}
                      </span>
                      <span className={`mc-phase-count${cell.total > 0 && cell.done === cell.total ? " is-done" : ""}`}>
                        {cell.done}/{cell.total || "—"}
                      </span>
                    </button>
                    {expanded ? (
                      <div className="mc-phase-tasks">
                        {list.length === 0 ? (
                          <p className="mc-side-note">这个阶段还没有节点。</p>
                        ) : list.map((node) => (
                          <button
                            key={node.id}
                            type="button"
                            className="mc-phase-task"
                            onClick={() => openNode(node)}
                          >
                            <Dot tone={nodeTone(node.status)} />
                            <span className="mc-phase-task-code">{numbered(node)}</span>
                            <span className="mc-phase-task-name">{node.name}</span>
                          </button>
                        ))}
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
          </section>
    </>
  );
}
