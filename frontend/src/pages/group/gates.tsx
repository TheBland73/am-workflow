import { useState } from "react";

import type { Gate } from "../../api/types";
import { CheckpointCard } from "../../ui/mac/checkpoint-card";
import { Btn, Chip } from "../../ui/mac/kit";
import { artifactVerb, errorText, gateCardKind, gateSection, isGateConflict, SECTION_LABEL } from "./shared";

/* ---------- 工件型人工门：通过 / 驳回 ---------- */

export type GateDecide = (gate: Gate, action: "approve" | "reject", feedback: string) => Promise<void>;

function ArtifactGateCard({
  gate,
  onDone,
  onDecide,
  onResync,
}: {
  gate: Gate;
  onDone: () => void;
  onDecide: GateDecide;
  /** 判定失败（非 409）时催一次重取：这扇门可能已经在别处处理过。 */
  onResync?: () => void;
}) {
  const [feedback, setFeedback] = useState("");
  const [pending, setPending] = useState<"approve" | "reject" | null>(null);
  const [error, setError] = useState("");

  const decide = async (action: "approve" | "reject") => {
    setPending(action);
    setError("");
    try {
      await onDecide(gate, action, feedback.trim());
      setFeedback("");
      setPending(null);
      onDone();
    } catch (err) {
      if (isGateConflict(err)) {
        // 409 ＝ 这扇门已经被处理过：不算错误，重取一次让卡消失
        setError("");
        setPending(null);
        onDone();
        return;
      }
      setError(errorText(err));
      setPending(null);
      onResync?.();
    }
  };

  const locked = pending !== null;

  return (
    <div className="gp-gate">
      <div className="gp-gate-head">
        <span className="gp-gate-title">{gate.title || SECTION_LABEL[gateSection(gate)] || "等你处理"}</span>
        <Chip tone="warn">门</Chip>
        <span className="gp-gate-desc">{artifactVerb(gate)}</span>
      </div>
      {gate.description ? <div className="gp-gate-desc">{gate.description}</div> : null}
      <textarea
        className="gp-input"
        rows={3}
        value={feedback}
        disabled={locked}
        placeholder="驳回时必须写意见；通过可以留空"
        onChange={(event) => setFeedback(event.target.value)}
      />
      {error ? <div className="gp-err">{error}</div> : null}
      <div className="gp-gate-do">
        <Btn primary onClick={() => void decide("approve")} disabled={locked}>
          {pending === "approve" ? "提交中…" : "通过并继续"}
        </Btn>
        <Btn onClick={() => void decide("reject")} disabled={locked || !feedback.trim()}>
          {pending === "reject" ? "提交中…" : "带意见驳回"}
        </Btn>
        <span className="gp-note">
          通过＝这一段定稿并继续；驳回＝带着意见回到上一段重做。
        </span>
      </div>
    </div>
  );
}

/**
 * 一段里的确认点列表：会议内确认点（clarify / roster / consensus / escalation）走作答卡，
 * 工件型门（kind 为空）走通过-驳回卡。空列表不占位。
 */
export function GateList({
  gates,
  onDone,
  onEditRoster,
  onDecide,
  onResync,
}: {
  gates: Gate[];
  onDone: () => void;
  onEditRoster: () => void;
  onDecide: GateDecide;
  onResync?: () => void;
}) {
  if (!gates.length) return null;
  return (
    <div className="gp-gates">
      {gates.map((gate) => {
        const kind = gateCardKind(gate);
        return kind ? (
          <CheckpointCard
            key={gate.id}
            gate={{ ...gate, kind }}
            onDone={onDone}
            onEditRoster={onEditRoster}
            onResync={onResync}
          />
        ) : (
          <ArtifactGateCard key={gate.id} gate={gate} onDone={onDone} onDecide={onDecide} onResync={onResync} />
        );
      })}
    </div>
  );
}
