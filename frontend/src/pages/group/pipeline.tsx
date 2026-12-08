import type { Gate, GroupDetail, MeetingIssue } from "../../api/types";
import { Icon } from "../../ui/mac/icons";
import { Btn, Chip, Empty, KV } from "../../ui/mac/kit";
import { verdictLabel } from "../../ui/mac/meeting-labels";
import type { GateDecide } from "./gates";
import { GateList } from "./gates";
import { Markdown } from "./markdown";
import type { StageKey, StageRow } from "./shared";
import { budgetLabel, gateSection, RENDERED_STAGES, SECTION_LABEL, sectionClass, STATE_NOTE } from "./shared";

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
      {issues.map((issue) => (
        <div key={issue.id} className="gp-issue">
          <div className="gp-issue-head">
            <span className="gp-issue-id">{issue.id}</span>
            {issue.location ? <span className="gp-note">{issue.location}</span> : null}
            {issue.accepted === true ? <Chip tone="ok">已采纳</Chip> : null}
            {issue.accepted === false ? <Chip tone="bad">已驳回</Chip> : null}
          </div>
          <div className="gp-issue-problem">{issue.problem || issue.category || "(没有描述)"}</div>
          {issue.suggestion ? <div className="gp-issue-fix">建议：{issue.suggestion}</div> : null}
          <div className="gp-issue-acts">
            <Btn onClick={() => void onPatch(issue, true)}>采纳</Btn>
            <Btn onClick={() => void onPatch(issue, false)}>驳回</Btn>
          </div>
        </div>
      ))}
    </div>
  );
}

/* ---------- 步骤条 / 各段面板 / 分页 / 其余段 ---------- */

