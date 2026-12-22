/** Dossier cards: reviews, rule decision, retrospective, human decisions and acceptance evidence. */
import type { ReactNode } from "react";
import {
  asArray, asObject, hdReportMissing, SEAT_LABELS, SEAT_ORDER, text, type FindingView, type JsonObject,
} from "../../domain";
import type { Seat } from "../../domain/status";
import { MarkdownReport } from "./MarkdownReport";
import {
  ACCEPTANCE_KIND_LABELS, acceptanceDescription, assessAcceptance, decisionContext, FINDING_STATUS_LABELS,
  findingsForReview, humanConsistencyWarnings, humanDecisionKind, KIND_LABELS, labelOrNull, newFindings,
  rawOrDash, reportTextExcerpts, retroRows, REVIEW_STATUS_LABELS, SEVERITY_LABELS, statusText, stringValue,
  type Tone,
} from "./model";
import type { AcceptanceBundle, EvaluationBundle, EvaluationLedger, HumanDecisionBundle, JsonObject as LoaderJson, Resource } from "./loader";

export function ToneBadge({ tone, children }: { readonly tone: Tone; readonly children: ReactNode }) {
  return <span className="ev-badge" data-tone={tone}>{children}</span>;
}

export function EnumValue({ map, value }: { readonly map: Readonly<Record<string, string>>; readonly value: unknown }) {
  const label = labelOrNull(map, value);
  if (label !== null) return <>{label}</>;
  return (
    <span className="ev-unknown" data-unknown="true">
      — <code>{rawOrDash(value)}</code><small>未识别</small>
    </span>
  );
}

function ResourceProblem({ resource, subject }: { readonly resource: Resource<unknown> | null | undefined; readonly subject: string }) {
  if (!resource) return <div className="ev-problem" data-kind="missing"><strong>{subject}未形成</strong><p>没有可供展示的记录，不推断为空或通过。</p></div>;
  if (resource.state === "ok") return null;
  return (
    <div className="ev-problem" data-kind={resource.error.kind} role="note">
      <strong>{resource.error.kind === "missing" ? `${subject}不存在` : `${subject}无法读取`}</strong>
      <p><code>{resource.path}</code> · {resource.error.reason}</p>
      <p>原始记录缺口保留为未知，不补写内容。</p>
    </div>
  );
}

function StringList({ values, empty = "无" }: { readonly values: readonly unknown[]; readonly empty?: string }) {
  const valid = values.filter((item): item is string => typeof item === "string" && item !== "");
  if (valid.length === 0) return <span className="ev-muted">{empty}</span>;
  return <ul className="ev-strings">{valid.map((item, index) => <li key={`${index}-${item}`}>{item}</li>)}</ul>;
}

function EvidenceList({ items }: { readonly items: readonly unknown[] }) {
  const objects = items.map(asObject).filter((item): item is JsonObject => item !== null);
  if (objects.length === 0) return <span className="ev-muted">记录未列出证据引用</span>;
  return (
    <ul className="ev-evidence">
      {objects.map((item, index) => (
        <li key={`${index}-${text(item.ref, "")}`}>
          <span className="ev-evidence__source">{text(item.source, "来源未记")}{typeof item.ref === "string" && item.ref ? <> · <code>{item.ref}</code></> : null}</span>
          {typeof item.quote === "string" && item.quote ? <q>{item.quote}</q> : null}
        </li>
      ))}
    </ul>
  );
}

