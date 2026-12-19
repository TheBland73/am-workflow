/** Three fixed-order review cards with full Finding fields (spec-ui §3.3). */
import { SEAT_LABELS } from "../../domain/status";
import {
  asArray,
  asObject,
  findingsOf,
  SEATS,
  text,
  type FileState,
  type FindingView,
  type JsonObject,
  type Seat,
} from "../../domain/evaluation";

function FindingRow({ finding }: { finding: FindingView }) {
  const raw = finding.raw;
  const target = asObject(raw.target) ?? {};
  const evidence = asArray(raw.evidence).filter(asObject);
  const missing = text(raw.missing_material, "");
  const evidenceText = evidence
    .map((item) => `${text(item.source)} ${text(item.ref)} 「${text(item.quote, "")}」`)
    .join("；");
  return (
    <div
      data-testid={finding.id}
      data-severity={finding.severity}
      data-kind={finding.kind}
      data-status={finding.status}
      className="se-finding"
    >
      <div>{finding.id} · 席位 {finding.seat} · 严重度 {finding.severity} · 种类 {finding.kind} · 类别 {text(raw.category)} · 状态 {finding.status}</div>
      <div>位置 {text(target.artifact)} · {text(target.revision)} · {text(target.anchor)} · 「{text(target.quote, "")}」</div>
      <div>观察与问题 {text(raw.claim)}</div>
      <div>依据 {evidenceText || "—"}</div>
      <div>为什么是问题 {text(raw.rationale)}</div>
      <div>缺少的材料 {missing || "无"}</div>
      {missing !== "" ? <div data-testid={`missing-material-${finding.id}`}>需要补充：{missing}</div> : null}
      <div>要求怎样修改 {text(raw.required_change)}</div>
      <div>对应目标或规则 {text(raw.affected_goal_or_rule)}</div>
    </div>
  );
}

export function ReviewCards({ reviews }: { reviews: Record<Seat, FileState<JsonObject>> }) {
  return (
    <div className="se-review-cards">
      {SEATS.map((seat) => {
        const file = reviews[seat];
        const ok = file.state === "ok";
        const findings = ok ? findingsOf(file.data) : [];
        return (
          <section key={seat} data-testid={`review-card-${seat}`} data-state={file.state} className="se-panel">
            <h4 className="se-panel-title">{SEAT_LABELS[seat]}（{seat}）</h4>
            <div data-testid={`review-count-${seat}`}>意见数：{ok ? findings.length : "—"}</div>
            {ok ? (
              <div>评审：{text(file.data.review_id)} · 状态：{text(file.data.status)}</div>
            ) : (
              <div className="se-muted">{file.state}</div>
            )}
            {ok ? findings.map((finding) => <FindingRow key={finding.id} finding={finding} />) : null}
          </section>
        );
      })}
    </div>
  );
}