/** 顶上步骤条：按 detail.stages 数据驱动，后端加段这里自动多一格。 */
export function StepBar({
  rows,
  shownKey,
  gates,
  onSelect,
}: {
  rows: StageRow[];
  shownKey: StageKey;
  gates: Gate[];
  onSelect: (key: StageKey) => void;
}) {
  return (
    <nav className="gp-steps" aria-label="组会分段">
      {rows.map((row) => {
        const waiting = gates.filter((gate) => gateSection(gate) === row.key).length;
        const isShown = row.key === shownKey;
        return (
          <button
            key={row.key}
            type="button"
            className={`gp-step is-${row.state}${isShown ? " is-active" : ""}`}
            onClick={() => onSelect(row.key)}
            aria-current={isShown ? "step" : undefined}
            title={waiting ? `${row.label} · ${waiting} 项待处理` : row.label}
          >
            <span className="gp-step-mark">
              {row.state === "done" ? (
                <Icon name="check" size={12} />
              ) : row.state === "blocked" ? (
                <Icon name="alert" size={12} />
              ) : (
                <i />
              )}
              {waiting ? <b className="gp-step-count">{waiting}</b> : null}
            </span>
            <span className="gp-step-label">{row.label}</span>
          </button>
        );
      })}
    </nav>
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
      <GateList gates={gates} onDone={onGatesDone} onEditRoster={onEditRoster} onDecide={onDecideGate} />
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
      <GateList gates={gates} onDone={onGatesDone} onEditRoster={onEditRoster} onDecide={onDecideGate} />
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
      <GateList gates={gates} onDone={onGatesDone} onEditRoster={onEditRoster} onDecide={onDecideGate} />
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
  pos,
  total,
  openCount,
  onSelect,
}: {
  prev: StageRow | null;
  next: StageRow | null;
  pos: number;
  total: number;
  openCount: number;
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
      <span className="gp-pager-pos">
        第 {pos} / {total} 段
        {openCount ? ` · ${openCount} 项待处理` : ""}
      </span>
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

/** 其余段只留一行标题：内容收起来了，不是被删了。 */
export function OthersList({
  rows,
  shownKey,
  waitingOf,
  onSelect,
}: {
  rows: StageRow[];
  shownKey: StageKey;
  waitingOf: (key: StageKey) => number;
  onSelect: (key: StageKey) => void;
}) {
  return (
    <div className="gp-others">
      <div className="gp-others-head">
        另外 {Math.max(0, rows.length - 1)} 段（点这里或上方步骤条查看）
      </div>
      {rows
        .filter((row) => row.key !== shownKey)
        .map((row) => {
          const waiting = waitingOf(row.key);
          return (
            <button
              key={row.key}
              type="button"
              className={`gp-other is-${row.state}`}
              onClick={() => onSelect(row.key)}
            >
              <span className="gp-other-mark" />
              <span className="gp-other-label">{row.label}</span>
              <span className="gp-other-note">
                {waiting
                  ? `共 ${waiting} 项待处理 · 点上方步骤条查看`
                  : STATE_NOTE[row.state]}
              </span>
            </button>
          );
        })}
    </div>
  );
}

/* ---------- 阶段装配：方案 → 评价 → 需求 → 通用段 + 分页 + 其余段 ---------- */

export type StageActions = {
  onGatesDone: () => void;
  onEditRoster: () => void;
  onDecideGate: GateDecide;
};

/**
 * 把「方案之后」的整条阶段链装在一起：纯展示与纯派生，数据、选中态与接口都在页面层。
 * 讨论段在它前面单独装配（聊天室有自己的滚动与输入框）。
 */
export function StageArea({
  detail,
  stageRows,
  stageBodies,
  shownKey,
  proposalBody,
  requirementBody,
  gates,
  actions,
  onSelectStage,
  onCopy,
  onDownload,
  onPatchIssue,
}: {
  detail: GroupDetail;
  stageRows: StageRow[];
  stageBodies: Record<string, string>;
  shownKey: StageKey;
  proposalBody: string;
  requirementBody: string;
  gates: Gate[];
  actions: StageActions;
  onSelectStage: (key: StageKey) => void;
  onCopy: () => void;
  onDownload: () => void;
  onPatchIssue: (issue: MeetingIssue, accepted: boolean) => Promise<void>;
}) {
  const gatesIn = (key: StageKey) => gates.filter((gate) => gateSection(gate) === key);
  const labelOf = (key: StageKey) =>
    stageRows.find((row) => row.key === key)?.label ?? SECTION_LABEL[key] ?? key;
  const waitReason = (key: StageKey): string => {
    const stage = detail.stages.find((item) => String(item.key) === key);
    if (detail.run.status === "failed") return "组会失败，这一段没有产出。";
    if (detail.run.status === "stopped") return "组会已停止，这一段没有产出。";
    if (stage?.state === "blocked") return `「${stage.label}」受阻，先处理上方的确认点。`;
    if (stage?.state === "active") return `「${stage.label}」正在进行，落稿后会出现在这里。`;
    if (stage?.state === "pending") return `还没走到「${stage.label}」：等前一段确认后再落稿。`;
    return "产物还在生成，稍后自动刷新。";
  };

  const issues = detail.meeting?.issues ?? [];
  const reviewGate = detail.gates.find((gate) => gateSection(gate) === "review") ?? null;
  const reviewDecision = (reviewGate?.decision ?? {}) as Record<string, unknown>;
  const reviewVerdict = String(
    reviewDecision.verdict ?? reviewDecision.result ?? reviewDecision.status ?? "",
  ).trim();

  const shownIndex = stageRows.findIndex((row) => row.key === shownKey);
  const shownPos = shownIndex >= 0 ? shownIndex + 1 : 1;
  const prevRow = shownIndex > 0 ? stageRows[shownIndex - 1] : null;
  const nextRow =
    shownIndex >= 0 && shownIndex < stageRows.length - 1 ? stageRows[shownIndex + 1] : null;

  return (
    <>
      <ProposalSection
        body={proposalBody}
        shown={shownKey === "proposal"}
        className={sectionClass(shownKey, "proposal")}
        label={labelOf("proposal")}
        hint={waitReason("proposal")}
        gates={gatesIn("proposal")}
        onGatesDone={actions.onGatesDone}
        onEditRoster={actions.onEditRoster}
        onDecideGate={actions.onDecideGate}
      />

      <ReviewSection
        issues={issues}
        verdict={reviewVerdict}
        shown={shownKey === "review"}
        className={sectionClass(shownKey, "review")}
        label={labelOf("review")}
        hint={waitReason("review")}
        gates={gatesIn("review")}
        onPatch={onPatchIssue}
        onGatesDone={actions.onGatesDone}
        onEditRoster={actions.onEditRoster}
        onDecideGate={actions.onDecideGate}
      />

      <RequirementSection
        body={requirementBody}
        shown={shownKey === "requirement"}
        className={sectionClass(shownKey, "requirement")}
        label={labelOf("requirement")}
        hint={waitReason("requirement")}
        gates={gatesIn("requirement")}
        onCopy={onCopy}
        onDownload={onDownload}
        onGatesDone={actions.onGatesDone}
        onEditRoster={actions.onEditRoster}
        onDecideGate={actions.onDecideGate}
      />

      <GenericStageSections
        rows={stageRows}
        stageBodies={stageBodies}
        shownKey={shownKey}
        classNameOf={(key) => sectionClass(shownKey, key)}
        hintOf={waitReason}
        gatesOf={gatesIn}
        onGatesDone={actions.onGatesDone}
        onEditRoster={actions.onEditRoster}
        onDecideGate={actions.onDecideGate}
      />

      <Pager
        prev={prevRow}
        next={nextRow}
        pos={shownPos}
        total={stageRows.length}
        openCount={gates.length}
        onSelect={onSelectStage}
      />

      <OthersList
        rows={stageRows}
        shownKey={shownKey}
        waitingOf={(key) => gatesIn(key).length}
        onSelect={onSelectStage}
      />
    </>
  );
}