function FindingCard({ finding }: { readonly finding: FindingView }) {
  const raw = finding.raw;
  const target = asObject(raw.target);
  const missing = stringValue(raw.missing_material);
  const blocking = finding.severity === "blocking";
  const resolvedStatus = labelOrNull(FINDING_STATUS_LABELS, finding.status);
  const rowStatus: Tone = finding.status === "resolved" || finding.status === "withdrawn" || finding.status === "waived" ? "neutral" : "active";
  return (
    <details className="ev-finding" data-tone={blocking ? "danger" : "neutral"} open={blocking}>
      <summary>
        <span className="ev-finding__severity" data-tone={blocking ? "danger" : "neutral"}><EnumValue map={SEVERITY_LABELS} value={finding.severity} /></span>
        <span className="ev-finding__claim">{text(raw.claim, "未提供问题陈述")}</span>
        <span className="ev-finding__toggle" aria-hidden="true">＋</span>
      </summary>
      <div className="ev-finding__body">
        <div className="ev-finding__tags">
          <code>{finding.id}</code>
          <ToneBadge tone={rowStatus}><EnumValue map={FINDING_STATUS_LABELS} value={finding.status} /></ToneBadge>
          <span className="ev-tag">处理方式 · <EnumValue map={KIND_LABELS} value={finding.kind} /></span>
          {typeof raw.category === "string" ? <span className="ev-tag">{raw.category}</span> : null}
        </div>
        {missing !== null ? (
          <div className="ev-missing-material"><strong>缺失材料</strong><p>{missing}</p></div>
        ) : null}
        {raw.missing_material !== undefined && raw.missing_material !== null && typeof raw.missing_material !== "string" ? (
          <p className="ev-warning">missing_material 类型无法识别，原文值：<code>{JSON.stringify(raw.missing_material)}</code></p>
        ) : null}
        {raw.rationale !== undefined ? <div className="ev-field"><span>判断理由</span><p>{statusText(raw.rationale)}</p></div> : null}
        {target ? (
          <div className="ev-field">
            <span>定位</span>
            <p>
              {[stringValue(target.artifact), stringValue(target.revision), stringValue(target.anchor)].filter(Boolean).join(" / ") || "未提供定位"}
              {stringValue(target.quote) ? <q>{stringValue(target.quote)}</q> : null}
            </p>
          </div>
        ) : null}
        {raw.evidence !== undefined ? <div className="ev-field"><span>证据</span><EvidenceList items={asArray(raw.evidence)} /></div> : null}
        {raw.required_change !== undefined && raw.required_change !== null ? (
          <div className="ev-field ev-field--action"><span>要求的修改</span><p>{raw.required_change === "" ? "—" : statusText(raw.required_change)}</p></div>
        ) : null}
        {raw.affected_goal_or_rule !== undefined && raw.affected_goal_or_rule !== null ? (
          <div className="ev-field"><span>影响的目标 / 规则</span><p>{statusText(raw.affected_goal_or_rule)}</p></div>
        ) : null}
        {resolvedStatus === null && typeof finding.status === "string" && finding.status !== "" && finding.status !== "—" ? (
          <p className="ev-warning">状态原文 <code>{finding.status}</code> 未识别；不映射为任何关闭状态。</p>
        ) : null}
      </div>
    </details>
  );
}

