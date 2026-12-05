import type { Gate, GroupDetail, GroupStage } from "../../api/types";
import { tokens } from "../../ui/mac/run-format";

/**
 * 组会详情页的域内共享层：常量、类型与纯函数。
 *
 * 页面按域拆成模块后，状态文案、阶段折叠、门到段落的归属、预算与尺寸格式化
 * 这些「多处要用、又不该各写一份」的东西集中在这里；不引 React，也不碰接口。
 */

export const POLL_MS = 8000;

/**
 * 等人状态下的补偿重取间隔。
 *
 * 停在确认点上时 SSE 与 8 秒轮询原本一起停掉，提交回答后若刷新被后端热重启掐断，
 * 页面就永久停在陈旧快照上。这里留一条更慢的腿：人等门时仍然定期自愈。
 */
export const RESYNC_MS = 4000;

/** 目录占用写成好读的尺寸。 */
export function bytesLabel(bytes: number): string {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value >= 100 || unit === 0 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`;
}

export const LIVE_STATUS = new Set(["pending", "running", "waiting_human"]);

/** run 状态的两个派生位：还在推进 / 其实挂在确认点上。 */
export function runFlags(status: string): { live: boolean; halted: boolean } {
  return {
    live: LIVE_STATUS.has(status),
    halted: status === "waiting_human" || status === "waiting_rework",
  };
}

/** 任务图是否已经落地、可以交给编排器；已经交接过的 run 也留着入口去打开编排图。 */
export function handoffState(detail: GroupDetail | null): { planId: string; canHandoff: boolean } {
  const planId = detail?.run.plan_id ?? "";
  const taskgraph = (detail?.stages ?? []).find((row) => row.key === "taskgraph");
  return { planId, canHandoff: Boolean(detail) && (Boolean(planId) || taskgraph?.state === "done") };
}

/**
 * 待处理确认点 = `detail.gates` ∪ `detail.meeting.checkpoints`，按 id 去重。
 * 合并时会议侧的条目（带 payload / kind）优先，工件型门仍来自 gates。
 */
export function collectOpenGates(detail: GroupDetail | null): Gate[] {
  const seen = new Map<number, Gate>();
  for (const gate of detail?.gates ?? []) {
    if (gate.status === "open") seen.set(gate.id, gate);
  }
  for (const gate of detail?.meeting?.checkpoints ?? []) {
    if (gate.status !== "open") continue;
    const prev = seen.get(gate.id);
    seen.set(gate.id, prev ? { ...prev, ...gate } : gate);
  }
  return Array.from(seen.values()).sort((a, b) => a.id - b.id);
}

/** 点过步骤条就听用户的；没点过就跟着引擎走（后端加段也自动生效）。 */
export function resolveShownKey(
  pickedStage: StageKey,
  stageRows: StageRow[],
  currentStage: StageKey,
): StageKey {
  if (pickedStage && stageRows.some((row) => row.key === pickedStage)) return pickedStage;
  return stageRows.find((row) => row.key === currentStage)?.key ?? stageRows[0]?.key ?? currentStage;
}

/** 会改变页面观感的事件：收到任意一条就重取一次快照（其余 token 流不关心）。 */
export const MEETING_EVENTS = new Set([
  "run_created",
  "run_finished",
  "run_error",
  "run_stopped",
  "phase_entered",
  "node_started",
  "node_finished",
  "node_failed",
  "artifact_written",
  "gate_requested",
  "gate_decided",
  "nodes_reset",
  // 一次模型调用失败：会议里落了一条错误发言，页面要重取才看得见
  "meeting_error",
]);

/** 会议类事件不在 subscribeRun 的基础清单里，显式追加。 */
export const MEETING_STREAM_TYPES = [
  "meeting_thinking",
  "meeting_error",
  "meeting_started",
  "meeting_resumed",
  "meeting_finished",
  "meeting_phase",
  "meeting_turn_started",
  "meeting_turn_finished",
  "meeting_ledger_updated",
  "meeting_intervention_injected",
];

export const STATUS_LABEL: Record<string, string> = {
  pending: "排队中",
  running: "进行中",
  waiting_human: "等你处理",
  waiting_rework: "等返工",
  finished: "已完成",
  failed: "失败",
  stopped: "已停止",
};

/**
 * 分段 key 用**字符串**，不用联合类型：后端正要加「设计规格 / 开发任务分解 / 任务编排」，
 * 写死五个 key 会把这些段整个吞掉（既不显示也不报错）。步骤条、面板、待办跳转全部
 * 按 `detail.stages` 走，下面这张表只做兜底标签。
 */
export type StageKey = string;

export type StageState = GroupStage["state"];

export type StageRow = { key: StageKey; label: string; state: StageState };

/** 后端没给 label 时的兜底；认不出的 key 直接把 key 摊出来，也比整段消失好。 */
export const SECTION_LABEL: Record<string, string> = {
  idea: "想法",
  discuss: "讨论",
  proposal: "建设方案",
  review: "多方评价",
  requirement: "需求规格",
  confirm: "需求确认",
  design: "设计规格",
  decompose: "开发任务分解",
  orchestrate: "任务编排",
};

/** 段状态只往「更靠后」那头合：blocked 压过 done，done 压过 active。 */
export const STAGE_RANK: Record<StageState, number> = { pending: 0, active: 1, done: 2, blocked: 3 };

/**
 * 后端 stages → 步骤条行。
 *
 * `confirm` 是需求规格的门、不是独立产出，并进「需求规格」那一段（否则段落数对不上，
 * 用户会以为漏了一段）；其余 key 原样保留，后端加段前端自动出现。
 */
export function foldStages(stages: GroupStage[]): StageRow[] {
  const rows: StageRow[] = [];
  for (const stage of stages) {
    const key = String(stage.key);
    const state = (stage.state ?? "pending") as StageState;
    if (key === "confirm") {
      const target = rows.find((row) => row.key === "requirement");
      if (target) {
        if (STAGE_RANK[state] > STAGE_RANK[target.state]) target.state = state;
        continue;
      }
    }
    rows.push({ key, label: stage.label || SECTION_LABEL[key] || key, state });
  }
  return rows;
}

/** 不需要实质内容、点头就能过的确认点；共识选项要人挑，不代劳。 */
export const QUICK_KINDS = new Set(["roster", "clarify", "escalation"]);

/** 后端没给 stages（老快照 / 刚建）时退成五段空壳，页面不至于一片空白。 */
export function buildStageRows(stages: GroupStage[]): StageRow[] {
  const rows = foldStages(stages);
  if (rows.length) return rows;
  return ["idea", "discuss", "proposal", "review", "requirement"].map<StageRow>((key) => ({
    key,
    label: SECTION_LABEL[key],
    state: "pending",
  }));
}

/** 引擎当前在哪一段：只用于步骤条高亮与「默认摊开哪一段」。 */
export function resolveCurrentStage(
  stage: string | undefined,
  stageRows: StageRow[],
  proposalBody: string,
  requirementBody: string,
): StageKey {
  const key = String(stage ?? "idea");
  // 跑完的 run 直接把「交付」摊开：那一刻用户最想看的是最后交出了什么，
  // 而不是被回落到需求规格。
  if (key === "done") {
    const last = stageRows.filter((row) => row.state === "done").at(-1);
    return last?.key ?? "requirement";
  }
  if (key === "confirm") {
    if (requirementBody) return "requirement";
    if (proposalBody) return "review";
    return "discuss";
  }
  return key;
}
/** 有专门渲染器的段；其余段（后端新加的）走通用面板。 */
export const RENDERED_STAGES = new Set<StageKey>(["idea", "discuss", "proposal", "review", "requirement"]);

/** 通用面板也能拿到正文的段：段 key → 工件 kind。 */
export const STAGE_ARTIFACT: Record<string, string> = {
  design: "design",
  tasks: "task",
  delivery: "changelog",
};

/** 收起来的段没有待处理项时，用状态说明替掉「共 N 项待处理」，别留空。 */
export const STATE_NOTE: Record<StageState, string> = {
  pending: "还没走到 · 点这一行展开",
  active: "正在推进 · 点这一行展开",
  done: "已产出 · 点这一行展开",
  blocked: "受阻 · 点这一行展开",
};

/** 后端心跳里的调用类型 → 一句人话（会议室里"正在干什么"）。 */
export const CALL_LABEL: Record<string, string> = {
  agenda: "整理议题",
  brief: "交代背景",
  position: "陈述立场",
  stance: "表态",
  exchange: "回应质疑",
  restance: "修订立场",
  proposal: "起草方案",
  revise: "修订方案",
  points: "准备评审要点",
  review_points: "准备评审要点",
  review: "逐条评审",
  merge: "归并意见",
  respond: "回应评审",
  discuss: "讨论分歧",
  verdict: "出结论",
  report: "写结论",
  summary: "收束"
};

export type Thinking = {
  speaker: string;
  call: string;
  phase: string;
  round: number;
  elapsed_s: number;
  at: number;
};

export const GATE_VERB: Record<string, string> = {
  clarify: "回答澄清问题",
  roster: "确认参会名单",
  consensus: "从共识选项里挑一个",
  escalation: "接受现状或驳回返工",
  proposal: "通过建设方案",
  review: "看评价结论",
  requirement: "通过需求规格",
  confirm: "做需求确认",
};

/** 待办条左侧的短标签：英文 kind 直接摊出来没人看得懂。 */
export const GATE_KIND_LABEL: Record<string, string> = {
  clarify: "澄清",
  roster: "名单",
  consensus: "共识",
  escalation: "升级",
  proposal: "方案",
  review: "评价",
  requirement: "需求",
  confirm: "确认",
};

/* ---------- 小工具 ---------- */

export function statusLabel(status: string): string {
  return STATUS_LABEL[status] ?? status;
}

export function gateKind(gate: Gate | null | undefined): string {
  return (gate?.kind ?? "").toLowerCase();
}

/**
 * 该用哪张卡作答：门的 kind 决定卡片形态。
 *
 * 后端「失败转人工」的门修好之后会带 `kind="escalation"`；历史门 kind 为空，
 * 靠 `node_type === "MEETING"` 或 `meeting_id != null` 兜底成升级卡——
 * 否则会被当成工件型门画成「通过 / 带意见驳回」，语义是错的。
 */
export function gateCardKind(gate: Gate | null | undefined): string {
  const kind = gateKind(gate);
  if (kind) return kind;
  const nodeType = String(gate?.node_type ?? "").toUpperCase();
  if (nodeType === "MEETING" || gate?.meeting_id != null) return "escalation";
  return "";
}

/**
 * 门已经处理过（后端把「门已处理」改成 409）。
 *
 * 动态读 status 而不用 `instanceof ApiError`：这里在 shared 层，不引 api/client，
 * 免得 api → pages 的反向依赖与测试替身下的 identity 不匹配。
 */
export function isGateConflict(err: unknown): boolean {
  return typeof err === "object" && err !== null && (err as { status?: unknown }).status === 409;
}

/** 确认点的人话动词：页头徽标、停机条、待办条共用同一套说法。 */
export function gateVerb(gate: Gate | null | undefined): string {
  const kind = gateKind(gate);
  if (!kind) return "处理确认点";
  return GATE_VERB[kind] ?? "处理确认点";
}

/** 工件型门（kind 为空：proposal / review / requirement）的动作提示。 */
export function artifactVerb(gate: Gate): string {
  const kind = gateKind(gate);
  if (kind === "proposal") return "通过这份建设方案，或带意见驳回重做";
  if (kind === "review") return "看评价结论，通过或驳回给意见";
  if (kind === "requirement") return "通过需求规格，或带意见驳回重做";
  return "通过这份产出，或驳回给意见";
}

/** 页头徽标：说清在等什么，而不是只挂一个「等待人工」。 */
export function waitingBadge(gates: Gate[]): string {
  if (!gates.length) return "等你处理";
  const head = `等你${gateVerb(gates[0])}`;
  return gates.length > 1 ? `${head}等 ${gates.length} 项` : head;
}

/** 门落在哪一段：先看 kind，再看节点名。 */
export function gateSection(gate: Gate): StageKey {
  const kind = gateKind(gate);
  if (kind === "clarify" || kind === "roster" || kind === "consensus" || kind === "escalation") {
    return "discuss";
  }
  if (kind === "proposal") return "proposal";
  if (kind === "review") return "review";
  if (kind === "requirement" || kind === "confirm") return "requirement";
  const key = (gate.node_key ?? "").toLowerCase();
  if (key.includes("discuss") || key.includes("meet")) return "discuss";
  if (key.includes("proposal")) return "proposal";
  if (key.includes("review")) return "review";
  if (key.includes("require") || key.includes("confirm")) return "requirement";
  return "proposal";
}

export function errorText(err: unknown): string {
  if (err instanceof Error) return err.message;
  return String(err);
}

/** 花超了要直说，负的「剩余」看起来像 bug。 */
export function budgetLabel(spent: number, budget: number): string {
  if (!budget || budget <= 0) return `${tokens(spent)}（这条运行没记额度）`;
  if (spent > budget) return `${tokens(spent)} / ${tokens(budget)}（超 ${tokens(spent - budget)}）`;
  return `${tokens(spent)} / ${tokens(budget)}`;
}

/** 把正文按 Markdown 落成文件：需求规格的「下载」按钮用。 */
export function downloadMarkdown(filename: string, body: string): void {
  if (!body) return;
  const blob = new Blob([body], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

/** 面板淡入只加在当前这一段上：切回来不会重挂载，聊天草稿和滚动位置都还在。 */
export function sectionClass(shownKey: StageKey, key: StageKey): string {
  return `gp-sec${shownKey === key ? " is-shown" : ""}`;
}
