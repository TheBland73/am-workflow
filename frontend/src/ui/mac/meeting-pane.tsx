import { useEffect, useState } from "react";
import type { CSSProperties } from "react";
import { api } from "../../api/client";
import type { MeetingDetail, MeetingSummary, MeetingTurn, ParticipantIn } from "../../api/types";
import { Btn, Chip, Divider, KV } from "./kit";

const STATUS_LABEL: Record<string, string> = {
  active: "进行中",
  suspended: "已挂起",
  waiting_rework: "待返工",
  completed: "已完成",
  abandoned: "已放弃",
};

const PROTOCOL_LABEL: Record<string, string> = {
  discussion: "讨论",
  review: "评审",
  confirm: "确认",
};

const KIND_LABEL: Record<string, string> = {
  proposal: "提案",
  critique: "质疑",
  question: "提问",
  answer: "回答",
  decision: "裁决",
  human: "人工",
  summary: "小结",
  verdict: "结论",
};

const POINT_STATUS: Record<string, string> = {
  open: "在议",
  agreed: "已一致",
  ruled: "已裁决",
  deferred: "暂缓",
  reopened: "重开",
};

/** 与后端 EDITABLE_POINT_STATUSES 一致：人只能把议点改判成这三种。 */
const POINT_EDITABLE = ["open", "agreed", "deferred"];

/** 与后端 ROSTER_PHASES 一致：名单只能在会前两步改。 */
const ROSTER_PHASES = ["prepare", "roster"];

const DONE_GATE = ["approved", "rejected"];

const box: CSSProperties = {
  padding: "18px 16px",
  fontSize: 12,
  color: "var(--mc-ink-3, #8a8a8a)",
  lineHeight: 1.7,
};

const input: CSSProperties = {
  fontSize: 12,
  padding: "3px 6px",
  borderRadius: 6,
  border: "1px solid var(--mc-line-1, #e8e8e8)",
  background: "transparent",
  color: "inherit",
};

const note: CSSProperties = { fontSize: 11, color: "var(--mc-ink-3, #8a8a8a)" };

/**
 * 会议面板：一个 run 里所有会议节点实例都在这。
 * 可以看（阶段 / 轮次 / 议点账本 / 逐条发言），也可以动（插话、改名单、改判议点、
 * 改判评审意见、确认点通过 / 驳回 / 交给模型）。
 */