export function ReviewGrid({ bundle }: { readonly bundle: EvaluationBundle }) {
  return (
    <div className="ev-reviews">
      {SEAT_ORDER.map((seat: Seat, index) => {
        const resource = bundle.reviews[seat];
        const review = resource.state === "ok" ? resource.data : null;
        const { items, warning } = findingsForReview(review);
        const blocking = items.filter((item) => item.severity === "blocking").length;
        const advisory = items.filter((item) => item.severity === "advisory").length;
        const statusLabel = labelOrNull(REVIEW_STATUS_LABELS, review?.status);
        const mismatchedSeat = review && typeof review.seat === "string" && review.seat !== seat;
        const mismatchedEval = review && typeof review.evaluation_id === "string" && review.evaluation_id !== bundle.id;
        return (
          <article className="ev-review" key={seat} aria-label={`评审席位：${SEAT_LABELS[seat]}`} data-tone={review ? "neutral" : "unknown"}>
            <header className="ev-review__head">
              <span className="ev-review__index">{String(index + 1).padStart(2, "0")}</span>
              <div>
                <h3>{SEAT_LABELS[seat]}</h3>
                <span className="ev-review__code">{seat} / REVIEW</span>
              </div>
              {review ? (
                <ToneBadge tone={review.status === "complete" && statusLabel !== null ? "ok" : "unknown"}>
                  {statusLabel !== null ? statusLabel : <>— <code>{rawOrDash(review.status)}</code></>}
                </ToneBadge>
              ) : <ToneBadge tone="unknown">记录缺失</ToneBadge>}
            </header>
            {!review ? <ResourceProblem resource={resource} subject="本席位评审记录" /> : (
              <>
                <div className="ev-review__counts">
                  <span data-tone={blocking > 0 ? "danger" : "neutral"}><b>{blocking}</b> 条阻断项</span>
                  <span><b>{advisory}</b> 条建议项</span>
                  {statusLabel === null ? <span className="ev-warning">未知状态 <code>{rawOrDash(review.status)}</code></span> : null}
                </div>
                {mismatchedSeat || mismatchedEval ? (
                  <p className="ev-warning">评审归属与文件位置不一致：seat=<code>{rawOrDash(review.seat)}</code>，evaluation_id=<code>{rawOrDash(review.evaluation_id)}</code>。保留原文，不静默改归。</p>
                ) : null}
                {warning !== null ? <p className="ev-warning">{warning}</p> : null}
                {items.length > 0 ? (
                  <div className="ev-findings">{items.map((finding, findingIndex) => <FindingCard key={`${finding.id}-${findingIndex}`} finding={finding} />)}</div>
                ) : warning === null ? <p className="ev-muted ev-review__empty">这一席位的记录未列出问题。</p> : null}
                <footer className="ev-review__foot"><code>{text(review.review_id, "review_id 未提供")}</code></footer>
              </>
            )}
          </article>
        );
      })}
    </div>
  );
}

const NEXT_ACTION_LABELS: Readonly<Record<string, string>> = {
  accept: "可进入接受", revise: "退回修改方案", needs_human: "交由人工决定",
};

function AutoDecisionCard({ bundle }: { readonly bundle: EvaluationBundle }) {
  const resource = bundle.decision;
  const decision = resource.state === "ok" ? resource.data : null;
  const context = decisionContext(bundle);
  if (!decision) {
    return (
      <article className="ev-card ev-decision" aria-label="自动评价决定">
        <DecisionHeading />
        <ResourceProblem resource={resource} subject="自动决定记录" />
      </article>
    );
  }
  const decisionTarget = asObject(decision.target);
  const outcomeTone: Tone = !context.known ? "unknown" : context.outcome === "pass" ? "ok" : context.outcome === "revise" ? "danger" : "human";
  return (
    <article className="ev-card ev-decision" aria-label="自动评价决定" data-tone={outcomeTone}>
      <DecisionHeading ruleId={context.ruleId} />
      <div className="ev-decision__verdict">
        <span className="ev-decision__seal">规则结论</span>
        {context.known && context.outcomeText ? <strong>{context.outcomeText}</strong> : <strong>— <code>{rawOrDash(context.outcome)}</code></strong>}
        {!context.known ? <p className="ev-warning">自动决定 outcome 未识别或缺失；显示原文，不将其折算为通过或等待人工。</p> : null}
      </div>
      <p className="ev-decision__rule">{context.blockingLine}</p>
      <dl className="ev-facts ev-facts--compact">
        <div><dt>决定 ID</dt><dd><code>{text(decision.decision_id)}</code></dd></div>
        <div><dt>目标修订</dt><dd><code>{text(decisionTarget?.proposal_revision_id ?? decision.proposal_revision_id)}</code></dd></div>
        <div><dt>下一动作</dt><dd><EnumValue map={NEXT_ACTION_LABELS} value={context.nextAction} /></dd></div>
        <div><dt>规则版本</dt><dd><code>{text(decision.policy_version)}</code></dd></div>
      </dl>
      <div className="ev-reasons">
        <span className="ev-label">触发原因</span>
        {context.reasonCodes.length > 0 ? <div className="ev-code-row">{context.reasonCodes.map((code) => <code key={code}>{code}</code>)}</div> : <span className="ev-muted">记录未列出 reason_codes</span>}
      </div>
      <div className="ev-decision__ids">
        <span className="ev-label">记录为未关闭的阻断项</span>
        {asArray(decision.open_blocking_finding_ids).length > 0 ? (
          <ul className="ev-id-list">{asArray(decision.open_blocking_finding_ids).map((id, index) => <li key={`${index}-${String(id)}`}><code>{rawOrDash(id)}</code></li>)}</ul>
        ) : <span className="ev-muted">无（{text(decision.outcome)}）</span>}
      </div>
      <p className="ev-card__foot">来源 <code>{resource.path}</code>。这是规则决定，不是人工决定，也不等同于接受记录。</p>
    </article>
  );
}

