import { useMemo, useState } from "react";
import type { CSSProperties } from "react";
import { api } from "../../api/client";
import type { Gate } from "../../api/types";
import { Btn, Chip, KV } from "./kit";
import { checkpointLabel, decidedByLabel, isSameFamilyDecision, SAME_FAMILY_HINT } from "./meeting-labels";

/**
 * 会议内确认点的作答卡。
 *
 * 与真实的确认点同名（clarify / roster / consensus / escalation），四类的载荷由后端
 * `app/meeting/checkpoints.py` 的 open_checkpoint 写进门的 payload_json，前端只负责把它
 * 摊成人能读的样子，并把人的决定按后端认的形状放回 `data`：
 *
 * - clarify     → `data.answers`，与 `payload.questions` 一一对应，空串表示"没答，按假设处理"
 * - roster      → 只认通过/驳回；要改名单走会议页签的「改名单」（后端 ROSTER_PHASES 限制在会前两步）
 * - consensus   → `data.option` 取 `payload.options[].key`，action 由该选项的 action 决定
 * - escalation  → 通过＝接受现状；驳回必须写意见，后端据此放宽一轮回流
 *
 * 四类都可以「交给模型判」（后端 /gates/{id}/delegate）：编程级兜底，不会调裁决模型。
 */

type Row = Record<string, unknown>;

function asRows(value: unknown): Row[] {
  return Array.isArray(value)
    ? value.filter((item): item is Row => Boolean(item) && typeof item === "object" && !Array.isArray(item))
    : [];
}

function asStrings(value: unknown): string[] {
  return Array.isArray(value) ? value.map((item) => String(item)) : [];
}

function asNumber(value: unknown): number | null {
  const num = Number(value);
  return Number.isFinite(num) ? num : null;
}

const input: CSSProperties = {
  width: "100%",
  fontSize: 12,
  padding: "4px 6px",
  borderRadius: 6,
  border: "1px solid var(--mc-line-1, #e8e8e8)",
  background: "transparent",
  fontFamily: "inherit",
  lineHeight: 1.6,
  resize: "vertical",
};

const note: CSSProperties = { fontSize: 11, color: "var(--mc-ink-3, #8a8a8a)", lineHeight: 1.7, margin: 0 };

const listRow: CSSProperties = {
  display: "flex",
  gap: 8,
  alignItems: "baseline",
  padding: "3px 0",
  fontSize: 12,
  borderTop: "1px solid var(--mc-line-1, #f0f0f0)",
};

