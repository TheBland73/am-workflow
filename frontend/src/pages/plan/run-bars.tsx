/** 版本回看条 + 运行叠加条：只读提示与运行态控制。 */
import type { PlanSnapshot, Run } from "../../api/types";
import { Dot } from "../../ui/mac/kit";
import { Icon } from "../../ui/mac/icons";
import { phaseLabel, relTime, statusTone, STATUS_LABEL as RUN_STATUS_LABEL } from "../../ui/mac/run-format";

export interface PlanRunBarsProps {
  readOnly: boolean;
  viewing: number | null;
  snapLoading: boolean;
  past: PlanSnapshot | null;
  snapshotVersion: number;
  onExitView: () => void;
  overlayRunId: string | null;
  overlayRun: Run | null;
  overlayError: boolean;
  runRunning: boolean;
  runPaused: boolean;
  runBusy: boolean;
  onTogglePause: () => void;
  onExitRun: () => void;
}

export function PlanRunBars({
  readOnly, viewing, snapLoading, past, snapshotVersion, onExitView,
  overlayRunId, overlayRun, overlayError, runRunning, runPaused, runBusy,
  onTogglePause, onExitRun,
}: PlanRunBarsProps) {
  return (
    <>
      {readOnly ? (
        <div className="mc-plan-runbar is-idle">
          <Icon name="layers" size={12} />
          <b className="mc-plan-runbar-title">正在查看 v{viewing}</b>
          <span className="mc-plan-runbar-meta">
            {snapLoading
              ? "载入该版本…"
              : `${past?.is_valid ? "校验通过" : "未通过校验"} · ${relTime(past?.created_at)} · 按该版章节分组`}
          </span>
          <span className="mc-plan-runbar-tools">
            <button
              type="button"
              className="mc-plan-link"
              onClick={onExitView}
            >
              返回最新 v{snapshotVersion}
            </button>
          </span>
        </div>
      ) : null}

      {overlayRunId ? (
        <div className={`mc-plan-runbar is-${overlayRun ? statusTone(overlayRun.status) : "idle"}`}>
          <Dot tone={overlayRun ? statusTone(overlayRun.status) : "idle"} />
          <b className="mc-plan-runbar-title">运行 {overlayRunId}</b>
          <span className="mc-plan-runbar-meta">
            {overlayRun
              ? `${RUN_STATUS_LABEL[overlayRun.status]} · ${phaseLabel(overlayRun.current_phase)} · ${
                  overlayRun.nodes_done ?? 0
                }/${overlayRun.nodes_total ?? 0} 节点`
              : overlayError
                ? "运行不存在或已删除"
                : "载入中…"}
            {overlayRun?.plan_version ? ` · 来自 v${overlayRun.plan_version}` : " · 非编排产生"}
          </span>
          {runRunning ? (
            <span className="mc-plan-runbar-hint">运行中不能改图，先暂停</span>
          ) : runPaused ? (
            <span className="mc-plan-runbar-hint is-ok">已暂停，可以改图</span>
          ) : null}
          <span className="mc-plan-runbar-tools">
            {overlayRun && (runRunning || runPaused) ? (
              <button
                type="button"
                className="mc-plan-link is-strong"
                disabled={runBusy}
                onClick={onTogglePause}
                title={runPaused ? "继续执行剩下的节点" : "在节点边界暂停，改完再继续"}
              >
                {runBusy
                  ? "处理中…"
                  : runPaused
                    ? "继续运行"
                    : "暂停改图"}
              </button>
            ) : null}
            <button
              type="button"
              className="mc-plan-link"
              onClick={onExitRun}
            >
              退出运行态
            </button>
          </span>
        </div>
      ) : null}
    </>
  );
}
