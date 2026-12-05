import { useLayoutEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import type { Gate, GroupDetail, MeetingIssue } from "../../api/types";
import { Icon } from "../../ui/mac/icons";
import { Btn, Chip, Empty, KV } from "../../ui/mac/kit";
import { verdictLabel } from "../../ui/mac/meeting-labels";
import type { GateDecide } from "./gates";
import { GateList } from "./gates";
import { Markdown } from "./markdown";
import type { StageKey, StageRow } from "./shared";
import { budgetLabel, gateSection, RENDERED_STAGES, SECTION_LABEL, sectionClass } from "./shared";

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

/* ---------- 步骤条：聚焦式刻度尺 / 各段面板 / 分页 ---------- */

/** 段状态 → 短状态词，只出现在聚焦段的副标签里。 */
const STATE_WORD: Record<string, string> = {
  done: "已完成",
  active: "进行中",
  blocked: "受阻",
  pending: "待办",
};

/** 容器宽度决定两侧预览几段、要不要显示标签：不按窗口宽度算，侧栏收放时同一窗口差 152px。 */
function previewOf(width: number): { previews: number; tier: string } {
  if (!width) return { previews: 2, tier: "auto" };
  if (width >= 560) return { previews: 2, tier: "full" };
  if (width >= 460) return { previews: 1, tier: "pair" };
  if (width >= 360) return { previews: 1, tier: "points" };
  return { previews: 0, tier: "min" };
}

/** 顶上步骤条：聚焦式刻度尺。
 *  当前段是一张白卡（172 宽、带状态本色内环），两侧各留 1–2 段淡化预览，放不下的远端折成「·3 / 5·」chip。
 *  颜色只表示状态，尺寸与表面只表示「我在看哪一段」，连接线只表示走到哪。 */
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
  const navRef = useRef<HTMLElement | null>(null);
  const [width, setWidth] = useState(0);

  useLayoutEffect(() => {
    const el = navRef.current;
    if (!el) return;
    setWidth(el.clientWidth);
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver((entries) => {
      const box = entries[0]?.contentRect;
      if (box) setWidth(box.width);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const total = rows.length;
  const currentIndex = Math.max(0, rows.findIndex((row) => row.key === shownKey));
  const { previews, tier } = previewOf(width);
  const waitingOf = (key: StageKey) => gates.filter((gate) => gateSection(gate) === key).length;

  const leftStart = Math.max(0, currentIndex - previews);
  const rightEnd = Math.min(total - 1, currentIndex + previews);
  const foldLeft = leftStart;
  const foldRight = total - 1 - rightEnd;

  const jump = (key: StageKey) => {
    onSelect(key);
    requestAnimationFrame(() => {
      navRef.current?.querySelector<HTMLButtonElement>(`[data-step="${key}"]`)?.focus();
    });
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLElement>) => {
    const span = event.key === "PageDown" ? 3 : event.key === "PageUp" ? -3 : 0;
    let next = -1;
    if (event.key === "ArrowRight") next = currentIndex + 1;
    else if (event.key === "ArrowLeft") next = currentIndex - 1;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = total - 1;
    else if (span) next = currentIndex + span;
    else return;
    const target = rows[Math.min(total - 1, Math.max(0, next))];
    if (!target) return;
    event.preventDefault();
    jump(target.key);
  };

  /* 聚焦窗口：只画当前段和两侧各 1–2 段；窗口居中，两侧留白各由一条虚线接到折叠 chip。 */
  const windowNodes: ReactNode[] = [];

  for (let index = leftStart; index <= rightEnd; index += 1) {
    const row = rows[index];
    const isCurrent = index === currentIndex;
    const waiting = waitingOf(row.key);
    const stateClass = row.state === "active" ? "is-running" : `is-${row.state}`;
    const cls = [
      "gp-step",
      stateClass,
      isCurrent ? "is-current" : index < currentIndex ? "is-prev" : "is-next",
      !isCurrent && Math.abs(index - currentIndex) === 2 ? "is-point" : "",
    ]
      .filter(Boolean)
      .join(" ");

    if (index > leftStart) {
      const prev = rows[index - 1];
      const cut = prev.state === "blocked";
      const walked = prev.state === "done" || prev.state === "active";
      const wide = isCurrent || index - 1 === currentIndex;
      windowNodes.push(
        <span
          key={`link-${prev.key}`}
          className={[
            "gp-steps-link",
            cut ? "is-cut" : walked ? "is-walked" : "",
            wide ? "is-wide" : "",
          ]
            .filter(Boolean)
            .join(" ")}
          aria-hidden
        />,
      );
    }

    windowNodes.push(
      <button
        key={row.key}
        type="button"
        data-step={row.key}
        className={cls}
        onClick={() => onSelect(row.key)}
        tabIndex={isCurrent ? 0 : -1}
        aria-current={isCurrent ? "step" : undefined}
        aria-label={`第 ${index + 1} 段 ${row.label}，${STATE_WORD[row.state] ?? row.state}${
          waiting ? `，${waiting} 项待办` : ""
        }`}
        title={waiting ? `${row.label} · ${waiting} 项待处理` : row.label}
      >
        <span className="gp-step-mark">
          {row.state === "done" ? <Icon name="check" size={11} strokeWidth={2.4} /> : null}
          {row.state === "active" ? <i className="gp-step-arc" /> : null}
          {row.state === "blocked" ? <Icon name="alert" size={11} strokeWidth={2.2} /> : null}
        </span>
        <span className="gp-step-txt">
          <span className="gp-step-line">
            <span className="gp-step-label">{row.label}</span>
            {waiting ? <b className="gp-step-count">{waiting}</b> : null}
          </span>
          {isCurrent ? (
            <span className="gp-step-sub">
              {index + 1}/{total} · {STATE_WORD[row.state] ?? row.state}
            </span>
          ) : null}
        </span>
      </button>,
    );
  }

  const leftTarget = rows[leftStart - 1];
  const rightTarget = rows[rightEnd + 1];

  return (
    <nav
      ref={navRef}
      className="gp-steps"
      data-tier={tier}
      aria-label={`组会分段，共 ${total} 段`}
      onKeyDown={onKeyDown}
    >
      {/* 左侧：还有几段没展开，点一下跳过去；虚线把 chip 接到聚焦窗口 */}
      <div className="gp-steps-side">
        {foldLeft > 0 ? (
          <>
            <button
              type="button"
              className="gp-step-chip"
              onClick={() => leftTarget && jump(leftTarget.key)}
              aria-label={`前面还有 ${foldLeft} 段，跳到第 ${leftStart} 段`}
            >
              ·{foldLeft}
            </button>
            <span className="gp-steps-fill" aria-hidden />
          </>
        ) : null}
      </div>

      <div className="gp-steps-window">{windowNodes}</div>

      <div className="gp-steps-side is-right">
        {foldRight > 0 ? (
          <>
            <span className="gp-steps-fill" aria-hidden />
            <button
              type="button"
              className="gp-step-chip"
              onClick={() => rightTarget && jump(rightTarget.key)}
              aria-label={`后面还有 ${foldRight} 段，跳到第 ${rightEnd + 2} 段`}
            >
              {foldRight}·
            </button>
          </>
        ) : null}
      </div>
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

/* ---------- 阶段装配：方案 → 评价 → 需求 → 通用段 + 分页 ---------- */

export type StageActions = {
  onGatesDone: () => void;
  onEditRoster: () => void;
  onDecideGate: GateDecide;
  /** 门卡判定失败（非 409）时催一次重取：让陈旧的确认点有机会被刷新掉。 */
  onResync?: () => void;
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
  // 评审结论取「最近一次已判定的评审门」：传给 GateList 的 gates 只有未决门，
  // 用它找 verdict 会在门一判定后就变空。
  const reviewGates = detail.gates.filter((gate) => gateSection(gate) === "review");
  const reviewDecided = [...reviewGates].reverse().find((gate) => gate.status !== "open") ?? null;
  const reviewDecision = ((reviewDecided ?? reviewGates[reviewGates.length - 1])?.decision ?? {}) as Record<string, unknown>;
  const reviewVerdict = String(
    reviewDecision.verdict ?? reviewDecision.result ?? reviewDecision.status ?? "",
  ).trim();

  const shownIndex = stageRows.findIndex((row) => row.key === shownKey);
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
        onResync={actions.onResync}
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
        onResync={actions.onResync}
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
        onResync={actions.onResync}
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
        onResync={actions.onResync}
      />

      <Pager prev={prevRow} next={nextRow} onSelect={onSelectStage} />
    </>
  );
}
