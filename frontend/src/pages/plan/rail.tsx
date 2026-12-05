/** 左侧进度栏：完成度 + 按阶段分组的一行式任务清单。 */
import { useEffect, useRef } from "react";
import { Empty } from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";
import { SplitHandle } from "../../ui/mac/split";
import { TaskMark } from "../../ui/mac/plan-mark";
import type { GraphColumn } from "./columns";
import { ROLE_LABEL } from "./format";
import { VersionBadge } from "./version";

export interface PlanRailProps {
  width: number;
  onResize: (delta: number) => void;
  donePct: number;
  doneCount: number;
  taskCount: number;
  empty: boolean;
  columns: GraphColumn[];
  closedPhases: string[];
  onTogglePhase: (key: string) => void;
  selectedUid: string | null;
  versionOf: Map<string, string>;
  onPick: (uid: string) => void;
  onOpenVersions: (uid: string) => void;
}

export function PlanRail({
  width, onResize, donePct, doneCount, taskCount, empty, columns,
  closedPhases, onTogglePhase, selectedUid, versionOf, onPick, onOpenVersions,
}: PlanRailProps) {
  const scrollRef = useRef<HTMLDivElement | null>(null);

  /* 画布上点节点里挂的任务 → 左侧栏要把它滚到眼前：
     用户点的是画布，视线在右边，左侧如果只是换了个高亮，等于没反应。 */
  useEffect(() => {
    if (!selectedUid) return;
    const host = scrollRef.current;
    if (!host) return;
    const hit = host.querySelector<HTMLElement>(`[data-task-uid="${selectedUid}"]`);
    hit?.scrollIntoView({ block: "nearest" });
  }, [selectedUid, closedPhases]);

  return (
    <>
      <aside className="mc-plan-rail" style={{ width }}>
        <div className="mc-plan-rail-head">
          <div className="mc-plan-rail-headrow">
            <span className="mc-plan-rail-title">进度</span>
            <span className={`mc-plan-rail-pct${donePct === 100 ? " is-full" : donePct > 0 ? " is-part" : ""}`}>
              {donePct}%
            </span>
          </div>
          <div className="mc-plan-rail-track" role="progressbar" aria-valuenow={donePct} aria-valuemin={0} aria-valuemax={100}>
            <i style={{ width: `${donePct}%` }} />
          </div>
          <div className="mc-plan-rail-meta">
            {doneCount} / {taskCount} 任务
          </div>
        </div>

        {empty ? (
          <div className="mc-plan-rail-empty">
            <Empty icon="file" title="还没有任务" hint="生成后按阶段列在这里。" />
          </div>
        ) : (
          <div className="mc-plan-rail-scroll" ref={scrollRef}>
            {columns.map((column) => {
              const closed = closedPhases.includes(column.key);
              const phaseDone = column.tasks.filter((task) => task.tone === "ok").length;
              const phasePct = column.tasks.length
                ? Math.round((phaseDone / column.tasks.length) * 100)
                : 0;
              return (
                <div className="mc-plan-rail-group" key={column.key}>
                  <button
                    type="button"
                    className={`mc-plan-rail-phase${closed ? " is-closed" : ""}`}
                    onClick={() => onTogglePhase(column.key)}
                    aria-expanded={!closed}
                    title={column.title}
                  >
                    <Icon name={closed ? "right" : "down"} size={11} />
                    <span className="mc-plan-rail-name">阶段 {column.index}</span>
                    <span
                      className={`mc-plan-rail-count${
                        column.tasks.length > 0 && phasePct === 100
                          ? " is-full"
                          : phaseDone > 0
                            ? " is-part"
                            : ""
                      }`}
                    >
                      {phaseDone}/{column.tasks.length}
                      <span className="mc-plan-rail-count-pct">({phasePct}%)</span>
                    </span>
                  </button>

                  {closed ? null : (
                    <div className="mc-plan-rail-tasks">
                      {column.tasks.map((task) => {
                        const on = selectedUid === task.uid;
                        const versionLabel = versionOf.get(task.uid);
                        /* 完成 = 校验通过；进行中 = 运行中/等待人工（有运行数据时才出现）；其余算未完成 */
                        const markState =
                          task.tone === "ok"
                            ? "done"
                            : task.tone === "run" || task.tone === "wait"
                              ? "doing"
                              : "todo";
                        return (
                          <button
                            key={task.uid}
                            type="button"
                            data-task-uid={task.uid}
                            className={[
                              "mc-plan-rail-task",
                              on ? "is-on" : "",
                              task.tone === "bad" ? " is-bad" : "",
                            ].join(" ").trim()}
                            onClick={() => onPick(task.uid)}
                            title={`${task.uid} · ${task.title}`}
                          >
                            <TaskMark state={markState} />
                            <span className="mc-plan-rail-task-main">
                              <span className="mc-plan-rail-task-title">{task.title}</span>
                              <span className="mc-task-ver-meta">
                                <span className="mc-plan-rail-task-meta">
                                  {task.uid} · {ROLE_LABEL[task.role]}
                                </span>
                                {versionLabel == null ? null : (
                                  <VersionBadge
                                    label={versionLabel}
                                    onOpen={() => onOpenVersions(task.uid)}
                                  />
                                )}
                              </span>
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </aside>

      <SplitHandle
        orientation="v"
        label="调整进度栏宽度"
        onDelta={onResize}
      />
    </>
  );
}