export function CheckpointCard({
  gate, onDone,
}: {
  gate: Gate;
  /** 判定完成后重取快照：门状态、会议状态都可能变。 */
  onDone: () => void;
}) {
  const payload = (gate.payload ?? {}) as Row;
  const questions = useMemo(() => asStrings(payload.questions), [payload.questions]);
  const proposed = useMemo(() => asRows(payload.proposed), [payload.proposed]);
  const options = useMemo(() => asRows(payload.options), [payload.options]);
  const targets = useMemo(() => asStrings(payload.targets), [payload.targets]);
  const min = asNumber(payload.min);
  const max = asNumber(payload.max);
  const fixed = Boolean(payload.fixed);
  const round = asNumber(payload.round);
  const maxRounds = asNumber(payload.max_rounds);
  const open = asRows(payload.open);

  const [answers, setAnswers] = useState<string[]>([]);
  const [feedback, setFeedback] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const answered = questions.filter((_, index) => (answers[index] ?? "").trim()).length;
  const sameFamily = isSameFamilyDecision(gate.decision);

  const act = async (run: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await run();
      setAnswers([]);
      setFeedback("");
      onDone();
    } catch (exc) {
      setError((exc as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const decide = (action: "approve" | "reject", data: Row = {}) =>
    act(() => api.decideGate(gate.id, action, {
      feedback: feedback.trim() || undefined,
      decided_by: "user",
      data,
    }));

  const clarifyData: Row = { answers: questions.map((_, index) => (answers[index] ?? "").trim()) };

  return (
    <section className="mc-side-sec">
      <div className="mc-side-head">
        <span className="mc-side-title">确认点</span>
        <Chip tone="warn">{checkpointLabel(gate.kind)}</Chip>
      </div>

      <div style={{ display: "flex", flexDirection: "column", gap: 8, padding: "6px 0" }}>
        <KV k="节点" v={gate.node_key} />
        {gate.decided_by ? <KV k="判定方" v={decidedByLabel(gate.decided_by)} /> : null}
        {round !== null && maxRounds !== null ? <KV k="轮次" v={`${round} / ${maxRounds}`} /> : null}
      </div>

      {gate.title ? <p style={{ fontSize: 12, fontWeight: 600, margin: "2px 0 4px" }}>{gate.title}</p> : null}
      {gate.description ? (
        <p style={{ ...note, whiteSpace: "pre-wrap", marginBottom: 8 }}>{gate.description}</p>
      ) : null}
      {sameFamily ? <p style={{ ...note, color: "var(--mc-warn, #b26a00)" }}>{SAME_FAMILY_HINT}</p> : null}

      {/* 澄清：逐条作答 */}
      {gate.kind === "clarify" ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {questions.map((question, index) => (
            <label key={index} style={{ display: "flex", flexDirection: "column", gap: 4 }}>
              <span style={{ fontSize: 12, lineHeight: 1.6 }}>
                {index + 1}. {question}
              </span>
              <textarea
                rows={2}
                style={input}
                value={answers[index] ?? ""}
                disabled={busy}
                placeholder="答不出可以留空，会议会把空答案当假设继续"
                onChange={(event) => {
                  const next = [...answers];
                  next[index] = event.target.value;
                  setAnswers(next);
                }}
              />
            </label>
          ))}
          <p style={note}>已答 {answered} / {questions.length}；留空的条目按假设处理。</p>
        </div>
      ) : null}

      {/* 名单：只确认，不改 */}
      {gate.kind === "roster" ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <p style={note}>
            人数要求 {min ?? "—"}–{max ?? "—"}
            {fixed ? "（模板固定，不可改）" : ""}
            ；要换人请到「会议」页签的「改名单」。
          </p>
          {proposed.length === 0 ? (
            <p style={note}>名单还没提出来。</p>
          ) : (
            <div>
              {proposed.map((row, index) => (
                <div key={index} style={listRow}>
                  <b>{String(row.display_name ?? row.name ?? `角色 ${index + 1}`)}</b>
                  {row.role_key ? <span style={{ ...note, fontFamily: "monospace" }}>{String(row.role_key)}</span> : null}
                  {row.reason ? <span style={note}>{String(row.reason)}</span> : null}
                </div>
              ))}
            </div>
          )}
        </div>
      ) : null}

      {/* 共识：按后端给的选项作答 */}
      {gate.kind === "consensus" ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          {open.length > 0 ? (
            <div>
              <div style={{ fontSize: 11, color: "var(--mc-ink-3, #8a8a8a)" }}>仍未了结的议点</div>
              {open.map((row, index) => (
                <div key={index} style={listRow}>
                  <span style={{ ...note, fontFamily: "monospace" }}>{String(row.index ?? row.id ?? `D${index + 1}`)}</span>
                  <span>{String(row.title ?? row.topic ?? "")}</span>
                </div>
              ))}
            </div>
          ) : null}
          {options.map((option) => {
            const key = String(option.key ?? "");
            const action = String(option.action ?? "approve") === "reject" ? "reject" : "approve";
            return (
              <div key={key} style={{ display: "flex", flexDirection: "column", gap: 2, padding: "4px 0" }}>
                <Btn
                  disabled={busy}
                  primary={key === "integrate"}
                  onClick={() => decide(action, { option: key })}
                >
                  {String(option.label ?? key)}
                </Btn>
                <span style={note}>{String(option.description ?? "")}</span>
              </div>
            );
          })}
        </div>
      ) : null}

      {/* 升级：接受现状 / 驳回并放宽一轮 */}
      {gate.kind === "escalation" ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          {targets.length > 0 ? <p style={note}>回流目标：{targets.join("、")}</p> : null}
          <p style={note}>通过＝接受现状继续；驳回＝带着意见放宽一轮重新讨论。</p>
        </div>
      ) : null}

      {error ? <p style={{ ...note, color: "var(--mc-danger, #c0392b)" }}>{error}</p> : null}

      {/* 通用动作：clarify / roster / escalation 用通过-驳回；consensus 已在上面的选项里 */}
      {gate.kind !== "consensus" ? (
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", paddingTop: 6 }}>
          <Btn
            primary
            disabled={busy}
            onClick={() => decide("approve", gate.kind === "clarify" ? clarifyData : {})}
          >
            通过
          </Btn>
          <Btn
            danger
            disabled={busy || !feedback.trim()}
            onClick={() => decide("reject", gate.kind === "clarify" ? clarifyData : {})}
          >
            驳回
          </Btn>
          <input
            style={{ ...input, flex: "1 1 140px", width: "auto" }}
            placeholder={gate.kind === "escalation" ? "驳回意见（必填，将并入反馈）" : "驳回意见（必填）"}
            value={feedback}
            disabled={busy}
            onChange={(event) => setFeedback(event.target.value)}
          />
        </div>
      ) : null}

      <div style={{ display: "flex", gap: 8, paddingTop: 8, borderTop: "1px solid var(--mc-line-1, #f0f0f0)" }}>
        <Btn disabled={busy} onClick={() => act(() => api.delegateGate(gate.id))}>
          交给模型判
        </Btn>
        <span style={note}>编程级兜底：澄清记为假设，共识授权主持人裁决，升级接受现状。</span>
      </div>
    </section>
  );
}