export function MeetingPane({ runId }: { runId: string }) {
  const [items, setItems] = useState<MeetingSummary[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [detail, setDetail] = useState<MeetingDetail | null>(null);
  const [turns, setTurns] = useState<MeetingTurn[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  /** null = 不编辑；非 null = 正在编辑的名单草稿。 */
  const [roster, setRoster] = useState<ParticipantIn[] | null>(null);
  /** 正在改判的议点。 */
  const [pointId, setPointId] = useState<number | null>(null);
  const [pointStatus, setPointStatus] = useState("open");
  const [pointConclusion, setPointConclusion] = useState("");
  /** 确认点的驳回理由。 */
  const [feedback, setFeedback] = useState<Record<number, string>>({});

  useEffect(() => {
    let alive = true;
    setError(null);
    api
      .listMeetings(runId)
      .then((res) => {
        if (!alive) return;
        setItems(res.items);
        setActiveId((cur) => cur ?? res.items[0]?.id ?? null);
      })
      .catch((err) => alive && setError(String(err)));
    return () => {
      alive = false;
    };
  }, [runId]);

  useEffect(() => {
    if (activeId == null) {
      setDetail(null);
      setTurns([]);
      return;
    }
    let alive = true;
    Promise.all([api.meetingDetail(runId, activeId), api.meetingTurns(runId, activeId)])
      .then(([d, t]) => {
        if (!alive) return;
        setDetail(d);
        setTurns(t.items);
      })
      .catch((err) => alive && setError(String(err)));
    return () => {
      alive = false;
    };
  }, [runId, activeId]);

  async function reload(mid = activeId) {
    if (mid == null) return;
    const [d, t] = await Promise.all([api.meetingDetail(runId, mid), api.meetingTurns(runId, mid)]);
    setDetail(d);
    setTurns(t.items);
  }

  /** 所有会改数据的动作走同一条路：置忙 → 调用 → 重取详情 → 收错。 */
  async function act(fn: () => Promise<unknown>) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await fn();
      await reload();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }

  if (error && items.length === 0) return <div style={box}>{error}</div>;

  if (items.length === 0) {
    return (
      <div style={box}>
        这个运行里还没有会议。模板里放一个 <code>meeting.protocol</code> 类型的节点（discuss /
        review / confirm）就会在这里出现。
      </div>
    );
  }

  const meeting = detail?.meeting ?? null;

  return (
    <div style={{ display: "flex", gap: 14, alignItems: "flex-start" }}>
      <div style={{ width: 208, flex: "none", display: "grid", gap: 6 }}>
        {items.map((item) => {
          const on = item.id === activeId;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                setActiveId(item.id);
                setRoster(null);
                setPointId(null);
              }}
              style={{
                textAlign: "left",
                padding: "8px 10px",
                borderRadius: 8,
                border: `1px solid ${on ? "var(--mc-line-3, #3a3a3a)" : "var(--mc-line-1, #e8e8e8)"}`,
                background: on ? "var(--mc-fill-2, #f2f2f2)" : "transparent",
                cursor: "pointer",
                display: "grid",
                gap: 3,
              }}
            >
              <span style={{ fontSize: 12, fontWeight: 600 }}>{item.node_key}</span>
              <span style={note}>
                {PROTOCOL_LABEL[item.protocol] ?? item.protocol} ·{" "}
                {STATUS_LABEL[item.status] ?? item.status}
                {item.round > 0 ? ` · 第 ${item.round} 轮` : ""}
              </span>
            </button>
          );
        })}
      </div>

      <div style={{ flex: "1 1 auto", minWidth: 0, display: "grid", gap: 12 }}>
        {detail && meeting ? (
          <>
            <div style={{ display: "flex", flexWrap: "wrap", gap: "4px 18px" }}>
              <KV k="协议" v={PROTOCOL_LABEL[meeting.protocol] ?? meeting.protocol} />
              <KV k="阶段" v={meeting.phase || "—"} />
              <KV k="轮次" v={String(meeting.round)} />
              <KV k="发言" v={String(detail.turn_count)} />
              <KV k="节点" v={detail.node_status ?? "—"} />
            </div>

            {/* 参会者：会前两步可以改名单，之后只读 */}
            {roster === null ? (
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
                {detail.participants.map((p) => (
                  <Chip key={p.id} tone={p.status === "active" ? "ok" : undefined}>
                    {p.display_name}
                  </Chip>
                ))}
                {ROSTER_PHASES.includes(meeting.phase) ? (
                  <Btn
                    onClick={() =>
                      setRoster(
                        detail.participants.map((p) => ({
                          role_key: p.role_key,
                          display_name: p.display_name,
                          model_id: p.model_id,
                          mode: p.mode,
                        })),
                      )
                    }
                  >
                    改名单
                  </Btn>
                ) : null}
              </div>
            ) : (
              <div style={{ display: "grid", gap: 6 }}>
                {roster.length === 0 ? <span style={note}>名单为空，至少留一位。</span> : null}
                {roster.map((row, index) => (
                  <div key={index} style={{ display: "flex", gap: 6 }}>
                    <input
                      value={row.display_name}
                      onChange={(e) =>
                        setRoster(
                          roster.map((item, j) =>
                            j === index ? { ...item, display_name: e.target.value } : item,
                          ),
                        )
                      }
                      style={{ ...input, flex: "1 1 auto" }}
                      placeholder="参会者名字"
                    />
                    <Btn danger onClick={() => setRoster(roster.filter((_, j) => j !== index))}>
                      删
                    </Btn>
                  </div>
                ))}
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  <Btn onClick={() => setRoster([...roster, { display_name: "" }])}>+ 加一位</Btn>
                  <Btn
                    primary
                    disabled={busy || roster.filter((r) => r.display_name.trim()).length === 0}
                    onClick={() =>
                      act(async () => {
                        await api.replaceParticipants(
                          runId,
                          meeting.id,
                          roster
                            .filter((r) => r.display_name.trim())
                            .map((r) => ({ ...r, display_name: r.display_name.trim() })),
                        );
                        setRoster(null);
                      })
                    }
                  >
                    保存名单
                  </Btn>
                  <Btn onClick={() => setRoster(null)}>取消</Btn>
                </div>
              </div>
            )}

            {/* 议点账本：可以改判状态与结论 */}
            {detail.decision_points.length > 0 ? (
              <div style={{ display: "grid", gap: 6 }}>
                <Divider />
                <span style={note}>议点账本（改判只影响账本，不重跑已完成的轮次）</span>
                {detail.decision_points.map((p) => (
                  <div key={p.id} style={{ display: "grid", gap: 4 }}>
                    {pointId === p.id ? (
                      <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                        <span style={note}>D{p.index}</span>
                        <span style={{ fontSize: 12, fontWeight: 600 }}>{p.title}</span>
                        <select
                          value={pointStatus}
                          onChange={(e) => setPointStatus(e.target.value)}
                          style={input}
                        >
                          {POINT_EDITABLE.map((status) => (
                            <option key={status} value={status}>
                              {POINT_STATUS[status] ?? status}
                            </option>
                          ))}
                        </select>
                        <input
                          value={pointConclusion}
                          onChange={(e) => setPointConclusion(e.target.value)}
                          placeholder="结论"
                          style={{ ...input, flex: "1 1 180px" }}
                        />
                        <Btn
                          primary
                          disabled={busy}
                          onClick={() =>
                            act(async () => {
                              await api.patchDecisionPoint(runId, meeting.id, p.id, {
                                status: pointStatus,
                                conclusion: pointConclusion,
                              });
                              setPointId(null);
                            })
                          }
                        >
                          保存
                        </Btn>
                        <Btn onClick={() => setPointId(null)}>取消</Btn>
                      </div>
                    ) : (
                      <div style={{ display: "flex", gap: 8, alignItems: "baseline", fontSize: 12, lineHeight: 1.6 }}>
                        <span style={{ ...note, fontVariantNumeric: "tabular-nums" }}>D{p.index}</span>
                        <span style={{ fontWeight: 600 }}>{p.title}</span>
                        <span style={note}>{POINT_STATUS[p.status] ?? p.status}</span>
                        {p.conclusion ? <span>→ {p.conclusion}</span> : null}
                        <Btn
                          onClick={() => {
                            setPointId(p.id);
                            setPointStatus(POINT_EDITABLE.includes(p.status) ? p.status : "open");
                            setPointConclusion(p.conclusion ?? "");
                          }}
                        >
                          改判
                        </Btn>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            ) : null}

            {/* 评审意见：改判“采纳 / 不采纳” */}
            {detail.issues.length > 0 ? (
              <div style={{ display: "grid", gap: 6 }}>
                <Divider />
                <span style={note}>
                  评审意见（改判只改执笔者的采纳与否；运行处于等待人工处理时才生效）
                </span>
                {detail.issues.map((issue) => {
                  const verdict =
                    issue.disposition ??
                    (issue.accepted === true ? "已采纳" : issue.accepted === false ? "未采纳" : "待判");
                  return (
                    <div
                      key={issue.id}
                      style={{ display: "flex", gap: 8, alignItems: "baseline", fontSize: 12, lineHeight: 1.6 }}
                    >
                      <span style={{ ...note, fontVariantNumeric: "tabular-nums" }}>{issue.id}</span>
                      <span style={{ fontWeight: 600 }}>{issue.severity ?? "—"}</span>
                      <span style={{ flex: "1 1 auto" }}>
                        {issue.problem ?? issue.suggestion ?? issue.location ?? ""}
                      </span>
                      <span style={note}>{verdict}</span>
                      <Btn
                        primary={issue.accepted === true}
                        disabled={busy}
                        onClick={() => act(() => api.patchIssue(runId, meeting.id, issue.id, true))}
                      >
                        采纳
                      </Btn>
                      <Btn
                        danger={issue.accepted === false}
                        disabled={busy}
                        onClick={() => act(() => api.patchIssue(runId, meeting.id, issue.id, false))}
                      >
                        不采纳
                      </Btn>
                    </div>
                  );
                })}
              </div>
            ) : null}

            {/* 会议内确认点：通过 / 驳回 / 交给模型判 */}
            {detail.checkpoints.length > 0 ? (
              <div style={{ display: "grid", gap: 6 }}>
                <Divider />
                <span style={note}>确认点（会议谈出的卡点，也可以整条交给模型判）</span>
                {detail.checkpoints.map((gate) => (
                  <div key={gate.id} style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 12 }}>
                    <Chip
                      tone={
                        gate.status === "approved" ? "ok" : DONE_GATE.includes(gate.status) ? "bad" : "warn"
                      }
                    >
                      {gate.kind || "gate"} · {gate.status}
                    </Chip>
                    <span style={{ flex: "1 1 auto" }}>{gate.title ?? gate.node_key}</span>
                    {DONE_GATE.includes(gate.status) ? null : gate.kind ? (
                      <>
                        {/* 带类型的确认点要按载荷作答（澄清逐条、共识挑选项），统一在左侧确认点卡里做 */}
                        <span style={note}>在左侧「确认点」卡里作答</span>
                        <Btn disabled={busy} onClick={() => act(() => api.delegateGate(gate.id))}>
                          交给模型
                        </Btn>
                      </>
                    ) : (
                      <>
                        <input
                          value={feedback[gate.id] ?? ""}
                          onChange={(e) => setFeedback({ ...feedback, [gate.id]: e.target.value })}
                          placeholder="驳回理由（可选）"
                          style={{ ...input, width: 150 }}
                        />
                        <Btn primary disabled={busy} onClick={() => act(() => api.decideGate(gate.id, "approve", {}))}>
                          通过
                        </Btn>
                        <Btn
                          danger
                          disabled={busy}
                          onClick={() =>
                            act(() =>
                              api.decideGate(gate.id, "reject", { feedback: feedback[gate.id] ?? "" }),
                            )
                          }
                        >
                          驳回
                        </Btn>
                        <Btn disabled={busy} onClick={() => act(() => api.delegateGate(gate.id))}>
                          交给模型
                        </Btn>
                      </>
                    )}
                  </div>
                ))}
              </div>
            ) : null}

            <Divider />
            <div style={{ display: "grid", gap: 8, maxHeight: 300, overflow: "auto" }}>
              {turns.length === 0 ? (
                <span style={note}>还没有发言。</span>
              ) : (
                turns.map((t) => (
                  <div key={t.id} style={{ display: "grid", gap: 2 }}>
                    <div style={note}>
                      #{t.seq} · {t.speaker_name || "—"} · {KIND_LABEL[t.kind] ?? t.kind}
                      {t.round > 0 ? ` · R${t.round}` : ""}
                    </div>
                    <div style={{ fontSize: 12, lineHeight: 1.65, whiteSpace: "pre-wrap" }}>
                      {t.content}
                    </div>
                  </div>
                ))
              )}
            </div>

            <Divider />
            <div style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
              <textarea
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                placeholder="插一句话：下一轮会以 user 身份进上下文（会议进行中才生效）"
                rows={2}
                style={{
                  flex: "1 1 auto",
                  resize: "vertical",
                  fontSize: 12,
                  padding: "6px 8px",
                  borderRadius: 6,
                  border: "1px solid var(--mc-line-1, #e8e8e8)",
                  background: "transparent",
                  color: "inherit",
                }}
              />
              <Btn
                primary
                disabled={busy || !draft.trim()}
                onClick={() =>
                  act(async () => {
                    await api.intervene(runId, meeting.id, draft.trim());
                    setDraft("");
                  })
                }
              >
                插话
              </Btn>
            </div>
            {error ? (
              <div style={{ fontSize: 11, color: "var(--mc-bad, #c0392b)" }}>{error}</div>
            ) : null}
          </>
        ) : (
          <span style={note}>读取会议详情…</span>
        )}
      </div>
    </div>
  );
}
