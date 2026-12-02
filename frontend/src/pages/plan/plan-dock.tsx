/** 画布下方面板：计划活动流 + 快照版本列表（含恢复确认）。 */
import type { PlanActivityItem } from "../../api/types";
import type { SnapshotOption } from "../../ui/mac/snapshot-picker";
import { Chip, Empty } from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";
import { relTime } from "../../ui/mac/run-format";
import { KIND_LABEL, normalizeLines, stamp } from "./format";

export interface PlanDockProps {
  height: number;
  activityItems: PlanActivityItem[];
  activityVisible: PlanActivityItem[];
  showAllActivity: boolean;
  onToggleShowAll: () => void;
  activityError: string | null;
  snapshotRows: readonly SnapshotOption[];
  snapshotError: string | null;
  snapshotVersion: number;
  restoreTarget: number | null;
  onRestoreTarget: (version: number | null) => void;
  onRestore: (version: number) => void;
  restoring: boolean;
  locked: boolean;
}

export function PlanDock({
  height, activityItems, activityVisible, showAllActivity, onToggleShowAll,
  activityError, snapshotRows, snapshotError, snapshotVersion,
  restoreTarget, onRestoreTarget, onRestore, restoring, locked,
}: PlanDockProps) {
  return (
    <div className="mc-plan-lower" style={height ? { height } : undefined}>
      <section>
        <div className="mc-plan-sec-head">
          <b className="mc-plan-sec-title">计划活动</b>
          <span className="mc-plan-sec-note">{activityItems.length} 条</span>
          <div className="mc-plan-sec-more">
            {activityItems.length > 8 ? (
              <button
                type="button"
                className="mc-plan-link"
                onClick={onToggleShowAll}
              >
                {showAllActivity ? "只看最近 8 条" : `全部 ${activityItems.length} 条`}
              </button>
            ) : null}
          </div>
        </div>

        {activityError !== null ? (
          <div className="mc-plan-errbar">
            <Icon name="alert" size={13} />
            <span>
              <b>活动</b>
              {activityError}
            </span>
          </div>
        ) : activityItems.length === 0 ? (
          <Empty icon="clock" title="还没有活动" hint="生成、校验、提交都会记在这里。" />
        ) : (
          activityVisible.map((item, index) => {
            const problems = normalizeLines(item.errors);
            const stats = item.stats;
            const sub = [
              item.version ? `v${item.version}` : "",
              item.ok === true ? "通过" : item.ok === false ? "未通过" : "",
              stats ? `${stats.tasks} 任务 · ${stats.covered}/${stats.sections} 章节` : "",
              problems.length > 0 ? `${problems.length} 错误` : "",
              item.run_id ? `RUN ${item.run_id}` : "",
            ].filter(Boolean).join(" · ");
            return (
              <div className="mc-plan-act-row" key={`${item.at ?? "t"}-${item.kind}-${index}`}>
                <span className="mc-plan-act-time">{stamp(item.at)}</span>
                <span className="mc-plan-act-kind">{KIND_LABEL[item.kind] ?? item.kind}</span>
                <span className="mc-plan-act-main">
                  <b className="mc-plan-act-title">{item.title || item.detail || "—"}</b>
                  {sub ? <span className="mc-plan-act-sub">{sub}</span> : null}
                </span>
              </div>
            );
          })
        )}
      </section>

      <section>
        <div className="mc-plan-sec-head">
          <b className="mc-plan-sec-title">快照</b>
          <span className="mc-plan-sec-note">
            {snapshotRows.length} 版 · 当前 v{snapshotVersion}
          </span>
        </div>

        {snapshotError !== null ? (
          <div className="mc-plan-errbar">
            <Icon name="alert" size={13} />
            <span>
              <b>快照</b>
              {snapshotError}
            </span>
          </div>
        ) : snapshotRows.length === 0 ? (
          <Empty icon="layers" title="还没有快照" hint="生成完成后会自动写入第一版。" />
        ) : (
          snapshotRows.map((row) => (
            <div className="mc-plan-snap-row" key={row.version}>
              <b className="mc-plan-snap-v">v{row.version}</b>
              <span className="mc-plan-snap-meta">
                {row.metrics?.task_count ?? "—"} 任务 · {row.metrics?.wave_count ?? "—"} 波 · {relTime(row.created_at)}
              </span>
              <span className={row.is_valid ? "mc-ok-mark" : undefined}>
                {row.is_valid ? <Icon name="checkCircle" size={13} /> : null}
                {/* 与页头版本下拉保持同一套语言：只有通过才上色。 */}
                <Chip tone={row.is_valid ? "ok" : undefined}>
                  {row.is_valid ? "有效" : "未通过"}
                </Chip>
              </span>
              {restoreTarget === row.version ? (
                <span className="mc-plan-snap-confirm">
                  <button
                    type="button"
                    className="mc-plan-link"
                    onClick={() => onRestore(row.version)}
                    disabled={restoring}
                  >
                    {restoring ? "恢复中…" : `确认恢复 v${row.version}`}
                  </button>
                  <button type="button" className="mc-plan-link" onClick={() => onRestoreTarget(null)}>
                    取消
                  </button>
                </span>
              ) : (
                <button
                  type="button"
                  className="mc-plan-link"
                  onClick={() => onRestoreTarget(row.version)}
                  disabled={locked}
                >
                  恢复
                </button>
              )}
            </div>
          ))
        )}
      </section>
    </div>
  );
}
