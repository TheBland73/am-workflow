import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { message } from "antd";
import { useLocation, useNavigate } from "react-router-dom";

import { api, subscribeRun } from "../api/client";
import type { Gate, GroupDetail, GroupStage, GroupTurn, MeetingIssue, StreamEvent } from "../api/types";
import type { RunStorage } from "../api/storage";
import { Btn, Chip, Empty, KV, PageHeader } from "../ui/mac/kit";
import { Icon } from "../ui/mac/icons";
import { ChatStream } from "../ui/mac/chat-stream";
import { GroupMonitor } from "../ui/mac/group-monitor";
import { Shell } from "../ui/mac/Shell";
import type { MonitorPoint } from "../ui/mac/group-monitor";
import { CheckpointCard } from "../ui/mac/checkpoint-card";
import { verdictLabel } from "../ui/mac/meeting-labels";
import { absTime, ideaTitle, tokens } from "../ui/mac/run-format";
import "../ui/mac/group.css";

/**
 * 组会详情页：一次组会 = 一次 run，页面把它摊成一条流水线。
 *
 *   想法 → 讨论（聊天室 + 监视盘）→ 建设方案 → 多方评价 → 需求规格 →（后端会继续加段）
 *
 * 分段是**模块化切换**而不是纵向堆五张卡：顶上步骤条 + 一次只摊当前这段（本地 state，
 * 地址仍是 /group/:id，不新增路由）。其余段在下方留标题行、步骤条上带状态点与待处理数，
 * 用户随时知道「内容收起来了，不是被删了」。
 *
 * 数据走两个接口：`GET /group-meetings/{run_id}`（聚合快照，负责流水线 / 收敛 /
 * 工件 / 门）与 `GET /group-meetings/{run_id}/turns?since_seq=`（增量发言）。
 * 实时靠两条腿：run 事件流（SSE，任意相关事件到就增量重取一次）
 * + 8000ms 兜底轮询（SSE 被代理吞掉时补漏），`document.hidden` 时都停手。
 */

const POLL_MS = 8000;

