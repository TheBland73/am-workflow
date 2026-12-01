import { memo, useMemo, useState } from "react";
import type { GroupConvergence, GroupTurn, Participant } from "../../api/types";
import { speakerColor } from "./chat-stream";
import { Chip } from "./kit";
import { Icon } from "./icons";
import "./group.css";

/**
 * 组会监视盘：讨论室右边那块常驻仪表。
 *
 * 四格回答四个问题：
 *   收敛 —— 还差多少议题才开得完（比例、表态分布、未决点）
 *   轮次 —— 已经跑到第几轮、上限多少、离封轮还剩几轮（这就是「loop」）
 *   消耗 —— 这场会花了多少 token、每轮 / 每条均摊多少、缓存命中如何
 *   组员 —— 谁说了几句、各自花了多少
 *
 * 数字口径：
 * - 收敛与轮次直接读后端 `GroupConvergence`，前端不自己算比例，免得跟封轮规则打架；
 * - token 用发言自带的 `tokens_in/tokens_out/cached_tokens` 求和（后端 `_turn_dict`
 *   原样带出来），与 run 级 `spent_tokens`（含方案/评审等其它节点）分开显示，
 *   一个说明「讨论花了多少」，一个说明「整场花了多少」。
 */

export type MonitorPoint = { id: number | string; title: string };

export type GroupMonitorProps = {
  convergence: GroupConvergence;
  turns: GroupTurn[];
  /** 组会成员（含主持人 / 代理），已手动的会被过滤掉。 */
  members: Participant[];
  /** run 级累计消耗与预算。 */
  spentTokens: number;
  budgetTokens: number;
  /** 还有轮询在跑：头部亮实时点。 */
  live: boolean;
  /** 当前流水线阶段名，例如「讨论」。 */
  stageLabel?: string;
  /** 未决议题，最多列 3 条。 */
  openPoints?: MonitorPoint[];
};

const MODE_LABEL: Record<string, string> = {
  facilitator: "主持",
  proxy: "代理",
  chair: "主席",
};

function num(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return "0";
  return Math.round(value).toLocaleString("zh-CN");
}

