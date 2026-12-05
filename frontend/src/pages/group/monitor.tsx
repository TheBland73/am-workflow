import type { GroupConvergence, GroupTurn, Participant } from "../../api/types";
import { GroupMonitor } from "../../ui/mac/group-monitor";
import type { MonitorPoint } from "../../ui/mac/group-monitor";
import type { Thinking } from "./shared";
import { CALL_LABEL } from "./shared";

/* ---------- 实时监看：心跳条 + 讨论室监视盘 ---------- */

/**
 * 这一段正在发生什么：心跳优先（模型正在算），其次看引擎给的段落状态。
 * 两条都说不出来就不占位。
 */
export function ThinkingStrip({
  thinking,
  stageActive,
  halted,
  stageLabel,
}: {
  thinking: Thinking | null;
  stageActive: boolean;
  halted: boolean;
  stageLabel: string;
}) {
  if (thinking) {
    const seconds = Math.max(1, Math.round(thinking.elapsed_s));
    return (
      <div className="gp-think">
        <span className="gp-think-bead" aria-hidden="true">
          <i className="gp-think-arc" />
        </span>
        <span className="gp-think-main" role="status">
          <b>{thinking.speaker}</b> 正在{CALL_LABEL[thinking.call] ?? "思考"}
        </span>
        {thinking.round ? <span className="gp-think-tag">第 {thinking.round} 轮</span> : null}
        <span className="gp-think-tag is-time">已 {seconds} 秒</span>
        <span className="gp-think-hint">生成中，暂无新发言</span>
      </div>
    );
  }
  if (stageActive && !halted) {
    return (
      <div className="gp-think">
        <span className="gp-think-bead" aria-hidden="true">
          <i className="gp-think-arc" />
        </span>
        <span className="gp-think-main" role="status">引擎正在推进「{stageLabel}」</span>
        <span className="gp-think-hint">上下文准备中</span>
      </div>
    );
  }
  return null;
}

/** 讨论室右侧的监视盘：收敛 / 轮次 / 消耗 / 组员。数据由父层统一订阅后传入。 */
export function MonitorPanel({
  convergence,
  turns,
  members,
  spentTokens,
  budgetTokens,
  live,
  stageLabel,
  openPoints,
}: {
  convergence: GroupConvergence;
  turns: GroupTurn[];
  members: Participant[];
  spentTokens: number;
  budgetTokens: number;
  live: boolean;
  stageLabel: string;
  openPoints: MonitorPoint[];
}) {
  return (
    <GroupMonitor
      convergence={convergence}
      turns={turns}
      members={members}
      spentTokens={spentTokens}
      budgetTokens={budgetTokens}
      live={live}
      stageLabel={stageLabel}
      openPoints={openPoints}
    />
  );
}