/** 目录占用写成好读的尺寸。 */
function bytesLabel(bytes: number): string {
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

const LIVE_STATUS = new Set(["pending", "running", "waiting_human"]);

/** 会改变页面观感的事件：收到任意一条就重取一次快照（其余 token 流不关心）。 */
const MEETING_EVENTS = new Set([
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
]);

/** 会议类事件不在 subscribeRun 的基础清单里，显式追加。 */
const MEETING_STREAM_TYPES = [
  "meeting_thinking",
  "meeting_started",
  "meeting_resumed",
  "meeting_finished",
  "meeting_phase",
  "meeting_turn_started",
  "meeting_turn_finished",
  "meeting_ledger_updated",
  "meeting_intervention_injected",
];

const STATUS_LABEL: Record<string, string> = {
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
type StageKey = string;

type StageState = GroupStage["state"];

type StageRow = { key: StageKey; label: string; state: StageState };

/** 后端没给 label 时的兜底；认不出的 key 直接把 key 摊出来，也比整段消失好。 */
const SECTION_LABEL: Record<string, string> = {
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
const STAGE_RANK: Record<StageState, number> = { pending: 0, active: 1, done: 2, blocked: 3 };

/**
 * 后端 stages → 步骤条行。
 *
 * `confirm` 是需求规格的门、不是独立产出，并进「需求规格」那一段（否则段落数对不上，
 * 用户会以为漏了一段）；其余 key 原样保留，后端加段前端自动出现。
 */
function foldStages(stages: GroupStage[]): StageRow[] {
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
const QUICK_KINDS = new Set(["roster", "clarify", "escalation"]);

/** 有专门渲染器的段；其余段（后端新加的）走通用面板。 */
const RENDERED_STAGES = new Set<StageKey>(["idea", "discuss", "proposal", "review", "requirement"]);

/** 通用面板也能拿到正文的段：段 key → 工件 kind。 */
const STAGE_ARTIFACT: Record<string, string> = {
  design: "design",
  tasks: "task",
  delivery: "changelog",
};

/** 收起来的段没有待处理项时，用状态说明替掉「共 N 项待处理」，别留空。 */
const STATE_NOTE: Record<StageState, string> = {
  pending: "还没走到 · 点这一行展开",
  active: "正在推进 · 点这一行展开",
  done: "已产出 · 点这一行展开",
  blocked: "受阻 · 点这一行展开",
};

/** 后端心跳里的调用类型 → 一句人话（会议室里"正在干什么"）。 */
const CALL_LABEL: Record<string, string> = {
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

type Thinking = {
  speaker: string;
  call: string;
  phase: string;
  round: number;
  elapsed_s: number;
  at: number;
};

const GATE_VERB: Record<string, string> = {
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
const GATE_KIND_LABEL: Record<string, string> = {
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

function statusLabel(status: string): string {
  return STATUS_LABEL[status] ?? status;
}

function gateKind(gate: Gate | null | undefined): string {
  return (gate?.kind ?? "").toLowerCase();
}

/** 确认点的人话动词：页头徽标、停机条、待办条共用同一套说法。 */
function gateVerb(gate: Gate | null | undefined): string {
  const kind = gateKind(gate);
  if (!kind) return "处理确认点";
  return GATE_VERB[kind] ?? "处理确认点";
}

/** 工件型门（kind 为空：proposal / review / requirement）的动作提示。 */
function artifactVerb(gate: Gate): string {
  const kind = gateKind(gate);
  if (kind === "proposal") return "通过这份建设方案，或带意见驳回重做";
  if (kind === "review") return "看评价结论，通过或驳回给意见";
  if (kind === "requirement") return "通过需求规格，或带意见驳回重做";
  return "通过这份产出，或驳回给意见";
}

/** 页头徽标：说清在等什么，而不是只挂一个「等待人工」。 */
function waitingBadge(gates: Gate[]): string {
  if (!gates.length) return "等你处理";
  const head = `等你${gateVerb(gates[0])}`;
  return gates.length > 1 ? `${head}等 ${gates.length} 项` : head;
}

/** 门落在哪一段：先看 kind，再看节点名。 */
function gateSection(gate: Gate): StageKey {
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

function errorText(err: unknown): string {
  if (err instanceof Error) return err.message;
  return String(err);
}

/** 花超了要直说，负的「剩余」看起来像 bug。 */
function budgetLabel(spent: number, budget: number): string {
  if (!budget || budget <= 0) return `${tokens(spent)}（这条运行没记额度）`;
  if (spent > budget) return `${tokens(spent)} / ${tokens(budget)}（超 ${tokens(spent - budget)}）`;
  return `${tokens(spent)} / ${tokens(budget)}`;
}

/* ---------- 极简 Markdown：标题 / 列表 / 代码块 / 引用 + 行内 code、粗体 ----------
 * 只服务方案与需求这两块长文，刻意不引第三方渲染器（少一个 sanitize 依赖）。 */

function inline(text: string, keyPrefix: string): ReactNode[] {
  const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g).filter((part) => part !== "");
  return parts.map((part, index) => {
    const key = `${keyPrefix}-${index}`;
    if (part.length > 1 && part.startsWith("`") && part.endsWith("`")) {
      return (
        <code key={key} className="gp-code-inline">
          {part.slice(1, -1)}
        </code>
      );
    }
    if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) {
      return <b key={key}>{part.slice(2, -2)}</b>;
    }
    return <span key={key}>{part}</span>;
  });
}

function Markdown({ text }: { text: string }) {
  const blocks = useMemo(() => {
    const out: ReactNode[] = [];
    const lines = (text ?? "").replace(/\r\n/g, "\n").split("\n");
    let paragraph: string[] = [];
    let list: { ordered: boolean; items: string[] } | null = null;

    const flushParagraph = () => {
      if (!paragraph.length) return;
      const body = paragraph.join(" ");
      out.push(
        <p key={`p-${out.length}`} className="gp-p">
          {inline(body, `p${out.length}`)}
        </p>,
      );
      paragraph = [];
    };
    const flushList = () => {
      if (!list) return;
      const Tag = list.ordered ? "ol" : "ul";
      out.push(
        <Tag key={`l-${out.length}`} className={list.ordered ? "gp-ol" : "gp-ul"}>
          {list.items.map((item, index) => (
            <li key={index}>{inline(item, `li${out.length}-${index}`)}</li>
          ))}
        </Tag>,
      );
      list = null;
    };
    const flushAll = () => {
      flushParagraph();
      flushList();
    };

    for (let index = 0; index < lines.length; index += 1) {
      const line = lines[index];
      const trimmed = line.trim();

      if (trimmed.startsWith("```")) {
        flushAll();
        const body: string[] = [];
        index += 1;
        while (index < lines.length && !lines[index].trim().startsWith("```")) {
          body.push(lines[index]);
          index += 1;
        }
        out.push(
          <pre key={`pre-${out.length}`} className="gp-pre">
            {body.join("\n")}
          </pre>,
        );
        continue;
      }

      if (!trimmed) {
        flushAll();
        continue;
      }

      const heading = /^(#{1,4})\s+(.*)$/.exec(trimmed);
      if (heading) {
        flushAll();
        out.push(
          <div key={`h-${out.length}`} className="gp-h">
            {inline(heading[2], `h${out.length}`)}
          </div>,
        );
        continue;
      }

      if (trimmed.startsWith("> ")) {
        flushAll();
        out.push(
          <div key={`q-${out.length}`} className="gp-quote">
            {inline(trimmed.slice(2), `q${out.length}`)}
          </div>,
        );
        continue;
      }

      /* 需求规格里的表格是正文的一部分，摊成管道符就没法看了 */
      if (trimmed.startsWith("|") && trimmed.endsWith("|") && trimmed.split("|").length > 3) {
        flushAll();
        const rows: string[][] = [];
        let cursor = index;
        while (cursor < lines.length) {
          const raw = lines[cursor].trim();
          if (!raw.startsWith("|") || !raw.endsWith("|")) break;
          const cells = raw.slice(1, -1).split("|").map((cell) => cell.trim());
          if (!cells.every((cell) => /^:?-{2,}:?$/.test(cell))) rows.push(cells);
          cursor += 1;
        }
        index = cursor - 1;
        const head = rows[0] ?? [];
        const bodyRows = rows.slice(1);
        out.push(
          <table key={`t-${out.length}`} className="gp-table">
            {head.length ? (
              <thead>
                <tr>
                  {head.map((cell, cellIndex) => (
                    <th key={cellIndex}>{inline(cell, `th${out.length}-${cellIndex}`)}</th>
                  ))}
                </tr>
              </thead>
            ) : null}
            <tbody>
              {bodyRows.map((row, rowIndex) => (
                <tr key={rowIndex}>
                  {row.map((cell, cellIndex) => (
                    <td key={cellIndex}>{inline(cell, `td${out.length}-${rowIndex}-${cellIndex}`)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>,
        );
        continue;
      }

      const bullet = /^[-*+]\s+(.*)$/.exec(trimmed);
      if (bullet) {
        flushParagraph();
        if (!list || list.ordered) {
          flushList();
          list = { ordered: false, items: [] };
        }
        list.items.push(bullet[1]);
        continue;
      }

      const ordered = /^\d+[.)]\s+(.*)$/.exec(trimmed);
      if (ordered) {
        flushParagraph();
        if (!list || !list.ordered) {
          flushList();
          list = { ordered: true, items: [] };
        }
        list.items.push(ordered[1]);
        continue;
      }

      flushList();
      paragraph.push(trimmed);
    }

    flushAll();
    return out;
  }, [text]);

  return <div className="gp-md">{blocks}</div>;
}

/* ---------- 工件型人工门：通过 / 驳回 ---------- */

function ArtifactGateCard({ gate, onDone }: { gate: Gate; onDone: () => void }) {
  const [feedback, setFeedback] = useState("");
  const [pending, setPending] = useState<"approve" | "reject" | null>(null);
  const [error, setError] = useState("");

  const decide = async (action: "approve" | "reject") => {
    setPending(action);
    setError("");
    try {
      await api.decideGate(gate.id, action, {
        feedback: feedback.trim(),
        // 驳回要回哪一段：优先用后端在门上回填的 reject_target
        target_node: action === "reject" ? gate.reject_target ?? undefined : undefined,
      });
      setFeedback("");
      setPending(null);
      onDone();
    } catch (err) {
      setError(errorText(err));
      setPending(null);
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

/* ---------- 页面 ---------- */

export default function GroupPage() {
  const location = useLocation();
  const navigate = useNavigate();

  // App.tsx 按 pathname 直接分发，不在 <Route> 里，useParams 拿不到参数。
  // 段不占地址：一次只摊一段，但地址仍是 /group/:id，切段走本地 state。
  const runId = useMemo(
    () => /^\/group\/([^/]+)(?:\/[a-z]+)?\/?$/.exec(location.pathname)?.[1] ?? "",
    [location.pathname],
  );

  const [detail, setDetail] = useState<GroupDetail | null>(null);
  const [turns, setTurns] = useState<GroupTurn[]>([]);
  const [proposalBody, setProposalBody] = useState("");
  const [requirementBody, setRequirementBody] = useState("");
  /** 设计 / 任务 / 交付这三段的正文，键是段 key。 */
  const [stageBodies, setStageBodies] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [thinking, setThinking] = useState<Thinking | null>(null);
  /** 用户手动点开的段；空串＝跟着引擎走。 */
  const [pickedStage, setPickedStage] = useState<StageKey>("");
  /** 这条 run 在磁盘上的落点（存储根 / run 目录 / records 文件）。 */
  const [store, setStore] = useState<RunStorage | null>(null);
  const [preview, setPreview] = useState<{ name: string; body: string } | null>(null);
  const [exporting, setExporting] = useState(false);
  const [handoffBusy, setHandoffBusy] = useState(false);
  const [messageApi, holder] = message.useMessage();

  /** 页面的滚动容器是 .gp-page 自己（不是 window），切段要它回到顶部。 */
  const pageRef = useRef<HTMLDivElement | null>(null);
  const seqRef = useRef(0);
  const loadingRef = useRef(false);
  const queuedRef = useRef(false);
  const loadRef = useRef<(reset?: boolean) => void>(() => {});
  const lastGateRef = useRef("");

  const mergeTurns = useCallback((incoming: GroupTurn[]) => {
    if (!incoming.length) return;
    setTurns((prev) => {
      const seen = new Map<number, GroupTurn>();
      for (const turn of prev) seen.set(turn.id, turn);
      for (const turn of incoming) seen.set(turn.id, turn);
      return Array.from(seen.values()).sort((a, b) => a.seq - b.seq);
    });
  }, []);

  const load = useCallback(
    async (reset = false) => {
      if (!runId) return;
      if (loadingRef.current) {
        queuedRef.current = true;
        return;
      }
      loadingRef.current = true;
      try {
        const snapshot = await api.groupDetail(runId);
        setDetail(snapshot);
        setError("");
        if (reset) {
          seqRef.current = 0;
          setTurns([]);
        }
        const collected: GroupTurn[] = [];
        // 一次最多翻 12 页（2400 条），够覆盖一场组会
        for (let page = 0; page < 12; page += 1) {
          const batch = await api.groupTurns(runId, seqRef.current, 200);
          collected.push(...batch.items);
          if (batch.items.length) {
            // 游标在 setState 之外推进：下一次轮询抢在渲染之前也不会重复拉
            seqRef.current = batch.items.reduce(
              (max, turn) => Math.max(max, turn.seq),
              seqRef.current,
            );
          }
          if (batch.items.length < 200) break;
        }
        mergeTurns(collected);
      } catch (err) {
        setError(errorText(err));
      } finally {
        setLoading(false);
        loadingRef.current = false;
        if (queuedRef.current) {
          queuedRef.current = false;
          window.setTimeout(() => loadRef.current(false), 80);
        }
      }
    },
    [runId, mergeTurns],
  );

  loadRef.current = (reset = false) => void load(reset);

  /* 首屏进入 / 切换 run：清空增量游标后整份重取 */
  useEffect(() => {
    setLoading(true);
    void load(true);
  }, [load]);

  /* 这条 run 在磁盘上的落点：进入页面取一次，发言增加时刷新（记录是边聊边写的） */
  useEffect(() => {
    let alive = true;
    void api
      .groupStorage(runId)
      .then((next) => alive && setStore(next))
      .catch(() => alive && setStore(null));
    return () => {
      alive = false;
    };
  }, [runId, turns.length]);

  const exportRecords = async () => {
    setExporting(true);
    try {
      const next = await api.exportRecords(runId);
      setStore(next);
      setPreview(null);
      messageApi.success("组会记录已写到 records/");
    } catch (exc) {
      messageApi.error((exc as Error).message || "导出失败");
    } finally {
      setExporting(false);
    }
  };

  const openRecord = async (name: string) => {
    try {
      const file = await api.readRecord(runId, name);
      setPreview({ name: file.name, body: file.content });
    } catch (exc) {
      messageApi.error((exc as Error).message || "读不到这个文件");
    }
  };

  /** 任务图已经落地、可以交给编排器了；已经交接过的 run 也留着入口去打开编排图。 */
  const taskgraphStage = (detail?.stages ?? []).find((row) => row.key === "taskgraph");
  const planId = detail?.run.plan_id ?? "";
  const canHandoff = Boolean(detail) && (Boolean(planId) || taskgraphStage?.state === "done");

  const handoff = async () => {
    setHandoffBusy(true);
    try {
      const res = await api.groupPlan(runId);
      if (!res.compiled) throw new Error(res.error || "编排图没编译出来");
      messageApi.success(
        `已生成编排图：${res.nodes ?? 0} 个节点 / ${res.edges ?? 0} 条连线（任务 ${res.task_count} 条）`,
      );
      await load(true);
      window.setTimeout(() => navigate(`/plans/${res.plan_id}`), 500);
    } catch (exc) {
      messageApi.error((exc as Error).message || "交接失败");
    } finally {
      setHandoffBusy(false);
    }
  };

  const status = detail?.run.status ?? "pending";
  const live = LIVE_STATUS.has(status);
  /** 挂在确认点上：run 状态还是 live，但组会其实停着。 */
  const halted = status === "waiting_human" || status === "waiting_rework";
  /** 详情到手之前不建流：此时 status 还是占位 pending。 */
  const ready = detail !== null;

  /* 实时主路径：run 事件流，相关事件到就增量拉一次 */
  useEffect(() => {
    if (!runId || !ready || !live || halted) return undefined;
    const stop = subscribeRun(
      runId,
      (event: StreamEvent) => {
        if (event.type === "meeting_thinking") {
          // 心跳只更新状态条，不触发重拉：每 2 秒一次，重拉会把接口打满
          const data = (event.payload ?? {}) as Record<string, unknown>;
          setThinking({
            speaker: String(data.speaker ?? "组员"),
            call: String(data.call ?? ""),
            phase: String(data.phase ?? ""),
            round: Number(data.round ?? 0),
            elapsed_s: Number(data.elapsed_s ?? 0),
            at: Date.now(),
          });
          return;
        }
        if (event.type === "meeting_turn_started" || event.type === "meeting_turn_finished"
          || event.type === "meeting_finished") {
          setThinking(null);
        }
        if (!MEETING_EVENTS.has(event.type)) return;
        if (document.hidden) {
          queuedRef.current = true;
          return;
        }
        loadRef.current(false);
      },
      seqRef.current,
      MEETING_STREAM_TYPES,
    );
    return stop;
  }, [runId, ready, live, halted]);

  /* 心跳断流 6 秒就撤掉状态条：模型已经返回或调用已经断了，别让人盯着假的"正在思考" */
  useEffect(() => {
    if (!thinking) return undefined;
    const timer = window.setTimeout(() => setThinking(null), 6000);
    return () => window.clearTimeout(timer);
  }, [thinking]);

  /* 兜底轮询：SSE 不可用时补漏；页面切到后台就停手 */
  useEffect(() => {
    if (!runId || !ready || !live || halted) return undefined;
    const timer = window.setInterval(() => {
      if (document.hidden) return;
      loadRef.current(false);
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [runId, ready, live, halted]);

  const proposalArtifact = detail?.artifacts.find((item) => item.kind === "proposal") ?? null;
  const requirementArtifact = detail?.artifacts.find((item) => item.kind === "requirement") ?? null;

  /* 方案正文走工件口径，updated_at 变化重取 */
  useEffect(() => {
    if (!runId || !proposalArtifact) return;
    let alive = true;
    api
      .getArtifact(runId, "proposal")
      .then((res) => {
        if (alive) setProposalBody(res.body ?? "");
      })
      .catch(() => {
        if (alive) setProposalBody("");
      });
    return () => {
      alive = false;
    };
  }, [runId, proposalArtifact?.updated_at, proposalArtifact]);

  /* 需求正文：聚合接口给 null 时用工件兜底 */
  useEffect(() => {
    const inline = (detail?.requirement?.content ?? "").trim();
    if (inline) {
      setRequirementBody(inline);
      return;
    }
    if (!runId || !requirementArtifact) return;
    let alive = true;
    api
      .getArtifact(runId, "requirement")
      .then((res) => {
        if (alive) setRequirementBody(res.body ?? "");
      })
      .catch(() => {
        if (alive) setRequirementBody("");
      });
    return () => {
      alive = false;
    };
  }, [runId, detail?.requirement?.content, requirementArtifact]);

  /* 设计 / 任务 / 交付这几段也各有工件，取出来按 Markdown 摊开 */
  const stageArtifactAt = useMemo(() => {
    const map: Record<string, string | undefined> = {};
    for (const [stage, kind] of Object.entries(STAGE_ARTIFACT)) {
      map[stage] = detail?.artifacts.find((item) => item.kind === kind)?.updated_at;
    }
    return map;
  }, [detail?.artifacts]);

  useEffect(() => {
    if (!runId) return;
    let alive = true;
    const wanted = Object.entries(STAGE_ARTIFACT).filter(([stage]) => stageArtifactAt[stage]);
    if (!wanted.length) {
      setStageBodies({});
      return;
    }
    void Promise.all(
      wanted.map(async ([stage, kind]) => {
        try {
          const res = await api.getArtifact(runId, kind);
          return [stage, res.body ?? ""] as const;
        } catch {
          return [stage, ""] as const;
        }
      }),
    ).then((rows) => {
      if (alive) setStageBodies(Object.fromEntries(rows));
    });
    return () => {
      alive = false;
    };
  }, [runId, stageArtifactAt]);

  const participantList = useMemo(
    () => (detail?.meeting?.participants ?? []).filter((item) => item.status !== "removed"),
    [detail?.meeting?.participants],
  );
  const participants = participantList.length;

  const memberNames = useMemo(
    () => participantList.map((item) => item.display_name),
    [participantList],
  );

  const issues = detail?.meeting?.issues ?? [];

  /**
   * 待处理确认点 = `detail.gates` ∪ `detail.meeting.checkpoints`，按 id 去重。
   * 合并时会议侧的条目（带 payload / kind）优先，工件型门仍来自 gates。
   */
  const openGates = useMemo(() => {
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
  }, [detail?.gates, detail?.meeting?.checkpoints]);

  /* 新来一项待办时递一句提示，避免用户在下拉着看消息时错过 */
  useEffect(() => {
    const signature = openGates.map((gate) => gate.id).join(",");
    if (signature && signature !== lastGateRef.current && lastGateRef.current) {
      messageApi.info(`来了新确认点：${gateVerb(openGates[0])}`);
    }
    lastGateRef.current = signature;
  }, [openGates, messageApi]);

  const openPoints = useMemo<MonitorPoint[]>(
    () =>
      (detail?.meeting?.decision_points ?? [])
        .filter((point) => point.status !== "closed" && point.status !== "superseded")
        .map((point) => ({ id: point.id, title: point.title })),
    [detail?.meeting?.decision_points],
  );

  /* ---------- 分段：数据驱动 + 本地切换 ---------- */

  /* 换一场组会：回到「跟引擎走」，别把上一场点开的分段带过来 */
  useEffect(() => {
    setPickedStage("");
  }, [runId]);

  /** 后端没给 stages（老快照 / 刚建）时退成五段空壳，页面不至于一片空白。 */
  const stageRows = useMemo(() => {
    const rows = foldStages(detail?.stages ?? []);
    if (rows.length) return rows;
    return ["idea", "discuss", "proposal", "review", "requirement"].map<StageRow>((key) => ({
      key,
      label: SECTION_LABEL[key],
      state: "pending",
    }));
  }, [detail?.stages]);

  /** 引擎当前在哪一段：只用于步骤条高亮与「默认摊开哪一段」。 */
  const currentStage: StageKey = useMemo(() => {
    const key = String(detail?.stage ?? "idea");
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
  }, [detail?.stage, proposalBody, requirementBody, stageRows]);

  /** 点过步骤条就听用户的；没点过就跟着引擎走（后端加段也自动生效）。 */
  const shownKey = useMemo(() => {
    if (pickedStage && stageRows.some((row) => row.key === pickedStage)) return pickedStage;
    return stageRows.find((row) => row.key === currentStage)?.key ?? stageRows[0]?.key ?? currentStage;
  }, [pickedStage, stageRows, currentStage]);

  const shownIndex = stageRows.findIndex((row) => row.key === shownKey);
  const shownPos = shownIndex >= 0 ? shownIndex + 1 : 1;
  const prevRow = shownIndex > 0 ? stageRows[shownIndex - 1] : null;
  const nextRow =
    shownIndex >= 0 && shownIndex < stageRows.length - 1 ? stageRows[shownIndex + 1] : null;
  const labelOf = (key: StageKey) =>
    stageRows.find((row) => row.key === key)?.label ?? SECTION_LABEL[key] ?? key;
  /** 面板淡入只加在当前这一段上：切回来不会重挂载，聊天草稿和滚动位置都还在。 */
  const sectionClass = (key: StageKey) => `gp-sec${shownKey === key ? " is-shown" : ""}`;

  /** 切段：换面板 + 回到顶部。停在上一次的滚动位置会让人以为页面跳飞了。 */
  const selectStage = useCallback((key: StageKey) => {
    setPickedStage(key);
    const node = pageRef.current;
    if (node) node.scrollTo({ top: 0, behavior: "auto" });
    else window.scrollTo({ top: 0 });
  }, []);

  const gatesIn = (key: StageKey) => openGates.filter((gate) => gateSection(gate) === key);

  const act = async (work: () => Promise<unknown>, done?: string) => {
    setBusy(true);
    try {
      await work();
      if (done) messageApi.success(done);
      await load(false);
    } catch (err) {
      messageApi.error(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const quickGates = openGates.filter((gate) => QUICK_KINDS.has(gateKind(gate)));

  const quickConfirm = async () => {
    if (!quickGates.length) return;
    setBusy(true);
    try {
      for (const gate of quickGates) {
        await api.decideGate(gate.id, "approve", { feedback: "", data: {} });
      }
      messageApi.success(`已确认 ${quickGates.length} 项，组会继续往下走`);
      await load(false);
    } catch (err) {
      messageApi.error(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const removeGroup = async () => {
    const ok = window.confirm(
      "删除这场组会？\n\n会议记录、发言、确认点与产出工件都会一起删掉；由它生成的计划会保留。",
    );
    if (!ok) return;
    setBusy(true);
    try {
      await api.deleteGroupMeeting(runId);
      navigate("/group");
    } catch (err) {
      messageApi.error(errorText(err));
      setBusy(false);
    }
  };

  const meetingId = detail?.meeting?.meeting.id ?? detail?.meetings?.[0]?.id ?? null;

  const intervene = async (text: string) => {
    if (!meetingId) throw new Error("组会还没开场，暂时不能插话");
    await api.intervene(runId, meetingId, text);
  };

  const continueMeeting = () =>
    act(async () => {
      if (!meetingId) throw new Error("组会还没开场");
      await api.intervene(runId, meetingId, "请主持人继续推进组会");
    }, "已请主持人继续");

  const patchIssue = (issue: MeetingIssue, accepted: boolean) =>
    act(async () => {
      if (!meetingId) throw new Error("组会还没开场");
      await api.patchIssue(runId, meetingId, issue.id, accepted);
    }, accepted ? "已采纳这条意见" : "已驳回这条意见");

  const copyRequirement = async () => {
    const body = requirementBody.trim();
    if (!body) return;
    try {
      await navigator.clipboard.writeText(body);
      messageApi.success("需求规格已复制");
    } catch (err) {
      messageApi.error(errorText(err));
    }
  };

  const downloadRequirement = () => {
    const body = requirementBody.trim();
    if (!body) return;
    const blob = new Blob([body], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `requirement-${runId.slice(0, 6)}.md`;
    link.click();
    URL.revokeObjectURL(url);
  };

  const waitReason = (key: StageKey): string => {
    if (!detail) return "正在读取组会…";
    const stage = detail.stages.find((item) => String(item.key) === key);
    if (detail.run.status === "failed") return "组会失败，这一段没有产出。";
    if (detail.run.status === "stopped") return "组会已停止，这一段没有产出。";
    if (stage?.state === "blocked") return `「${stage.label}」受阻，先处理上方的确认点。`;
    if (stage?.state === "active") return `「${stage.label}」正在进行，落稿后会出现在这里。`;
    if (stage?.state === "pending") return `还没走到「${stage.label}」：等前一段确认后再落稿。`;
    return "产物还在生成，稍后自动刷新。";
  };

  /**
   * 确认点按类型分流：clarify / roster / consensus / escalation 走作答卡；
   * 其余（工件型：kind 为空，proposal / review / requirement）走通过-驳回卡。
   */
  const renderGates = (key: StageKey) => {
    const list = gatesIn(key);
    if (!list.length) return null;
    return (
      <div className="gp-gates">
        {list.map((gate) =>
          gateKind(gate) ? (
            <CheckpointCard
              key={gate.id}
              gate={gate}
              onDone={() => void load(false)}
              onEditRoster={() => navigate(`/runs/${runId}`)}
            />
          ) : (
            <ArtifactGateCard key={gate.id} gate={gate} onDone={() => void load(false)} />
          ),
        )}
      </div>
    );
  };

  const reviewGate = detail?.gates.find((gate) => gateSection(gate) === "review") ?? null;
  const reviewDecision = (reviewGate?.decision ?? {}) as Record<string, unknown>;
  const reviewVerdict = String(
    reviewDecision.verdict ?? reviewDecision.result ?? reviewDecision.status ?? "",
  ).trim();

  const chatTurns = turns.map((turn) => ({
    id: turn.id,
    seq: turn.seq,
    round: turn.round,
    phase: turn.phase,
    kind: turn.kind,
    speaker: turn.speaker,
    content: turn.content,
    created_at: turn.created_at,
  }));

  if (!runId) {
    return (
      <Shell>
        <div className="gp-page">
          {holder}
          <PageHeader eyebrow="组会" title="组会" sub="地址里没有可直接使用的组会编号" />
          <Empty icon="alert" title="找不到这次组会" hint="回到组会列表，重开一条记录。" />
        </div>
      </Shell>
    );
  }

  /** 当前段在跑吗：stages 里对应项是 active，就说明引擎正在这一段干活。 */
  const stageActive = stageRows.some((row) => row.key === currentStage && row.state === "active");

  const title = detail ? ideaTitle(detail.run.idea) : "组会";
  const stageLabel = labelOf("discuss");

  return (
    <Shell>
      <div className="gp-page" ref={pageRef}>
      {holder}
      <PageHeader
        eyebrow="组会"
        title={title}
        facts={
          <>
            <Chip tone={detail?.run.status === "failed" ? "bad" : halted ? "warn" : live ? "on" : "ok"}>
              {openGates.length ? waitingBadge(openGates) : statusLabel(status)}
            </Chip>
            <span className="mc-faint">第 {detail?.convergence.round ?? 0} 轮</span>
            <span className="mc-faint">{participants} 位组员</span>
            {openGates.length ? <Chip tone="warn">{openGates.length} 个确认点待处理</Chip> : null}
          </>
        }
        sub={
          detail
            ? `创建于 ${absTime(detail.run.created_at)} · ${turns.length} 条发言 · ${tokens(detail.run.spent_tokens)} tokens`
            : "正在读取组会…"
        }
        right={
          <>
            <Btn onClick={() => navigate("/group")}>
              <Icon name="back" size={13} /> 返回列表
            </Btn>
            <Btn onClick={() => void load(true)} disabled={busy}>
              <Icon name="refresh" size={13} /> 刷新
            </Btn>
            <Btn danger onClick={() => void removeGroup()} disabled={busy}>
              <Icon name="trash" size={13} /> 删除
            </Btn>
          </>
        }
      />

      {error ? <div className="gp-error">{error}</div> : null}

      {!detail && loading ? (
        <Empty icon="clock" title="读取组会中…" hint="首次加载会顺带把已发生的发言全部取回。" />
      ) : null}

      {detail ? (
        <>
          {/* 步骤条：按 detail.stages 数据驱动，后端加段这里自动多一格 */}
          <nav className="gp-steps" aria-label="组会分段">
            {stageRows.map((row) => {
              const waiting = gatesIn(row.key).length;
              const isShown = row.key === shownKey;
              return (
                <button
                  key={row.key}
                  type="button"
                  className={`gp-step is-${row.state}${isShown ? " is-active" : ""}`}
                  onClick={() => selectStage(row.key)}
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

          {/* 这一段正在发生什么：心跳优先，其次看引擎给的段落状态 */}
          {thinking ? (
            <div className="gp-think">
              <span className="gp-think-flow" aria-hidden="true">
                <i />
                <i />
                <i />
              </span>
              <span>
                <b>{thinking.speaker}</b> 正在{CALL_LABEL[thinking.call] ?? "思考"}
                {thinking.round ? ` · 第 ${thinking.round} 轮` : ""} · 已 {Math.max(1, Math.round(thinking.elapsed_s))} 秒
              </span>
              <span className="gp-think-hint">模型在算，这期间不产生新发言</span>
            </div>
          ) : stageActive && !halted ? (
            <div className="gp-think">
              <span className="gp-think-flow" aria-hidden="true">
                <i />
                <i />
                <i />
              </span>
              <span>引擎正在推进「{labelOf(currentStage)}」这一段</span>
              <span className="gp-think-hint">没有心跳时说明在排队或准备上下文</span>
            </div>
          ) : null}

          {openGates.length ? (
            <div className="gp-todo">
              <div className="gp-todo-head">
                <b>待你处理 {openGates.length} 项</b>
                <span className="gp-todo-hint">
                  组会停在这些确认点前；点一项切到那一段，确认后自动继续。
                </span>
                {quickGates.length ? (
                  <Btn primary onClick={() => void quickConfirm()} disabled={busy}>
                    <Icon name="check" size={13} /> 把能直接确认的 {quickGates.length} 项过掉
                  </Btn>
                ) : null}
              </div>
              <div className="gp-todo-items">
                {openGates.map((gate) => (
                  <button
                    key={gate.id}
                    type="button"
                    className="gp-todo-item"
                    onClick={() => selectStage(gateSection(gate))}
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
          ) : null}

          {/* 1. 想法与材料 */}
          <section
            className={sectionClass("idea")}
            id="gp-sec-idea"
            hidden={shownKey !== "idea"}
          >
            <div className="gp-sec-head">
              <span className="gp-sec-title">{labelOf("idea")}</span>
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

          {/* 2. 讨论 */}
          <section
            className={sectionClass("discuss")}
            id="gp-sec-discuss"
            hidden={shownKey !== "discuss"}
          >
            <div className="gp-sec-head">
              <span className="gp-sec-title">{labelOf("discuss")}</span>
              <span className="gp-sec-note">
                {detail.meeting
                  ? `${participants} 位组员 · ${turns.length} 条发言 · ${openPoints.length} 个未决点`
                  : "组会还没开场"}
              </span>
            </div>
            {detail.meeting ? (
              <div className="gp-room">
                <ChatStream
                  turns={chatTurns}
                  pending={live && !halted}
                  live={live && !halted}
                  title="讨论室"
                  subtitle={`第 ${detail.convergence.round || 1} 轮 · 上限 ${detail.convergence.max_rounds || "—"} 轮`}
                  members={memberNames}
                  placeholder="插一句话给组员（会落进会议记录）"
                  emptyText="主持人已就位，等第一条发言。"
                  composerLocked={halted}
                  composerLockedHint="先处理上面的确认点；插话会在恢复后生效。"
                  showComposer
                  onIntervene={intervene}
                  composerExtra={
                    <Btn onClick={() => void continueMeeting()} disabled={busy || halted}>
                      <Icon name="play" size={12} /> 让主持人继续
                    </Btn>
                  }
                />
                <GroupMonitor
                  convergence={detail.convergence}
                  turns={turns}
                  members={participantList}
                  spentTokens={detail.run.spent_tokens}
                  budgetTokens={detail.run.budget_tokens}
                  live={live && !halted}
                  stageLabel={stageLabel}
                  openPoints={openPoints}
                />
              </div>
            ) : (
              <div className="gp-empty">
                <span className="gp-empty-mark">
                  <Icon name="meetings" size={16} />
                </span>
                <b>组会还没开场</b>
                <span>想法提交后，主持人会召集组员开会；这段会变成逐条发言的讨论室。</span>
              </div>
            )}

            {halted && detail.meeting ? (
              <div className="gp-halt">
                <Icon name="alert" size={14} />
                <span>
                  组会停在「{openGates[0]?.title || gateVerb(openGates[0])}」这个确认点上
                  {openGates.length > 1 ? `（共 ${openGates.length} 项待处理）` : ""}，处理完自动继续。
                </span>
                <Btn
                  primary
                  onClick={() => selectStage(openGates[0] ? gateSection(openGates[0]) : "discuss")}
                  disabled={!openGates.length}
                >
                  去处理
                </Btn>
              </div>
            ) : null}

            {renderGates("discuss")}
          </section>

          {/* 3. 建设方案 */}
          <section
            className={sectionClass("proposal")}
            id="gp-sec-proposal"
            hidden={shownKey !== "proposal"}
          >
            <div className="gp-sec-head">
              <span className="gp-sec-title">{labelOf("proposal")}</span>
              <span className="gp-sec-note">
                {proposalBody ? `方案已落稿 · ${proposalBody.length} 字` : "方案还没落稿"}
              </span>
            </div>
            {proposalBody ? (
              <Markdown text={proposalBody} />
            ) : (
              <Empty icon="layers" title="建设方案还没生成" hint={waitReason("proposal")} />
            )}
            {renderGates("proposal")}
          </section>

          {/* 4. 多方评价 */}
          <section
            className={sectionClass("review")}
            id="gp-sec-review"
            hidden={shownKey !== "review"}
          >
            <div className="gp-sec-head">
              <span className="gp-sec-title">{labelOf("review")}</span>
              <span className="gp-sec-note">
                {reviewVerdict
                  ? verdictLabel(reviewVerdict)
                  : issues.length
                    ? `${issues.length} 条意见`
                    : "还没开始评审"}
              </span>
            </div>
            {issues.length ? (
              <IssueLedger issues={issues} onPatch={patchIssue} />
            ) : (
              <Empty icon="eye" title="多方评价还没开始" hint={waitReason("review")} />
            )}
            {renderGates("review")}
          </section>

          {/* 5. 需求规格 */}
          <section
            className={sectionClass("requirement")}
            id="gp-sec-requirement"
            hidden={shownKey !== "requirement"}
          >
            <div className="gp-sec-head">
              <span className="gp-sec-title">{labelOf("requirement")}</span>
              <div className="gp-sec-actions">
                <Btn onClick={() => void copyRequirement()} disabled={!requirementBody}>
                  <Icon name="copy" size={13} /> 复制
                </Btn>
                <Btn onClick={downloadRequirement} disabled={!requirementBody}>
                  <Icon name="download" size={13} /> 下载
                </Btn>
              </div>
            </div>
            {requirementBody ? (
              <Markdown text={requirementBody} />
            ) : (
              <Empty icon="file" title="需求规格还没生成" hint={waitReason("requirement")} />
            )}
            {renderGates("requirement")}
          </section>

          {/* 后端新加的段（设计规格 / 任务分解 / 任务编排…）：认得出的用后端 label，
              认不得的也不吞掉——一律给一块独立面板，没产出就说没产出。 */}
          {stageRows
            .filter((row) => !RENDERED_STAGES.has(row.key))
            .map((row) => {
              const body = (stageBodies[row.key] ?? "").trim();
              return (
                <section
                  key={row.key}
                  className={sectionClass(row.key)}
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
                      <span>{waitReason(row.key)}</span>
                    </div>
                  )}
                  {renderGates(row.key)}
                </section>
              );
            })}

          {/* 一次只画一段：靠这两颗按钮和上方步骤条走路 */}
          <div className="gp-pager">
            <button
              type="button"
              className="gp-pager-btn"
              onClick={() => prevRow && selectStage(prevRow.key)}
              disabled={!prevRow}
            >
              ← 上一条{prevRow ? `：${prevRow.label}` : ""}
            </button>
            <span className="gp-pager-pos">
              第 {shownPos} / {stageRows.length} 段
              {openGates.length ? ` · ${openGates.length} 项待处理` : ""}
            </span>
            <button
              type="button"
              className="gp-pager-btn"
              onClick={() => nextRow && selectStage(nextRow.key)}
              disabled={!nextRow}
            >
              {nextRow ? `${nextRow.label}：` : ""}下一条 →
            </button>
          </div>

          {/* 其余段只留一行标题：内容收起来了，不是被删了 */}
          <div className="gp-others">
            <div className="gp-others-head">
              另外 {Math.max(0, stageRows.length - 1)} 段（点这里或上方步骤条查看）
            </div>
            {stageRows
              .filter((row) => row.key !== shownKey)
              .map((row) => {
                const waiting = gatesIn(row.key).length;
                return (
                  <button
                    key={row.key}
                    type="button"
                    className={`gp-other is-${row.state}`}
                    onClick={() => selectStage(row.key)}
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

          {/* 任务图 → 编排图：把设计规格与任务拆解编译成可执行节点图 */}
          {canHandoff ? (
            <section className="gp-sec gp-handoff">
              <div className="gp-sec-head">
                <div>
                  <h2 className="gp-sec-title">交给编排</h2>
                  <p className="gp-sec-note">
                    {planId
                      ? "已经编译成节点图，打开就能继续编辑、提交执行。"
                      : "任务图已就绪：把它编译成可视化节点图，下一步就能逐节点执行。"}
                  </p>
                </div>
                <div className="gp-sec-actions">
                  {planId ? (
                    <>
                      <Btn primary onClick={() => navigate(`/plans/${planId}`)}>
                        打开编排图
                      </Btn>
                      <Btn onClick={() => void handoff()} disabled={handoffBusy}>
                        {handoffBusy ? "编译中…" : "重新编译"}
                      </Btn>
                    </>
                  ) : (
                    <Btn primary onClick={() => void handoff()} disabled={handoffBusy}>
                      {handoffBusy ? "生成中…" : "生成编排图"}
                    </Btn>
                  )}
                </div>
              </div>
              <div className="gp-store">
                <div className="gp-store-path">
                  <Icon name="layers" size={13} />
                  <code>{planId ? `plan ${planId}` : "还没有生成编排图"}</code>
                </div>
                <div className="gp-store-empty">
                  {planId
                    ? "编排图里的节点来自这份任务图：每条任务一行，编译后自动补上开始 / 汇合 / 校验 / 交付。"
                    : "生成后会自动跳到编排画布，标题就是这次的想法。"}
                </div>
              </div>
            </section>
          ) : null}

          {/* 这条 run 的落点：目录、records 文件、一键导出 */}
          <section className="gp-sec gp-store-card">
            <div className="gp-sec-head">
              <div>
                <h2 className="gp-sec-title">存储与记录</h2>
                <p className="gp-sec-note">
                  {store
                    ? `${store.records.length} 个记录文件 · 工件 ${store.artifacts.length} 个 · 共 ${bytesLabel(store.bytes)}`
                    : "读取中…"}
                </p>
              </div>
              <div className="gp-sec-actions">
                <Btn onClick={() => void exportRecords()} disabled={exporting}>
                  {exporting ? "导出中…" : "导出记录"}
                </Btn>
                <Btn onClick={() => void api.revealPath(store?.dir).catch(() => undefined)}>
                  <Icon name="open" size={13} />
                  打开目录
                </Btn>
              </div>
            </div>
            <div className="gp-store">
              <div className="gp-store-path">
                <Icon name="file" size={13} />
                <code>{store?.dir ?? "—"}</code>
              </div>
              {store && store.records.length ? (
                <div className="gp-store-files">
                  {store.records.map((item) => (
                    <button
                      key={item.name}
                      type="button"
                      className={`gp-store-file${preview?.name === item.name ? " is-open" : ""}`}
                      onClick={() => void openRecord(item.name)}
                    >
                      {item.name}
                      <span>{bytesLabel(item.bytes)}</span>
                    </button>
                  ))}
                </div>
              ) : (
                <div className="gp-store-empty">
                  还没有记录文件。点「导出记录」把这场组会的发言和门账本写进 records/。
                </div>
              )}
              {preview ? (
                <>
                  <div className="gp-store-path">
                    <b>{preview.name}</b>
                    <button type="button" className="st-link" onClick={() => setPreview(null)}>
                      收起
                    </button>
                  </div>
                  <pre className="gp-record">{preview.body}</pre>
                </>
              ) : null}
            </div>
          </section>

          <div className="gp-meta">
            <KV k="收敛度" v={`${detail.convergence.agreed} / ${detail.convergence.total}`} />
            <KV k="轮次" v={`${detail.convergence.round} / ${detail.convergence.max_rounds || "—"}`} />
            <KV k="协议" v={detail.convergence.protocol || "—"} />
          </div>
        </>
      ) : null}
      </div>
    </Shell>
  );
}