function compact(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return "0";
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1)}M`;
  if (value >= 10_000) return `${Math.round(value / 1000)}k`;
  if (value >= 1000) return `${(value / 1000).toFixed(1)}k`;
  return String(Math.round(value));
}

function pct(value: number, total: number): number {
  if (!Number.isFinite(value) || !Number.isFinite(total) || total <= 0) return 0;
  return Math.round((value / total) * 100);
}

function GroupMonitorView({
  convergence,
  turns,
  members,
  spentTokens,
  budgetTokens,
  live,
  stageLabel,
  openPoints = [],
}: GroupMonitorProps) {
  const { total, agreed, open, deferred, round, max_rounds, converged, closed, stances } = convergence;

  /* 监视盘是页面里唯一自带滚动条的长条：收起来只留一条头，讨论段就只剩聊天区
     一个滚动区，滚轮不会在两个滚动条之间来回换手。默认展开，不动它的老行为。 */
  const [expanded, setExpanded] = useState(true);

  const stats = useMemo(() => {
    let input = 0;
    let output = 0;
    let cached = 0;
    const perRound = new Map<number, { turns: number; tokens: number }>();
    const perSpeaker = new Map<string, { turns: number; tokens: number }>();

    for (const turn of turns) {
      const tin = Number(turn.tokens_in ?? 0);
      const tout = Number(turn.tokens_out ?? 0);
      const cachedIn = Number(turn.cached_tokens ?? 0);
      const sum = tin + tout;
      input += tin;
      output += tout;
      cached += cachedIn;

      const bucket = perRound.get(turn.round) ?? { turns: 0, tokens: 0 };
      bucket.turns += 1;
      bucket.tokens += sum;
      perRound.set(turn.round, bucket);

      if (turn.speaker) {
        const row = perSpeaker.get(turn.speaker) ?? { turns: 0, tokens: 0 };
        row.turns += 1;
        row.tokens += sum;
        perSpeaker.set(turn.speaker, row);
      }
    }

    const rounds = [...perRound.keys()].filter((item) => item > 0).sort((a, b) => a - b);
    const spend = input + output;
    return {
      input,
      output,
      cached,
      spend,
      perRound,
      perSpeaker,
      rounds,
      avgRound: rounds.length ? spend / rounds.length : 0,
      avgTurn: turns.length ? spend / turns.length : 0,
      cacheRate: pct(cached, input),
      latestRound: rounds.length ? rounds[rounds.length - 1] : 0,
    };
  }, [turns]);

  const stanceTotal = stances.agree + stances.reserve + stances.oppose;
  const width = (count: number) => (stanceTotal > 0 ? `${(count / stanceTotal) * 100}%` : "0%");
  const pctAgreed = pct(agreed, total);
  const currentRound = Math.max(round || 0, stats.latestRound);
  const room = Math.max(0, (max_rounds || 0) - currentRound);
  const seatList = members.filter((member) => member.status !== "removed");
  const seatNames = seatList.map((member) => member.display_name);
  const visiblePoints = openPoints.slice(0, 3);
  const restPoints = openPoints.length - visiblePoints.length;
  const budgetPct = pct(spentTokens, budgetTokens);

  return (
    <aside className={`gmn${expanded ? "" : " is-folded"}`} aria-label="组会监视盘">
      <header className="gmn-head">
        <span className="gmn-title">
          {live ? <i className="gcs-pulse" aria-hidden="true" /> : null}
          监视盘
        </span>
        {stageLabel ? <span className="gmn-stage">{stageLabel}</span> : null}
        <button
          type="button"
          className="gmn-fold"
          aria-expanded={expanded}
          title={expanded ? "收起监视盘，页面少一个滚动区" : "展开监视盘"}
          onClick={() => setExpanded((value) => !value)}
        >
          {expanded ? "收起" : "展开"}
        </button>
      </header>

      {/* ---------- 收敛 ---------- */}
      <section className="gmn-sec">
        <div className="gmn-sec-head">
          <span className="gmn-label">收敛</span>
          {converged ? <Chip tone="ok">已收敛</Chip> : closed ? <Chip tone="warn">已封轮</Chip> : null}
        </div>
        <div className="gmn-gauge">
          <div
            className={`gmn-ring${converged ? " is-done" : ""}`}
            style={{
              background: `conic-gradient(${converged ? "var(--mc-ok)" : "var(--mc-accent)"} ${
                pctAgreed * 3.6
              }deg, rgba(0, 0, 0, 0.08) 0deg)`,
            }}
          >
            <span className="gmn-ring-in">
              {pctAgreed}
              <i>%</i>
            </span>
          </div>
          <div className="gmn-gauge-nums">
            <span>
              <b>{agreed}</b> / {total} 个议题已收敛
            </span>
            <span>
              {open} 未决 · {deferred} 暂缓
            </span>
          </div>
        </div>

        <div className="gmn-stance">
          <div className="gmn-bar" aria-label="表态分布">
            <span className="is-agree" style={{ width: width(stances.agree) }} />
            <span className="is-reserve" style={{ width: width(stances.reserve) }} />
            <span className="is-oppose" style={{ width: width(stances.oppose) }} />
          </div>
          <div className="gmn-legend">
            <span>
              <i className="is-agree" />
              同意 {stances.agree}
            </span>
            <span>
              <i className="is-reserve" />
              保留 {stances.reserve}
            </span>
            <span>
              <i className="is-oppose" />
              反对 {stances.oppose}
            </span>
          </div>
        </div>

        {total === 0 ? (
          <p className="gmn-hint">还没进入议题讨论，表态为空。</p>
        ) : open > 0 ? (
          <div className="gmn-points">
            <span className="gmn-points-title">未决议题 · {open}</span>
            {visiblePoints.map((point) => (
              <span className="gmn-point" key={point.id} title={point.title}>
                {point.title}
              </span>
            ))}
            {restPoints > 0 ? <span className="gmn-hint">另有 {restPoints} 条未决…</span> : null}
          </div>
        ) : null}
      </section>

      {/* ---------- 轮次 loop ---------- */}
      <section className="gmn-sec">
        <div className="gmn-sec-head">
          <span className="gmn-label">轮次</span>
          <span className="gmn-note">loop</span>
        </div>
        <div className="gmn-loop">
          <span className="gmn-loop-now">{currentRound}</span>
          <span className="gmn-loop-of">/ {max_rounds || "—"} 轮</span>
          <span className="gmn-loop-rest">
            {max_rounds ? (room > 0 ? `距上限还有 ${room} 轮` : "已到上限") : "未设上限"}
          </span>
        </div>
        {max_rounds > 0 && max_rounds <= 8 ? (
          <div className="gmn-dots" aria-label="轮次进度">
            {Array.from({ length: max_rounds }, (_, index) => {
              const no = index + 1;
              const done = no < currentRound || (no === currentRound && converged);
              const now = no === currentRound && !converged;
              return (
                <span
                  key={no}
                  className={`gmn-dot${done ? " is-done" : ""}${now ? " is-now" : ""}`}
                  title={`第 ${no} 轮`}
                />
              );
            })}
          </div>
        ) : null}
        <div className="gmn-rows">
          <div className="gmn-row">
            <span>本轮发言</span>
            <b>{stats.perRound.get(currentRound)?.turns ?? 0} 条</b>
          </div>
          <div className="gmn-row">
            <span>累计发言</span>
            <b>{turns.length} 条</b>
          </div>
          <div className="gmn-row">
            <span>协议</span>
            <b>{convergence.protocol || "—"}</b>
          </div>
        </div>
      </section>

      {/* ---------- 消耗 ---------- */}
      <section className="gmn-sec">
        <div className="gmn-sec-head">
          <span className="gmn-label">消耗</span>
          <span className="gmn-note">token</span>
        </div>
        <div className="gmn-budget">
          <div className="gmn-budget-top">
            <b>{num(spentTokens)}</b>
            <span>{budgetTokens ? ` / ${compact(budgetTokens)}` : " 未设预算"}</span>
          </div>
          <div className={`gmn-track${budgetPct >= 80 ? " is-warn" : ""}`}>
            <span style={{ width: `${Math.min(100, budgetPct)}%` }} />
          </div>
          <span className="gmn-hint">
            {budgetTokens ? `整场已用 ${budgetPct}%，剩 ${compact(Math.max(0, budgetTokens - spentTokens))}` : "整场累计消耗（run 级）"}
          </span>
        </div>
        <div className="gmn-rows">
          <div className="gmn-row">
            <span>讨论消耗</span>
            <b>{compact(stats.spend)}</b>
          </div>
          <div className="gmn-row">
            <span>输入 / 输出</span>
            <b>
              {compact(stats.input)} / {compact(stats.output)}
            </b>
          </div>
          <div className="gmn-row">
            <span>每轮均耗</span>
            <b>{compact(stats.avgRound)}</b>
          </div>
          <div className="gmn-row">
            <span>每条均耗</span>
            <b>{compact(stats.avgTurn)}</b>
          </div>
          <div className="gmn-row">
            <span>缓存命中</span>
            <b>{stats.input ? `${stats.cacheRate}%` : "—"}</b>
          </div>
        </div>
      </section>

      {/* ---------- 组员 ---------- */}
      <section className="gmn-sec">
        <div className="gmn-sec-head">
          <span className="gmn-label">组员</span>
          <span className="gmn-note">{seatList.length} 位</span>
        </div>
        {seatList.length === 0 ? (
          <p className="gmn-hint">还没组名单：主持人提议后由你确认。</p>
        ) : (
          <div className="gmn-people">
            {seatList.map((member) => {
              const row = stats.perSpeaker.get(member.display_name) ?? { turns: 0, tokens: 0 };
              return (
                <div className="gmn-person" key={member.id}>
                  <span className="gmn-person-name">
                    <i className={`gmn-dot-color gcs-c${speakerColor(member.display_name, seatNames)}`} />
                    {member.display_name}
                    {MODE_LABEL[member.mode] ? (
                      <span className="gmn-mode">{MODE_LABEL[member.mode]}</span>
                    ) : null}
                    {member.role_key && member.role_key !== member.display_name ? (
                      <span className="gmn-role" title={`角色模板：${member.role_key}`}>
                        {member.role_key}
                      </span>
                    ) : null}
                  </span>
                  <span className="gmn-person-nums" title={`${num(row.tokens)} tokens`}>
                    {row.turns} 条 · {compact(row.tokens)}
                  </span>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {converged ? (
        <div className="gmn-done">
          <Icon name="checkCircle" size={13} />
          已收敛，可进入下一段
        </div>
      ) : null}
    </aside>
  );
}

/** 监视盘的统计都挂在 turns 上：引用不变时没必要跟着页面重算四格。 */
export const GroupMonitor = memo(GroupMonitorView);
