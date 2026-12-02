/** 「任务明细」tab：按阶段分组的任务行。 */
import { Empty } from "../../ui/mac/kit";
import type { GraphColumn } from "./columns";
import { EFFORT_LABEL, ROLE_LABEL } from "./format";
import { VersionBadge } from "./version";

export interface TasksTabProps {
  empty: boolean;
  columns: GraphColumn[];
  selectedUid: string | null;
  versionOf: Map<string, string>;
  onPick: (uid: string) => void;
  onOpenVersions: (uid: string) => void;
}

export function TasksTab({
  empty, columns, selectedUid, versionOf, onPick, onOpenVersions,
}: TasksTabProps) {
  return (
    <section className="mc-plan-sec">
      {empty ? (
        <div className="mc-plan-empty">
          <Empty
            icon="file"
            title="还没有任务"
            hint="生成后每条任务一行，右侧的 v 号能翻它的历史版本。"
          />
        </div>
      ) : (
        <div className="mc-plan-groups">
          {columns.map((column) => (
            <div className="mc-plan-group" key={column.key}>
              <div className="mc-plan-group-head">
                <span className="mc-plan-group-index">
                  {String(column.index).padStart(2, "0")}
                </span>
                <span className="mc-plan-group-title">{column.title}</span>
                <span className="mc-plan-group-meta">{column.tasks.length} 任务</span>
              </div>
              {column.tasks.map((task) => {
                const on = selectedUid === task.uid;
                const versionLabel = versionOf.get(task.uid);
                return (
                  <button
                    key={task.uid}
                    type="button"
                    className={`mc-plan-row${on ? " is-on" : ""}`}
                    onClick={() => onPick(task.uid)}
                    title={`${task.uid} · ${task.title} · ${ROLE_LABEL[task.role]} · ${EFFORT_LABEL[task.effort]} · ${task.priority}`}
                  >
                    <span className="mc-plan-row-uid">{task.uid}</span>
                    <span className="mc-plan-row-title">{task.title}</span>
                    <span className="mc-plan-row-meta">
                      {ROLE_LABEL[task.role]} · {task.priority}
                    </span>
                    <span className="mc-plan-row-pt">
                      {versionLabel == null ? null : (
                        <VersionBadge
                          label={versionLabel}
                          onOpen={() => onOpenVersions(task.uid)}
                        />
                      )}
                    </span>
                    <span
                      className={`mc-plan-mark${
                        task.tone === "bad" ? " is-bad" : task.tone === "ok" ? " is-ok" : ""
                      }`}
                    />
                  </button>
                );
              })}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