function DecisionHeading({ ruleId }: { readonly ruleId?: string | null }) {
  return (
    <header className="ev-card__head">
      <div><span className="ev-eyebrow">RULE DECISION / 规则决定</span><h3>自动决定</h3></div>
      {ruleId ? <ToneBadge tone="neutral">规则 <code>{ruleId}</code></ToneBadge> : null}
    </header>
  );
}

function Retrospective({ bundle }: { readonly bundle: EvaluationBundle }) {
  const rows = retroRows(bundle);
  const fresh = newFindings(bundle);
  const decision = bundle.decision;
  const decisionOk = decision.state === "ok" ? decision.data : null;
  const reviewsOk = SEAT_ORDER.filter((seat) => bundle.reviews[seat].state === "ok").length;
  return (
    <article className="ev-card ev-retro" aria-label="往轮问题复盘">
      <header className="ev-card__head">
        <div><span className="ev-eyebrow">THEN → NOW / 复盘</span><h3>旧问题去了哪里</h3></div>
        <ToneBadge tone={rows.length > 0 || fresh.length > 0 ? "active" : "neutral"}>{rows.length} 条复核 · {fresh.length} 条新增</ToneBadge>
      </header>
      {rows.length > 0 ? (
        <ol className="ev-retro__list">{rows.map((row) => (
          <li key={row.findingId} data-conflict={row.conflict || undefined}>
            <div className="ev-retro__top">
              <code>{row.findingId}</code>
              <ToneBadge tone={row.resolution === "resolved" ? "ok" : row.resolution === "withdrawn" ? "neutral" : row.resolution === "unresolved" ? "human" : "unknown"}>
                {row.resolutionLabel ?? <>— <code>{rawOrDash(row.resolution)}</code></>}
              </ToneBadge>
            </div>
            {row.reason !== "—" && row.reason !== "" ? <p>{row.reason}</p> : null}
            {row.seat ? <span className="ev-retro__seat">原席位 {labelOrNull({ requirement: SEAT_LABELS.requirement, feasibility: SEAT_LABELS.feasibility, delivery: SEAT_LABELS.delivery }, row.seat) ?? row.seat}</span> : null}
            <div className="ev-source-tags">{row.sources.map((source) => <code key={source}>{source}</code>)}</div>
            {row.conflict ? <p className="ev-warning">不同来源给出的解决状态不一致，均保留来源，不擅自覆盖。</p> : null}
          </li>
        ))}</ol>
      ) : <p className="ev-muted ev-card__empty">所读记录没有列出往轮问题复核。</p>}
      <div className="ev-retro__new">
        <span className="ev-label">本轮新增问题</span>
        {fresh.length > 0 ? (
          <ul className="ev-new-list">{fresh.map((finding, index) => (
            <li key={`${finding.id}-${index}`}>
              <ToneBadge tone={finding.severity === "blocking" ? "danger" : "neutral"}><EnumValue map={SEVERITY_LABELS} value={finding.severity} /></ToneBadge>
              <span>{text(finding.raw.claim, "未提供陈述")}</span>
              <code>{finding.id}</code>
            </li>
          ))}</ul>
        ) : reviewsOk === 0 ? <span className="ev-muted">没有可读的评审记录，无法判断是否新增。</span>
          : <span className="ev-muted">所读评审未列出新的问题编号。</span>}
      </div>
      <p className="ev-card__foot">来源：<code>decision.prior_finding_results</code> 与各席 <code>prior_finding_reviews</code>。{!decisionOk ? "自动决定缺失，只显示仍可读取的评审来源。" : reviewsOk === 0 ? "评审来源不可用，只显示规则决定中的复盘。" : ""}</p>
    </article>
  );
}

