import { useMemo } from "react";

import type { Gate, GroupDetail, GroupTurn } from "../../api/types";
import type { MonitorPoint } from "../../ui/mac/group-monitor";
import { ChatStream } from "../../ui/mac/chat-stream";
import { Icon } from "../../ui/mac/icons";
import { Btn } from "../../ui/mac/kit";
import type { GateDecide } from "./gates";
import { GateList } from "./gates";
import { MonitorPanel } from "./monitor";
import type { StageKey } from "./shared";
import { gateSection } from "./shared";
import { HaltBar } from "./todo";

/* ---------- 讨论段：回合流 + 监视盘 + 停机条 ---------- */

/**
 * 讨论室：左边逐条发言（含插话框），右边常驻监视盘。
 * 组会还没开场时退成一句说明；停在确认点上时补一条停机条。
 *
 * 组员名单与未决点由 `detail` 直接派生（只读、无自己的数据源）；
 * 选中态、订阅与所有接口都留在页面层。
 */
export function DiscussionSection({
  detail,
  turns,
  live,
  halted,
  busy,
  gates,
  shown,
  className,
  labelOf,
  onIntervene,
  onContinue,
  onSelectStage,
  onGatesDone,
  onEditRoster,
  onDecideGate,
  onResync,
}: {
  detail: GroupDetail;
  turns: GroupTurn[];
  live: boolean;
  halted: boolean;
  busy: boolean;
  gates: Gate[];
  shown: boolean;
  className: string;
  labelOf: (key: StageKey) => string;
  onIntervene: (text: string) => Promise<void>;
  onContinue: () => void;
  onSelectStage: (key: StageKey) => void;
  onGatesDone: () => void;
  onEditRoster: () => void;
  onDecideGate: GateDecide;
  /** 门卡判定失败（非 409）时催一次重取：讨论段的陈旧的确认点也能自愈。 */
  onResync?: () => void;
}) {
  const participantList = useMemo(
    () => (detail.meeting?.participants ?? []).filter((item) => item.status !== "removed"),
    [detail.meeting?.participants],
  );
  const participants = participantList.length;
  const memberNames = useMemo(
    () => participantList.map((item) => item.display_name),
    [participantList],
  );
  const openPoints = useMemo<MonitorPoint[]>(
    () =>
      (detail.meeting?.decision_points ?? [])
        .filter((point) => point.status !== "closed" && point.status !== "superseded")
        .map((point) => ({ id: point.id, title: point.title })),
    [detail.meeting?.decision_points],
  );
  /** 这一段自己的确认点：先按门归属过滤，作答卡/工件门共用。 */
  const discussGates = gates.filter((gate) => gateSection(gate) === "discuss");
  const chatTurns = turns.map((turn) => ({
    id: turn.id,
    seq: turn.seq,
    round: turn.round,
    phase: turn.phase,
    kind: turn.kind,
    speaker: turn.speaker,
    content: turn.content,
    created_at: turn.created_at,
  }));

  return (
    <section className={className} id="gp-sec-discuss" hidden={!shown}>
      <div className="gp-sec-head">
        <span className="gp-sec-title">{labelOf("discuss")}</span>
        <span className="gp-sec-note">
          {detail.meeting
            ? `${participants} 位组员 · ${turns.length} 条发言 · ${openPoints.length} 个未决点`
            : "组会还没开场"}
        </span>
      </div>
      {detail.meeting ? (
        <div className="gp-room">
          <ChatStream
            turns={chatTurns}
            pending={live && !halted}
            live={live && !halted}
            title="讨论室"
            subtitle={`第 ${detail.convergence.round || 1} 轮 · 上限 ${detail.convergence.max_rounds || "—"} 轮`}
            members={memberNames}
            placeholder="插一句话给组员（会落进会议记录）"
            emptyText="主持人已就位，等第一条发言。"
            composerLocked={halted}
            composerLockedHint="先处理上面的确认点；插话会在恢复后生效。"
            showComposer
            onIntervene={onIntervene}
            composerExtra={
              <Btn onClick={onContinue} disabled={busy || halted}>
                <Icon name="play" size={12} /> 让主持人继续
              </Btn>
            }
          />
          <MonitorPanel
            convergence={detail.convergence}
            turns={turns}
            members={participantList}
            spentTokens={detail.run.spent_tokens}
            budgetTokens={detail.run.budget_tokens}
            live={live && !halted}
            stageLabel={labelOf("discuss")}
            openPoints={openPoints}
          />
        </div>
      ) : (
        <div className="gp-empty">
          <span className="gp-empty-mark">
            <Icon name="meetings" size={16} />
          </span>
          <b>组会还没开场</b>
          <span>想法提交后，主持人会召集组员开会；这段会变成逐条发言的讨论室。</span>
        </div>
      )}

      {halted && detail.meeting ? <HaltBar gates={gates} onSelect={onSelectStage} /> : null}

      <GateList
        gates={discussGates}
        onDone={onGatesDone}
        onEditRoster={onEditRoster}
        onDecide={onDecideGate}
        onResync={onResync}
      />
    </section>
  );
}
