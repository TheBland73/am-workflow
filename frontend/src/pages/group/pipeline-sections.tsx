import type { Gate, GroupDetail, MeetingIssue } from "../../api/types";
import { Icon } from "../../ui/mac/icons";
import { Btn, Chip, Empty, KV } from "../../ui/mac/kit";
import { verdictLabel } from "../../ui/mac/meeting-labels";
import type { GateDecide } from "./gates";
import { GateList } from "./gates";
import { Markdown } from "./markdown";
import type { StageKey, StageRow } from "./shared";
import { budgetLabel, RENDERED_STAGES } from "./shared";

/* ---------- 意见账本（多方评价） ---------- */

function IssueLedger({
  issues,
  onPatch,
}: {
  issues: MeetingIssue[];
  onPatch: (issue: MeetingIssue, accepted: boolean) => Promise<void>;
}) {
  if (!issues.length) return null;
  return (
    <div className="gp-ledger">
      {issues.map((issue) => {
        const hasMeta = Boolean(issue.location) || issue.accepted === true || issue.accepted === false;
        return (
          /* .gp-issue 是 3 轨 grid（34px 编号 / minmax(0,1fr) 正文 / auto 动作），
             DOM 的直接子元素也必须恰好 3 个且顺序一致：编号 → 正文块 → 动作块。
             多包一层或把编号塞进 head，轨道就会错位到 34px 列里竖排。 */
          <div key={issue.id} className="gp-issue">
            <span className="gp-issue-id">{issue.id}</span>
            <div className="gp-issue-body">
              {hasMeta ? (
                <div className="gp-issue-head">
                  {issue.location ? <span className="gp-note">{issue.location}</span> : null}
                  {issue.accepted === true ? <Chip tone="ok">已采纳</Chip> : null}
                  {issue.accepted === false ? <Chip tone="bad">已驳回</Chip> : null}
                </div>
              ) : null}
              <div className="gp-issue-problem">{issue.problem || issue.category || "(没有描述)"}</div>
              {issue.suggestion ? <div className="gp-issue-fix">建议：{issue.suggestion}</div> : null}
            </div>
            <div className="gp-issue-acts">
              <Btn onClick={() => void onPatch(issue, true)}>采纳</Btn>
              <Btn onClick={() => void onPatch(issue, false)}>驳回</Btn>
            </div>
          </div>
        );
      })}
    </div>
  );
}

/** 1. 想法与材料 */
export function IdeaSection({
  detail,
  shown,
  className,
  label,
}: {
  detail: GroupDetail;
  shown: boolean;
  className: string;
  label: string;
}) {
  return (
    <section className={className} id="gp-sec-idea" hidden={!shown}>
      <div className="gp-sec-head">
        <span className="gp-sec-title">{label}</span>
        <span className="gp-sec-note">{detail.materials.length} 份材料</span>
      </div>
      <div className="gp-idea">
        <div className="gp-idea-label">原始想法</div>
        <Markdown text={detail.run.idea} />
      </div>
      <div className="gp-meta">
        <KV k="预算" v={budgetLabel(detail.run.spent_tokens, detail.run.budget_tokens)} />
      </div>
      {detail.materials.length ? (
        <div className="gp-material">
          {detail.materials.map((material) => (
            <span key={material.name} className="gp-chips">
              {material.name} · {material.chars} 字
            </span>
          ))}
        </div>
      ) : null}
    </section>
  );
}

/** 3. 建设方案 */
export function ProposalSection({
  body,
  shown,
  className,
  label,
  hint,
  gates,
  onGatesDone,
  onEditRoster,
  onDecideGate,
  onResync,
}: {
  body: string;
  shown: boolean;
  className: string;
  label: string;
  hint: string;
  gates: Gate[];
  onGatesDone: () => void;
  onEditRoster: () => void;
  onDecideGate: GateDecide;
  onResync?: () => void;
}) {
  return (
    <section className={className} id="gp-sec-proposal" hidden={!shown}>
      <div className="gp-sec-head">
        <span className="gp-sec-title">{label}</span>
        <span className="gp-sec-note">
          {body ? `方案已落稿 · ${body.length} 字` : "方案还没落稿"}
        </span>
      </div>
      {body ? (
        <Markdown text={body} />
      ) : (
        <Empty icon="layers" title="建设方案还没生成" hint={hint} />
      )}
      <GateList gates={gates} onDone={onGatesDone} onEditRoster={onEditRoster} onDecide={onDecideGate} onResync={onResync} />
    </section>
  );
}

