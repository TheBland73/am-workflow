import type { Gate } from "../../api/types";
import { Icon } from "../../ui/mac/icons";
import { Btn } from "../../ui/mac/kit";
import type { StageKey } from "./shared";
import { GATE_KIND_LABEL, gateKind, gateSection, gateVerb } from "./shared";

/* ---------- 待办与阻塞项 ---------- */

/**
 * 页顶待办条：把「组会停在哪些确认点前」摊平成一排可点的项。
 * 点一项就切到它所属的段；能直接点头过的（roster / clarify / escalation）并成一个批量按钮。
 */
export function TodoBar({
  gates,
  quickCount,
  busy,
  onQuickConfirm,
  onSelect,
  labelOf,
}: {
  gates: Gate[];
  quickCount: number;
  busy: boolean;
  onQuickConfirm: () => void;
  onSelect: (key: StageKey) => void;
  labelOf: (key: StageKey) => string;
}) {
  if (!gates.length) return null;
  return (
    <div className="gp-todo">
      <div className="gp-todo-head">
        <b>待你处理 {gates.length} 项</b>
        <span className="gp-todo-hint">
          组会停在这些确认点前；点一项切到那一段，确认后自动继续。
        </span>
        {quickCount ? (
          <Btn primary onClick={onQuickConfirm} disabled={busy}>
            <Icon name="check" size={13} /> 把能直接确认的 {quickCount} 项过掉
          </Btn>
        ) : null}
      </div>
      <div className="gp-todo-items">
        {gates.map((gate) => (
          <button
            key={gate.id}
            type="button"
            className="gp-todo-item"
            onClick={() => onSelect(gateSection(gate))}
          >
            <span className="gp-todo-kind">
              {GATE_KIND_LABEL[gateKind(gate)] ?? "工件"}
            </span>
            <span className="gp-todo-title">
              {gate.title || labelOf(gateSection(gate)) || "等你处理"}
            </span>
            <span className="gp-todo-where">{labelOf(gateSection(gate))}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

/** 讨论段里的停机条：run 还是 live，但组会实际停在确认点上。 */
export function HaltBar({
  gates,
  onSelect,
}: {
  gates: Gate[];
  onSelect: (key: StageKey) => void;
}) {
  return (
    <div className="gp-halt">
      <Icon name="alert" size={14} />
      <span>
        组会停在「{gates[0]?.title || gateVerb(gates[0])}」这个确认点上
        {gates.length > 1 ? `（共 ${gates.length} 项待处理）` : ""}，处理完自动继续。
      </span>
      <Btn
        primary
        onClick={() => onSelect(gates[0] ? gateSection(gates[0]) : "discuss")}
        disabled={!gates.length}
      >
        去处理
      </Btn>
    </div>
  );
}