export function DecisionAndRetro({ bundle }: { readonly bundle: EvaluationBundle }) {
  return (
    <div className="ev-two-col">
      <AutoDecisionCard bundle={bundle} />
      <Retrospective bundle={bundle} />
    </div>
  );
}

function HumanDecisionCard({ human, evaluationId, bundle }: { readonly human: HumanDecisionBundle; readonly evaluationId: string; readonly bundle: EvaluationBundle }) {
  const record = human.record.state === "ok" ? human.record.data : null;
  const kindLabel = humanDecisionKind(record?.decision);
  const warnings = humanConsistencyWarnings(human, evaluationId, bundle);
  const reportText = human.report.state === "ok" ? human.report.data : null;
  return (
    <article className="ev-card ev-human" aria-label={`人工决定 ${human.id}`}>
      <header className="ev-card__head">
        <div><span className="ev-eyebrow">HUMAN RECORD / 人工留痕</span><h3>人工决定 <code>{human.id}</code></h3></div>
        <ToneBadge tone={kindLabel === null ? "unknown" : record?.decision === "terminate" || record?.decision === "retry_evaluation" ? "neutral" : "human"}>
          {kindLabel ?? <>— <code>{rawOrDash(record?.decision)}</code></>}
        </ToneBadge>
      </header>
      {!record ? <ResourceProblem resource={human.record} subject="人工决定记录" /> : (
        <>
          {kindLabel === null ? <p className="ev-warning">决定类型未识别，原文 <code>{rawOrDash(record.decision)}</code> 保留；不推断它代表接受或修改。</p> : null}
          {warnings.map((warning) => <p className="ev-warning" key={warning}>{warning}；只读展示，不据此重写记录。</p>)}
          <dl className="ev-facts ev-facts--compact">
            <div><dt>对应评价</dt><dd><code>{text(record.evaluation_id)}</code></dd></div>
            <div><dt>对应修订</dt><dd><code>{text(record.proposal_revision_id)}</code></dd></div>
            <div><dt>追加修订预算</dt><dd>{typeof record.extra_revisions === "number" ? `+${record.extra_revisions}` : rawOrDash(record.extra_revisions)}</dd></div>
            <div><dt>对应自动决定</dt><dd><code>{record.automation_decision_id === null ? "—（null）" : text(record.automation_decision_id)}</code></dd></div>
            <div><dt>记录时间</dt><dd><time>{statusText(record.created_at)}</time></dd></div>
            <div><dt>决定 ID</dt><dd><code>{text(record.human_decision_id)}</code></dd></div>
          </dl>
          <div className="ev-field"><span className="ev-label">理由</span><p>{statusText(record.reason)}</p></div>
          <div className="ev-field"><span className="ev-label">要求的修改</span><StringList values={asArray(record.required_changes)} /></div>
          <div className="ev-field"><span className="ev-label">下游条件</span><StringList values={asArray(record.conditions)} /></div>
          {asArray(record.waivers).length > 0 ? (
            <div className="ev-waivers">
              <span className="ev-label">接受的风险与豁免</span>
              {asArray(record.waivers).map((raw, index) => {
                const waiver = asObject(raw);
                return waiver ? (
                  <div className="ev-waiver" key={`${String(waiver.finding_id)}-${index}`}>
                    <code>{text(waiver.finding_id)}</code>
                    <dl>
                      <div><dt>接受风险</dt><dd>{statusText(waiver.accepted_risk)}</dd></div>
                      <div><dt>豁免理由</dt><dd>{statusText(waiver.reason)}</dd></div>
                      <div><dt>豁免条件</dt><dd><StringList values={asArray(waiver.conditions)} /></dd></div>
                    </dl>
                  </div>
                ) : <p className="ev-warning" key={index}>豁免记录格式无法识别：<code>{rawOrDash(raw)}</code></p>;
              })}
            </div>
          ) : null}
          {reportText !== null ? (
            <details className="ev-human__report" open>
              <summary>人工决定报告原文 <code>{human.report.path}</code></summary>
              {hdReportMissing(reportText).length > 0 ? <p className="ev-warning">报告缺少约定标题：{hdReportMissing(reportText).join("、")}。原文只读保留。</p> : null}
              <div className="ev-paper ev-paper--nested"><ReportBody source={reportText} /></div>
            </details>
          ) : <ResourceProblem resource={human.report} subject="人工决定报告" />}
        </>
      )}
    </article>
  );
}