/** 4. 多方评价 */
export function ReviewSection({
  issues,
  verdict,
  shown,
  className,
  label,
  hint,
  gates,
  onPatch,
  onGatesDone,
  onEditRoster,
  onDecideGate,
  onResync,
}: {
  issues: MeetingIssue[];
  verdict: string;
  shown: boolean;
  className: string;
  label: string;
  hint: string;
  gates: Gate[];
  onPatch: (issue: MeetingIssue, accepted: boolean) => Promise<void>;
  onGatesDone: () => void;
  onEditRoster: () => void;
  onDecideGate: GateDecide;
  onResync?: () => void;
}) {
  return (
    <section className={className} id="gp-sec-review" hidden={!shown}>
      <div className="gp-sec-head">
        <span className="gp-sec-title">{label}</span>
        <span className="gp-sec-note">
          {verdict
            ? verdictLabel(verdict)
            : issues.length
              ? `${issues.length} 条意见`
              : "还没开始评审"}
        </span>
      </div>
      {issues.length ? (
        <IssueLedger issues={issues} onPatch={onPatch} />
      ) : (
        <Empty icon="eye" title="多方评价还没开始" hint={hint} />
      )}
      <GateList gates={gates} onDone={onGatesDone} onEditRoster={onEditRoster} onDecide={onDecideGate} onResync={onResync} />
    </section>
  );
}

/** 5. 需求规格 */
export function RequirementSection({
  body,
  shown,
  className,
  label,
  hint,
  gates,
  onCopy,
  onDownload,
  onGatesDone,
  onEditRoster,
  onDecideGate,
  onResync,
}: {
  body: string;
  shown: boolean;
  className: string;
  label: string;
  hint: string;
  gates: Gate[];
  onCopy: () => void;
  onDownload: () => void;
  onGatesDone: () => void;
  onEditRoster: () => void;
  onDecideGate: GateDecide;
  onResync?: () => void;
}) {
  return (
    <section className={className} id="gp-sec-requirement" hidden={!shown}>
      <div className="gp-sec-head">
        <span className="gp-sec-title">{label}</span>
        <div className="gp-sec-actions">
          <Btn onClick={onCopy} disabled={!body}>
            <Icon name="copy" size={13} /> 复制
          </Btn>
          <Btn onClick={onDownload} disabled={!body}>
            <Icon name="download" size={13} /> 下载
          </Btn>
        </div>
      </div>
      {body ? (
        <Markdown text={body} />
      ) : (
        <Empty icon="file" title="需求规格还没生成" hint={hint} />
      )}
      <GateList gates={gates} onDone={onGatesDone} onEditRoster={onEditRoster} onDecide={onDecideGate} onResync={onResync} />
    </section>
  );
}

/**
 * 后端新加的段（设计规格 / 任务分解 / 任务编排…）：认得出的用后端 label，
 * 认不得的也不吞掉——一律给一块独立面板，没产出就说没产出。
 */
export function GenericStageSections({
  rows,
  stageBodies,
  shownKey,
  classNameOf,
  hintOf,
  gatesOf,
  onGatesDone,
  onEditRoster,
  onDecideGate,
  onResync,
}: {
  rows: StageRow[];
  stageBodies: Record<string, string>;
  shownKey: StageKey;
  classNameOf: (key: StageKey) => string;
  hintOf: (key: StageKey) => string;
  gatesOf: (key: StageKey) => Gate[];
  onGatesDone: () => void;
  onEditRoster: () => void;
  onDecideGate: GateDecide;
  onResync?: () => void;
}) {
  return (
    <>
      {rows
        .filter((row) => !RENDERED_STAGES.has(row.key))
        .map((row) => {
          const body = (stageBodies[row.key] ?? "").trim();
          return (
            <section
              key={row.key}
              className={classNameOf(row.key)}
              id={`gp-sec-${row.key}`}
              hidden={shownKey !== row.key}
            >
              <div className="gp-sec-head">
                <span className="gp-sec-title">{row.label}</span>
                <span className="gp-sec-note">
                  {body
                    ? `${body.length} 字`
                    : row.state === "active"
                      ? "引擎正在写这一段"
                      : row.state === "done"
                        ? "这一段没有独立的文稿"
                        : "这一段还没有输出"}
                </span>
              </div>
              {body ? (
                <Markdown text={body} />
              ) : (
                <div className="gp-empty">
                  <span className="gp-empty-mark">
                    <Icon name={row.state === "blocked" ? "alert" : "layers"} size={16} />
                  </span>
                  <b>
                    {row.state === "active"
                      ? "正在生成"
                      : row.state === "done"
                        ? "已产出，但没有独立文稿"
                        : "这一段还没有输出"}
                  </b>
                  <span>{hintOf(row.key)}</span>
                </div>
              )}
              <GateList
                gates={gatesOf(row.key)}
                onDone={onGatesDone}
                onEditRoster={onEditRoster}
                onDecide={onDecideGate}
                onResync={onResync}
              />
            </section>
          );
        })}
    </>
  );
}

/** 一次只画一段：靠这两颗按钮和上方步骤条走路。 */
export function Pager({
  prev,
  next,
  onSelect,
}: {
  prev: StageRow | null;
  next: StageRow | null;
  onSelect: (key: StageKey) => void;
}) {
  return (
    <div className="gp-pager">
      <button
        type="button"
        className="gp-pager-btn"
        onClick={() => prev && onSelect(prev.key)}
        disabled={!prev}
      >
        ← 上一条{prev ? `：${prev.label}` : ""}
      </button>
      <button
        type="button"
        className="gp-pager-btn"
        onClick={() => next && onSelect(next.key)}
        disabled={!next}
      >
        {next ? `${next.label}：` : ""}下一条 →
      </button>
    </div>
  );
}