function ReportBody({ source }: { readonly source: string }) {
  const parsed = reportTextExcerpts(source);
  return (
    <>
      {parsed.headers.length > 0 ? (
        <dl className="ev-report-meta">{parsed.headers.map(([key, value]) => <div key={`${key}-${value}`}><dt>{key}</dt><dd><code>{value}</code></dd></div>)}</dl>
      ) : null}
      <MarkdownReport text={parsed.body} />
    </>
  );
}

export function HumanDecisionsAndAcceptance({ bundle, ledger, raw }: {
  readonly bundle: EvaluationBundle; readonly ledger: EvaluationLedger; readonly raw: LoaderJson | null;
}) {
  const acceptances = ledger.acceptances;
  const localAcceptances = acceptances.filter((entry) => entry.id === raw?.current_acceptance_id || entry.id === raw?.currentAcceptanceId
    || (entry.record.state === "ok" && entry.record.data.evaluation_id === bundle.id));
  return (
    <div className="ev-two-col ev-two-col--records">
      <div className="ev-stack">
        <div className="ev-subhead"><span className="ev-eyebrow">HUMAN DECISIONS / 人工留痕</span><p>只读。提交决定、校验命令与回执不在此模块。</p></div>
        {bundle.humanDecisions.length > 0 ? bundle.humanDecisions.map((human) => (
          <HumanDecisionCard key={human.id} human={human} evaluationId={bundle.id} bundle={bundle} />
        )) : (
          <article className="ev-card ev-empty-card">
            <h3>尚无人工决定记录</h3>
            <p>没有读到本轮的人工决定文件。没有记录不等于已处理，也不等于已通过。</p>
            <p className="ev-card__foot">读取位置 <code>evaluations/{bundle.id}/human-decisions/</code></p>
          </article>
        )}
      </div>
      <div className="ev-stack">
        <div className="ev-subhead"><span className="ev-eyebrow">ACCEPTANCE / 接受记录</span><p>三型：自动接受、人工接受、人工豁免接受。只认当前有效记录。</p></div>
        {localAcceptances.length > 0 ? localAcceptances.map((entry) => (
          <AcceptanceCard key={entry.id} entry={entry} raw={raw} ledger={ledger} />
        )) : (
          <article className="ev-card ev-empty-card">
            <h3>本轮尚无接受记录</h3>
            <p>不存在可展示的接受文件。未记录不等于尚未处理，也不代表已获准进入下游。</p>
            <p className="ev-card__foot">读取位置 <code>acceptances/</code></p>
          </article>
        )}
      </div>
    </div>
  );
}

function AcceptanceCard({ entry, raw, ledger }: { readonly entry: AcceptanceBundle; readonly raw: LoaderJson | null; readonly ledger: EvaluationLedger }) {
  const assessment = assessAcceptance(entry, raw, ledger);
  const record = assessment.record;
  const kindLabel = labelOrNull(ACCEPTANCE_KIND_LABELS, record?.acceptance_kind);
  const valid = assessment.valid;
  return (
    <article className="ev-card ev-acceptance" data-valid={valid} aria-label={`接受记录 ${entry.id}`}>
      <header className="ev-card__head">
        <div><span className="ev-eyebrow">ACCEPTANCE RECORD</span><h3><code>{entry.id}</code></h3></div>
        <ToneBadge tone={valid ? "ok" : "danger"}>{assessment.label}</ToneBadge>
      </header>
      {!record ? <ResourceProblem resource={entry.record} subject="接受记录" /> : (
        <>
          <p className="ev-acceptance__state" data-tone={valid ? "ok" : "danger"}>{acceptanceDescription(assessment)}</p>
          {assessment.errors.length > 0 ? (
            <div className="ev-blockers" role="note"><strong>不可消费的原因</strong><ul>{assessment.errors.map((error) => <li key={error}>{error}</li>)}</ul></div>
          ) : null}
          <div className="ev-acceptance__kind">
            <span className="ev-label">接受类型</span>
            <strong>{kindLabel ?? <>— <code>{rawOrDash(record.acceptance_kind)}</code></>}</strong>
          </div>
          <dl className="ev-facts ev-facts--compact">
            <div><dt>评价</dt><dd><code>{text(record.evaluation_id)}</code></dd></div>
            <div><dt>决定 ID</dt><dd><code>{text(record.decision_id)}</code></dd></div>
            <div><dt>人工决定 ID</dt><dd><code>{record.human_decision_id === null ? "—（null）" : text(record.human_decision_id)}</code></dd></div>
            <div><dt>方案修订</dt><dd><code>{text(record.proposal_revision_id)}</code></dd></div>
            <div className="ev-fact--wide"><dt>方案哈希</dt><dd><code>{text(record.proposal_hash)}</code></dd></div>
            <div><dt>目标版本</dt><dd><code>{asObject(record.goal_ref)?.version === undefined ? "—" : statusText(asObject(record.goal_ref)?.version)}</code></dd></div>
            <div><dt>接受时间</dt><dd><time>{statusText(record.accepted_at)}</time></dd></div>
          </dl>
          <div className="ev-field"><span className="ev-label">记录的下游条件</span><StringList values={asArray(record.conditions)} /></div>
          {asArray(record.waived_blocking_findings).length > 0 ? (
            <div className="ev-acceptance__waived">
              <span className="ev-label">被豁免的阻断项</span>
              {asArray(record.waived_blocking_findings).map((item, index) => {
                const waiver = asObject(item);
                if (!waiver) return <p className="ev-warning" key={index}>豁免项格式无法识别：<code>{rawOrDash(item)}</code></p>;
                return (
                  <div className="ev-waiver" key={`${String(waiver.finding_id)}-${index}`}>
                    <code>{text(waiver.finding_id)}</code>
                    <dl>
                      <div><dt>问题</dt><dd>{statusText(waiver.claim)}</dd></div>
                      <div><dt>接受的风险</dt><dd>{statusText(waiver.risk)}</dd></div>
                      <div><dt>豁免理由</dt><dd>{statusText(waiver.reason)}</dd></div>
                      <div><dt>豁免条件</dt><dd><StringList values={asArray(waiver.conditions)} /></dd></div>
                    </dl>
                  </div>
                );
              })}
            </div>
          ) : null}
          {asArray(record.advisory_findings).length > 0 ? (
            <div className="ev-acceptance__advisory">
              <span className="ev-label">随接受记录保留的建议项</span>
              <ul>{asArray(record.advisory_findings).map((item, index) => {
                const advisory = asObject(item);
                return advisory ? (
                  <li key={`${String(advisory.finding_id)}-${index}`}><code>{text(advisory.finding_id)}</code><span>{statusText(advisory.claim)}</span><small>修改要求：{statusText(advisory.required_change)}</small></li>
                ) : <li key={index}>格式无法识别：<code>{rawOrDash(item)}</code></li>;
              })}</ul>
            </div>
          ) : null}
        </>
      )}
    </article>
  );
}
