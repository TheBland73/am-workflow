import {
  useCallback, useEffect, useMemo, useRef, useState,
  type KeyboardEvent as ReactKeyboardEvent, type ReactNode,
} from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { api, subscribePlan } from "../api/client";
import type {
  PlanActivityItem,
  PlanEdgeKind,
  PlanEdges,
  PlanNodes,
  PlanPhase,
  PlanSnapshot,
  PlanSnapshotTask,
  PlanStatus,
  PlanTask,
  PlanTaskVersion,
  PlanTaskVersionDetail,
  PlanValidationError,
  TaskEffort,
  TaskPriority,
  TaskRole,
  TeamAssignment,
} from "../api/types";
import { Shell } from "../ui/mac/Shell";
import { useCrumbs } from "../ui/mac/crumbs";
import {
  Bar, Btn, Chip, Divider, Dot, Empty, IconButton, KV, PageHeader, Section, Seg, Tabs,
} from "../ui/mac/kit";
import { Icon } from "../ui/mac/icons";
import {
  absTime,
  relTime,
  nodeStatusTone,
  phaseLabel,
  statusTone,
  STATUS_LABEL as RUN_STATUS_LABEL,
  type Tone,
} from "../ui/mac/run-format";
import {
  EDGE_KINDS,
  EDGE_LOOK,
  PlanCanvas,
  type CanvasEdge,
  type CanvasNode,
  type NodeEditPatch,
  type Point,
} from "../ui/mac/graph/plan-canvas";
import { FAMILY_ORDER, FAMILY_STYLE, nodeFamily, type NodeFamily } from "../ui/mac/graph/node-visual";
import {
  stageEdges as buildStageEdges,
  stageKeyOf,
  stageNodes as buildStageNodes,
  type MemberTone,
  type StageCell,
} from "../ui/mac/graph/stage-view";
import { TaskMark } from "../ui/mac/plan-mark";
import { RolePanel } from "../ui/mac/role-panel";
import { NodeTypePicker } from "../ui/mac/node-type-picker";
import { SnapshotPicker } from "../ui/mac/snapshot-picker";
import { PlanTeamPanel } from "../ui/mac/team/plan-team-panel";
import { RunNodeInspector } from "../ui/mac/run-node-inspector";
import type { RunNodeBadge } from "../ui/mac/graph/plan-canvas";
import { clamp, readSize, writeSize, SplitHandle } from "../ui/mac/split";
import "../ui/mac/plan.css";
import "../ui/mac/graph/plan-canvas.css";

/* ------------------------------------------------------------------ */
/* labels                                                              */
/* ------------------------------------------------------------------ */

const ROLE_LABEL: Record<TaskRole, string> = {
  dev: "开发", test: "测试", design: "设计", pm: "计划", review: "评审", ops: "运维",
};

const ROLES: TaskRole[] = ["dev", "test", "design", "pm", "review", "ops"];
const PRIORITIES: TaskPriority[] = ["P0", "P1", "P2"];
const EFFORTS: TaskEffort[] = ["S", "M", "L", "XL"];
const EFFORT_LABEL: Record<TaskEffort, string> = { S: "S 小", M: "M 中", L: "L 大", XL: "XL 超大" };

/* 版本留档来源 → 人话：用户更关心「谁动的」，而不是留档键名 */
const VERSION_AUTHOR_LABEL: Record<string, string> = {
  user: "你改的",
  generate: "计划生成",
  system: "历史建档",
};

function authorLabel(by: string): string {
  return VERSION_AUTHOR_LABEL[by] ?? by;
}


const STATUS_LABEL: Record<PlanStatus, string> = {
  draft: "草稿",
  generating: "生成中",
  generated: "已生成",
  validating: "校验中",
  valid: "校验通过",
  invalid: "需修正",
  editing: "编辑中",
  committed: "已提交",
  archived: "已归档",
  failed: "失败",
};

/* 计划状态 → 状态点颜色：编辑中是中性（还没结论），校验通过才绿，失败才红。 */
const PLAN_TONE: Record<PlanStatus, Tone> = {
  draft: "idle",
  generating: "run",
  generated: "idle",
  validating: "run",
  valid: "ok",
  invalid: "bad",
  editing: "idle",
  committed: "ok",
  archived: "stop",
  failed: "bad",
};

const SOURCE_LABEL: Record<string, string> = {
  artifact: "工件导入",
  upload: "上传文件",
  text: "粘贴文本",
};

const KIND_LABEL: Record<PlanActivityItem["kind"], string> = {
  created: "创建",
  generate: "生成",
  validate: "校验",
  commit: "提交",
  archive: "归档",
};

function planTone(status: PlanStatus): Tone {
  switch (status) {
    case "generating":
    case "validating":
      return "run";
    case "valid":
    case "committed":
      return "ok";
    case "invalid":
    case "failed":
      return "bad";
    case "editing":
      return "wait";
    case "archived":
      return "stop";
    default:
      return "idle";
  }
}

/* ------------------------------------------------------------------ */
/* graph geometry — 纯 SVG，无第三方画布                                */
/* ------------------------------------------------------------------ */

const NODE_W = 96;
const NODE_H = 46;
const COL_GAP = 44;
const ROW_GAP = 22;
const PAD = 20;
const HEAD_H = 32;

const LAYOUT_VERSION = 2;
const LAYOUT_STAMP_KEY = "__v";

/** 拖动结束时把版本标记一起写进布局，下次打开才认这些坐标 */
function withLayoutStamp(positions: Record<string, Point>): Record<string, Point> {
  return { ...positions, [LAYOUT_STAMP_KEY]: { x: LAYOUT_VERSION, y: 0 } };
}

/** 只接受当前算法写下的布局；没有标记（老数据）或版本不符就当没有自定义布局 */
function savedLayout(raw: Record<string, Point> | undefined): Record<string, Point> {
  if (!raw) return {};
  const stamp = raw[LAYOUT_STAMP_KEY];
  if (!stamp || stamp.x !== LAYOUT_VERSION) return {};
  const { [LAYOUT_STAMP_KEY]: _stamp, ...rest } = raw;
  return rest;
}

type GraphView = "fit" | "actual";

/** 顶部四个视图：明细与活动先留接口，监视看阶段，图表看任务 */
type PlanTab = "tasks" | "flow" | "activity" | "graph";

interface GraphTask {
  uid: string;
  title: string;
  role: TaskRole;
  effort: TaskEffort;
  priority: TaskPriority;
  deps: string[];
  critical: boolean;
  tone: Tone;
}

type TaskSeed = Omit<GraphTask, "tone">;

interface GraphColumn {
  key: string;
  index: number;
  title: string;
  tasks: GraphTask[];
}

/** 按可用宽度截断标签：CJK 记 1em，拉丁记 0.56em。 */
function fitLabel(text: string, px: number, size: number): string {
  const value = (text ?? "").trim();
  if (!value) return "—";
  let out = "";
  let width = 0;
  for (const char of value) {
    const glyph = /[\u2e80-\u9fff\uff00-\uffef\u3000-\u303f]/.test(char) ? size : size * 0.56;
    if (width + glyph > px) return `${out}…`;
    out += char;
    width += glyph;
  }
  return out;
}

/** 把标题折成最多 `maxLines` 行；拉丁词不拆开（`max_level` 不会断成 `max_le` / `vel`）。 */
function wrapLabel(text: string, px: number, size: number, maxLines: number): string[] {
  const value = (text ?? "").trim();
  if (!value) return ["—"];
  const cjk = /[\u2e80-\u9fff\uff00-\uffef\u3000-\u303f]/;
  const glyphWidth = (char: string) => (cjk.test(char) ? size : size * 0.52);
  const tokens = value.match(/[A-Za-z0-9_.()[\]{}<>+\-/:=#%]+|\s+|[\s\S]/gu) ?? [value];

  const lines: string[] = [];
  let line = "";
  let width = 0;
  const push = () => {
    if (line) lines.push(line);
    line = "";
    width = 0;
  };

  for (const token of tokens) {
    const tokenWidth = Array.from(token).reduce((sum, char) => sum + glyphWidth(char), 0);
    if (width + tokenWidth <= px) {
      line += token;
      width += tokenWidth;
      continue;
    }
    if (/^\s+$/.test(token)) {
      push();
      continue;
    }
    if (tokenWidth > px) {
      // 单个词比整行还宽：逐字硬断
      for (const char of Array.from(token)) {
        const glyph = glyphWidth(char);
        if (width + glyph > px) push();
        line += char;
        width += glyph;
      }
      continue;
    }
    push();
    line = token;
    width = tokenWidth;
  }
  push();

  if (lines.length <= maxLines) return lines;
  const kept = lines.slice(0, maxLines);
  kept[maxLines - 1] = `${kept[maxLines - 1].replace(/\s+$/, "")}…`;
  return kept;
}

/** 画布只关心这几个字段：当前编辑中的任务与历史快照里的任务都能喂进来。 */
type ColumnTask = Pick<PlanTask, "task_uid" | "title" | "deps" | "role_key" | "effort" | "priority"> & {
  order_index?: number;
};

function buildColumns(
  phases: PlanPhase[] | undefined,
  tasks: ColumnTask[],
  snapshot: PlanSnapshot | null,
  toneOf: (uid: string) => Tone,
): GraphColumn[] {
  const criticalPath = new Set(snapshot?.critical_path ?? []);
  const seeds = (list: TaskSeed[]): GraphTask[] =>
    list.map((seed) => ({ ...seed, tone: toneOf(seed.uid) }));

  if (phases && phases.length > 0) {
    const usable = phases.filter((phase) => phase.tasks.length > 0);
    if (usable.length > 0) {
      return usable.map((phase) => ({
        key: `${phase.index}-${phase.key}`,
        index: phase.index,
        title: phase.title,
        tasks: seeds(phase.tasks.map((task) => ({
          uid: task.uid,
          title: task.title,
          role: task.role,
          effort: task.effort,
          priority: task.priority,
          deps: task.deps,
          critical: task.critical,
        }))),
      }));
    }
  }

  if (tasks.length === 0) return [];

  const waveOf = new Map<string, number>();
  Object.entries(snapshot?.waves ?? {}).forEach(([wave, members]) => {
    (members ?? []).forEach((uid) => waveOf.set(uid, Number(wave) || 1));
  });

  const ordered = tasks.slice().sort((a, b) => (a.order_index ?? 0) - (b.order_index ?? 0));

  if (waveOf.size > 0) {
    const waves = Array.from(new Set(tasks.map((task) => waveOf.get(task.task_uid) ?? 1)))
      .sort((a, b) => a - b);
    return waves.map((wave) => ({
      key: `wave-${wave}`,
      index: wave,
      title: `WAVE ${String(wave).padStart(2, "0")}`,
      tasks: seeds(
        ordered
          .filter((task) => (waveOf.get(task.task_uid) ?? 1) === wave)
          .map((task) => ({
            uid: task.task_uid,
            title: task.title,
            role: task.role_key,
            effort: task.effort,
            priority: task.priority,
            deps: task.deps,
            critical: criticalPath.has(task.task_uid),
          })),
      ),
    }));
  }

  return [{
    key: "all",
    index: 1,
    title: "TASKS",
    tasks: seeds(ordered.map((task) => ({
      uid: task.task_uid,
      title: task.title,
      role: task.role_key,
      effort: task.effort,
      priority: task.priority,
      deps: task.deps,
      critical: criticalPath.has(task.task_uid),
    }))),
  }];
}

type EdgeKind = "normal" | "critical" | "handoff" | "bad";

interface PlacedNode {
  task: GraphTask;
  x: number;
  y: number;
}

interface EdgeShape {
  id: string;
  d: string;
  head: string;
  kind: EdgeKind;
  hot: boolean;
}

/** 正交折线：出右、走列间通道、进左；回边绕到右侧再折回。 */
function edgePaths(
  from: PlacedNode,
  to: PlacedNode,
): { d: string; head: string } {
  const sx = from.x + NODE_W;
  const sy = from.y + NODE_H / 2;
  const ty = to.y + NODE_H / 2;

  if (to.x > from.x) {
    const channel = sx + COL_GAP / 2;
    const d = Math.abs(ty - sy) < 0.5
      ? `M ${sx} ${sy} H ${to.x}`
      : `M ${sx} ${sy} H ${channel} V ${ty} H ${to.x}`;
    const tip = to.x;
    return { d, head: `M ${tip - 5} ${ty - 3} L ${tip} ${ty} L ${tip - 5} ${ty + 3} Z` };
  }

  const channel = Math.max(sx, to.x + NODE_W) + COL_GAP / 2;
  const tip = to.x + NODE_W;
  return {
    d: `M ${sx} ${sy} H ${channel} V ${ty} H ${tip}`,
    head: `M ${tip + 5} ${ty - 3} L ${tip} ${ty} L ${tip + 5} ${ty + 3} Z`,
  };
}

interface PlanGraphProps {
  columns: GraphColumn[];
  selected: string | null;
  highlight: Set<string> | null;
  view: GraphView;
  onSelect: (uid: string) => void;
}

function PlanGraph({ columns, selected, highlight, view, onSelect }: PlanGraphProps) {
  const geometry = useMemo(() => {
    const placed: PlacedNode[] = [];
    const byUid = new Map<string, PlacedNode>();
    columns.forEach((column, col) => {
      column.tasks.forEach((task, row) => {
        const node: PlacedNode = {
          task,
          x: PAD + col * (NODE_W + COL_GAP),
          y: PAD + HEAD_H + row * (NODE_H + ROW_GAP),
        };
        placed.push(node);
        byUid.set(task.uid, node);
      });
    });
    const rows = columns.reduce((max, column) => Math.max(max, column.tasks.length), 0);
    let width = PAD * 2 + columns.length * NODE_W + Math.max(0, columns.length - 1) * COL_GAP;
    // 回边绕到右外侧折返，画布要留出那条通道，否则会被裁掉。
    placed.forEach((node) => {
      node.task.deps.forEach((dep) => {
        const from = byUid.get(dep);
        if (!from || node.x > from.x) return;
        const channel = Math.max(from.x + NODE_W, node.x + NODE_W) + COL_GAP / 2;
        width = Math.max(width, channel + PAD);
      });
    });
    return {
      placed,
      byUid,
      width,
      height: PAD * 2 + HEAD_H + Math.max(rows, 1) * NODE_H + Math.max(0, rows - 1) * ROW_GAP,
    };
  }, [columns]);

  const edges = useMemo<EdgeShape[]>(() => {
    const out: EdgeShape[] = [];
    geometry.placed.forEach((node) => {
      node.task.deps.forEach((dep) => {
        const from = geometry.byUid.get(dep);
        if (!from || dep === node.task.uid) return;
        const { d, head } = edgePaths(from, node);
        const kind: EdgeKind = node.task.tone === "bad" || from.task.tone === "bad"
          ? "bad"
          : node.task.critical && from.task.critical
            ? "critical"
            : from.task.role !== node.task.role
              ? "handoff"
              : "normal";
        out.push({
          id: `${dep}->${node.task.uid}`,
          d,
          head,
          kind,
          hot: Boolean(highlight && highlight.has(dep) && highlight.has(node.task.uid)),
        });
      });
    });
    return out;
  }, [geometry, highlight]);

  const strip = `M0,6 A6,6 0 0 1 6,0 L3,0 L3,${NODE_H} L6,${NODE_H} A6,6 0 0 1 0,${NODE_H - 6} Z`;
  const canvasClass = `mc-plan-canvas ${view === "fit" ? "is-fit" : "is-actual"}`;

  return (
    <div className={canvasClass}>
      <svg
        className="mc-plan-svg"
        viewBox={`0 0 ${geometry.width} ${geometry.height}`}
        preserveAspectRatio="xMidYMin meet"
        width={view === "actual" ? geometry.width : undefined}
        height={view === "actual" ? geometry.height : undefined}
        role="img"
        aria-label={`计划依赖图：${columns.length} 列，${geometry.placed.length} 个节点`}
      >
        {columns.map((column, col) => {
          const x = PAD + col * (NODE_W + COL_GAP);
          return (
            <g key={column.key}>
              <text className="mc-plan-col-title" x={x} y={PAD + 10}>
                {fitLabel(column.title, NODE_W - 24, 10.5)}
              </text>
              <text className="mc-plan-col-count" x={x + NODE_W} y={PAD + 10} textAnchor="end">
                {column.tasks.length}
              </text>
              <line className="mc-plan-col-rule" x1={x} y1={PAD + 18} x2={x + NODE_W} y2={PAD + 18} />
            </g>
          );
        })}

        {edges.map((edge) => {
          const cls = `is-${edge.kind}${edge.hot ? " is-hot" : ""}`;
          return (
            <g key={edge.id}>
              <path className={`mc-plan-edge ${cls}`} d={edge.d} />
              <path className={`mc-plan-arrow ${cls}`} d={edge.head} />
            </g>
          );
        })}

        {geometry.placed.map((node) => {
          const task = node.task;
          const on = selected === task.uid;
          return (
            <g
              key={task.uid}
              className={`mc-plan-node${on ? " is-on" : ""}`}
              transform={`translate(${node.x} ${node.y})`}
              role="button"
              tabIndex={0}
              aria-pressed={on}
              aria-label={`${task.uid} ${task.title}`}
              onClick={() => onSelect(task.uid)}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  onSelect(task.uid);
                }
              }}
            >
              <title>{`${task.uid} · ${task.title} · ${ROLE_LABEL[task.role]} · ${task.effort} · ${task.priority}`}</title>
              <rect className="mc-plan-node-body" width={NODE_W} height={NODE_H} rx={6} ry={6} />
              <path className={`mc-plan-node-strip is-${task.tone}`} d={strip} />
              <text className="mc-plan-node-uid" x={10} y={15}>{task.uid}</text>
              <text
                className={`mc-plan-node-meta${task.critical ? " is-crit" : ""}`}
                x={NODE_W - 8}
                y={15}
                textAnchor="end"
              >
                {task.effort}
              </text>
              {wrapLabel(task.title, NODE_W - 22, 11.5, 2).map((line, index) => (
                <text className="mc-plan-node-title" key={index} x={10} y={29 + index * 13}>
                  {line}
                </text>
              ))}
              {task.tone === "bad" ? (
                <circle className="mc-plan-node-flag" cx={NODE_W - 8} cy={NODE_H - 7} r={2} />
              ) : null}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* helpers                                                             */
/* ------------------------------------------------------------------ */

function normalizeLines(value: unknown): string[] {
  if (!value) return [];
  const list = Array.isArray(value) ? value : [value];
  return list
    .map((item) => {
      if (typeof item === "string") return item;
      if (item && typeof item === "object") {
        const record = item as Record<string, unknown>;
        const message = typeof record.message === "string" ? record.message : "";
        const code = typeof record.code === "string" ? record.code : "";
        const hint = typeof record.hint === "string" ? record.hint : "";
        return [message || code, hint].filter(Boolean).join(" · ") || "未知错误";
      }
      return String(item);
    })
    .filter(Boolean);
}

function stamp(iso: string | null | undefined): string {
  if (!iso) return "—";
  const hasZone = /[zZ]$|[+-]\d{2}:?\d{2}$/.test(iso);
  const date = new Date(hasZone ? iso : `${iso}Z`);
  if (Number.isNaN(date.getTime())) return absTime(iso);
  return date.toLocaleString("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
  });
}

type SheetKind = "none" | "source" | "commit" | "task" | "node";

interface SheetProps {
  title: string;
  sub?: string;
  wide?: boolean;
  /** 从右侧滑出的抽屉（窄屏编辑用） */
  side?: boolean;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
}

function Sheet({ title, sub, wide, side, onClose, children, footer }: SheetProps) {
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div
      className={side ? "mc-scrim is-side" : "mc-scrim"}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        className={side ? "mc-sheet is-side" : "mc-sheet"}
        style={wide && !side ? { width: 760 } : undefined}
        role="dialog"
        aria-modal="true"
        aria-label={title}
      >
        <div className="mc-sheet-head">
          <div className="mc-sheet-title">
            {title}
            {sub ? <span className="mc-plan-sheet-sub">{sub}</span> : null}
          </div>
          <IconButton icon="close" label="关闭" onClick={onClose} />
        </div>
        <div className="mc-plan-sheet-body">{children}</div>
        {footer ? <div className="mc-sheet-foot"><div className="mc-plan-sheet-foot">{footer}</div></div> : null}
      </div>
    </div>
  );
}

interface Draft {
  title: string;
  description: string;
  deps: string[];
  section: string;
  acceptance: string;
  role: TaskRole;
  effort: TaskEffort;
  priority: TaskPriority;
  /** 这次改了什么——写进版本留档，空字符串表示不留说明 */
  note: string;
}

function draftOf(task: PlanTask): Draft {
  return {
    title: task.title,
    description: task.description,
    deps: [...task.deps],
    section: task.design_section,
    acceptance: task.acceptance.join("\n"),
    role: task.role_key,
    effort: task.effort,
    priority: task.priority,
    note: "",
  };
}

/** 版本徽标：小、灰、等宽——只当入口，不跟标题抢视线。 */
function VersionBadge({
  label,
  onOpen,
}: {
  label: string;
  onOpen: () => void;
}) {
  return (
    <span
      className="mc-task-ver-badge"
      role="button"
      tabIndex={0}
      title={`查看 v${label} 的版本历史`}
      onClick={(event) => {
        /* 徽标在任务卡按钮里，点它不能顺带把卡片也选一遍 */
        event.stopPropagation();
        onOpen();
      }}
      onKeyDown={(event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        event.stopPropagation();
        onOpen();
      }}
    >
      v{label}
    </span>
  );
}

/** 版本对比只回答「这一版和当前差在哪」，不做逐字段 diff 高亮。 */
function versionDiffNote(row: PlanTaskVersionDetail, current: PlanTask | null): string {
  if (!current) return "当前计划里已经没有这条任务，这里是它最后一版存稿。";
  if (row.version === current.version) return `这就是当前版本 v${row.label}。`;
  const changed: string[] = [];
  if (row.title !== current.title) changed.push("标题");
  if (row.description !== current.description) changed.push("描述");
  if (row.deps.join(",") !== current.deps.join(",")) changed.push("依赖");
  if (row.design_section !== current.design_section) changed.push("设计章节");
  if (row.acceptance.join("\n") !== current.acceptance.join("\n")) changed.push("验收标准");
  if (row.role_key !== current.role_key) changed.push("角色");
  if (row.effort !== current.effort) changed.push("工作量");
  if (row.priority !== current.priority) changed.push("优先级");
  if (changed.length === 0) {
    return `内容与当前 v${current.version_label} 一致，中间没有实质改动。`;
  }
  return `相对当前 v${current.version_label}，这一版的${changed.join("、")}不一样。`;
}

/** 版本正文：只读展示某一版的完整内容，外加一句和当前版的差异说明。 */
function VersionDetail({
  row,
  current,
}: {
  row: PlanTaskVersionDetail | null;
  current: PlanTask | null;
}) {
  if (!row) return <p className="mc-task-ver-blank">从左边选一版看内容。</p>;
  return (
    <>
      <div className="mc-task-ver-head">
        <b className="mc-task-ver-title">{row.title}</b>
        <span className="mc-task-ver-badge is-static">v{row.label}</span>
      </div>
      <p className="mc-task-ver-diff">{versionDiffNote(row, current)}</p>
      <div className="mc-task-ver-facts">
        <KV k="来源" v={authorLabel(row.created_by)} />
        <KV k="留档时间" v={row.created_at ? absTime(row.created_at) : "—"} />
        <KV k="角色" v={ROLE_LABEL[row.role_key] ?? row.role_key} />
        <KV k="工作量" v={EFFORT_LABEL[row.effort] ?? row.effort} />
        <KV k="优先级" v={row.priority} />
        <KV k="设计章节" v={row.design_section || "—"} />
      </div>
      <span className="mc-plan-kicker">描述</span>
      <p className="mc-task-ver-text">{row.description.trim() || "（没写描述）"}</p>
      <span className="mc-plan-kicker">依赖</span>
      {row.deps.length === 0 ? (
        <p className="mc-task-ver-text">无依赖，可并行。</p>
      ) : (
        <div className="mc-plan-chips">
          {row.deps.map((dep) => (
            <span className="mc-plan-chip is-static" key={dep}>
              {dep}
            </span>
          ))}
        </div>
      )}
      <span className="mc-plan-kicker">验收标准</span>
      {row.acceptance.length === 0 ? (
        <p className="mc-task-ver-text">（没写验收标准）</p>
      ) : (
        <ul className="mc-plan-acc">
          {row.acceptance.map((line, index) => (
            <li
              key={`${index}-${line.slice(0, 10)}`}
              data-index={String(index + 1).padStart(2, "0")}
            >
              {line}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

interface Note {
  tone: "ok" | "bad";
  text: string;
}

/* ------------------------------------------------------------------ */
/* page                                                                */
/* ------------------------------------------------------------------ */

export default function PlanPage() {
  const params = useParams<{ planId?: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const client = useQueryClient();
  const planId = params.planId
    ?? location.pathname.match(/^\/plans\/([^/]+)\/?$/)?.[1]
    ?? "";
  /* 编排运行一体化：运行是编排的叠加层。?run=<runId> 时画布按运行状态染色。 */
  const overlayRunId = new URLSearchParams(location.search).get("run") ?? "";

  const [selectedUid, setSelectedUid] = useState<string | null>(null);
  /* 运行态点开的那张卡：检视抽屉跟着它走，跟结构编辑的选中态分开存 */
  const [inspectUid, setInspectUid] = useState<string | null>(null);
  const [genText, setGenText] = useState("");
  const [note, setNote] = useState<Note | null>(null);
  const [sheet, setSheet] = useState<SheetKind>("none");
  const [view, setView] = useState<GraphView>("fit");
  const [focusSection, setFocusSection] = useState<string | null>(null);
  const [restoreTarget, setRestoreTarget] = useState<number | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [depPick, setDepPick] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [showAllActivity, setShowAllActivity] = useState(false);
  const [commitMode, setCommitMode] = useState<"save" | "run">("save");
  const [commitBudget, setCommitBudget] = useState(400_000);
  const [commitReview, setCommitReview] = useState(true);
  const [commitAccept, setCommitAccept] = useState(true);

  /* 版本回看：非空时画布切到该版本的任务快照（只读），null 表示跟随最新。 */
  const [viewing, setViewing] = useState<number | null>(null);

  /* 任务内容版本：verUid 非空时浮层打开，verPick 是浮层里选中的那一版。 */
  const [verUid, setVerUid] = useState<string | null>(null);
  const [verPick, setVerPick] = useState<number | null>(null);
  /* 节点模型分配：assignUid 是后端 node_uid（不带 "node:" 前缀）。
     面板从 session 入口打开，默认 null（不定位）；面板内点行才回填它高亮画布。 */
  const [assignUid, setAssignUid] = useState<string | null>(null);
  const [teamPanelOpen, setTeamPanelOpen] = useState(false);
  /* 团队条的选项浮层：开合只影响这一行，关掉即还原，不参与页面上其他浮层的状态。 */

  const noteTimer = useRef<number | null>(null);
  const validateTimer = useRef<number | null>(null);
  const streamRef = useRef<HTMLPreElement | null>(null);
  /* 生成流正文先攒在 ref，再按帧并进 state：每个 token 直接 setState 都要把
     已经收到的全文重拼一遍，长度线性增长时总拷贝量是平方级的，长篇输出会把
     主线程拖住。缓冲区不截断，只合并提交次数，字数因此能一直长下去。 */
  const genBufRef = useRef("");
  const genFlushRef = useRef<number | null>(null);

  /* ---------- queries ---------- */

  const planQuery = useQuery({
    queryKey: ["plan", planId],
    queryFn: () => api.getPlan(planId),
    enabled: Boolean(planId),
    retry: 1,
    refetchInterval: (query) => {
      const status = query.state.data?.plan.status;
      return status === "generating" || status === "validating" ? 2000 : false;
    },
  });

  const detail = planQuery.data;
  const plan = detail?.plan;
  /* 面包屑：编排 / <计划名或 ID> / 运行 <runId>，运行态是叠加层，所以用运行段收尾。 */
  useCrumbs([
    { label: plan?.product_name?.trim() || planId, to: `/plans/${planId}` },
    ...(overlayRunId ? [{ label: `运行 ${overlayRunId}` }] : []),
  ]);
  const tasks = useMemo(() => detail?.tasks ?? [], [detail]);
  const snapshot = detail?.snapshot ?? null;

  /* 历史版本只读回看：拿该版 tasks_json，画布据此重画，不碰任何规划数据。
     定义必须早于依赖它的派生值（past/viewTasks），否则 TS2448。 */
  const snapViewQuery = useQuery({
    queryKey: ["plan-snapshot-view", planId, viewing ?? 0],
    queryFn: () => api.planSnapshot(planId, viewing as number),
    enabled: Boolean(planId) && viewing != null,
    staleTime: 60_000,
  });
  const snapshotsQuery = useQuery({
    queryKey: ["plan-snapshots", planId],
    queryFn: () => api.planSnapshots(planId),
    enabled: Boolean(planId),
  });

  /* 任务版本历史：浮层打开才取，关掉即释放；列表和正文分两个 key，
     翻列表不会连锁重取正文（正文只认选中那一版）。 */
  const taskVersionsQuery = useQuery({
    queryKey: ["task-versions", planId, verUid ?? ""],
    queryFn: () => api.taskVersions(planId, verUid as string),
    enabled: Boolean(planId) && verUid != null,
  });
  const taskVersionQuery = useQuery({
    queryKey: ["task-version", planId, verUid ?? "", verPick ?? 0],
    queryFn: () => api.taskVersion(planId, verUid as string, verPick as number),
    enabled: Boolean(planId) && verUid != null && verPick != null,
  });
  /* 浮层里的「当前版」用它对比：任务可能刚被别处改过，用最新一次查询结果 */
  const verCurrent = useMemo(
    () => tasks.find((task) => task.task_uid === verUid) ?? null,
    [tasks, verUid],
  );
  const verItems: PlanTaskVersion[] = useMemo(
    () => taskVersionsQuery.data?.items ?? [],
    [taskVersionsQuery.data],
  );

  /* 历史被清空、或选中的版本已不存在时退回最新一版，避免右侧空一片 */
  useEffect(() => {
    if (verUid == null) return;
    if (verItems.length === 0) return;
    if (verPick != null && verItems.some((item) => item.version === verPick)) return;
    const fallback = verItems.find((item) => item.version === verCurrent?.version) ?? verItems[0];
    setVerPick(fallback.version);
  }, [verUid, verPick, verItems, verCurrent?.version]);

  /* 画布数据源：默认是当前编辑内容；viewing 非空时换成那一版快照里的任务。 */
  const past = viewing != null ? snapViewQuery.data ?? null : null;
  const viewSnapshot: PlanSnapshot | null = past ?? snapshot;
  const viewTasks: ColumnTask[] = past ? past.tasks : tasks;
  const readOnly = viewing != null;
  const errors = useMemo<PlanValidationError[]>(
    () => viewSnapshot?.validation?.errors ?? [],
    [viewSnapshot],
  );
  const errorUids = useMemo(
    () => new Set(errors.map((item) => item.task_uid).filter((uid): uid is string => Boolean(uid))),
    [errors],
  );
  const coverage = viewSnapshot?.coverage;
  const metrics = viewSnapshot?.metrics;
  const criticalPath = useMemo(() => viewSnapshot?.critical_path ?? [], [viewSnapshot]);

  /* 任务集合的内容指纹：标题或依赖变了也要重取，不能只看「数量 + 版本」，
     否则会出现 tab 写着 19 个任务、画布却还画着旧的 18 张卡。 */
  const taskFingerprint = useMemo(
    () => tasks.map((task) => `${task.task_uid}:${task.title}:${task.deps.join(",")}`).join("|"),
    [tasks],
  );

  const phasesQuery = useQuery({
    queryKey: ["plan-phases", planId, snapshot?.version ?? 0, taskFingerprint],
    queryFn: () => api.planPhases(planId),
    enabled: Boolean(planId) && tasks.length > 0 && viewing == null,
  });

  const activityQuery = useQuery({
    queryKey: ["plan-activity", planId, snapshot?.version ?? 0],
    queryFn: () => api.planActivity(planId, 60),
    enabled: Boolean(planId),
  });

  /* 运行叠加层：同一个对象、同一张画布，运行态只是多一层染色与一条状态带。
     结构编辑在运行态下不禁用（禁改属于下一迭代），但卡片颜色一律以运行状态为准。 */
  const overlayQuery = useQuery({
    queryKey: ["plan-overlay-run", overlayRunId],
    queryFn: () => api.getRun(overlayRunId),
    enabled: Boolean(overlayRunId),
    refetchInterval: (query) => {
      const status = query.state.data?.run.status;
      return status && ["created", "queued", "running", "waiting_human"].includes(status)
        ? 3000
        : false;
    },
  });
  const overlayRun = overlayQuery.data?.run ?? null;

  /* 暂停/继续：暂停在节点边界生效，运行中的那批节点会先跑完。 */
  const pauseRun = useMutation({
    mutationFn: () => api.pauseRun(overlayRunId as string),
    onSuccess: () => {
      void overlayQuery.refetch();
      notify("ok", "已暂停：现在可以改图，改完点「继续运行」");
    },
    onError: (error: Error) => notify("bad", error.message),
  });
  const resumeRun = useMutation({
    mutationFn: () => api.resumeRun(overlayRunId as string),
    onSuccess: () => {
      void overlayQuery.refetch();
      notify("ok", "已继续运行");
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  /* ---------- derived ---------- */

  /* 历史版本回看按「锁定」处理：编辑、生成、校验、提交一律不可用。 */
  /* 运行态是唯一的硬锁：run 正在跑就不许改图，暂停或没在跑都能改（后端同口径 409 plan_running）。 */
  const runRunning = overlayRun?.status === "running";
  const runPaused = overlayRun?.status === "paused";
  const locked = plan?.status === "archived" || readOnly || runRunning;
  const snapshotOk = viewSnapshot?.is_valid === true;
  const generating = plan?.status === "generating" || plan?.status === "validating";
  const canCommit =
    (plan?.status === "valid" || plan?.status === "editing" || plan?.status === "committed") &&
    !readOnly && !runRunning;
  const empty = tasks.length === 0;

  const toneOf = (uid: string): Tone => {
    if (errorUids.has(uid)) return "bad";
    return snapshotOk ? "ok" : "idle";
  };

  /* 运行叠加层：task_uid → 运行态 tone。dev_<uid> 节点的 config.task_uid 是唯一桥。
     同一个对象、同一张画布 —— 运行只是换了一套染色，不改结构。 */
  const runTone = useMemo(() => {
    const map = new Map<string, Tone>();
    for (const node of overlayQuery.data?.nodes ?? []) {
      const uid = (node.config as { task_uid?: string } | null | undefined)?.task_uid;
      if (uid) map.set(uid, nodeStatusTone(node.status));
    }
    return map;
  }, [overlayQuery.data]);

  const toneWithRun = (uid: string): Tone => {
    const tone = runTone.get(uid);
    if (tone) return tone;
    if (errorUids.has(uid)) return "bad";
    return snapshotOk ? "ok" : "idle";
  };

  const readonlyTone = useCallback((): Tone => (viewSnapshot?.is_valid ? "ok" : "idle"), [
    viewSnapshot?.is_valid,
  ]);

  const graphColumns = useMemo(
    () => buildColumns(
      viewing == null ? phasesQuery.data?.phases : undefined,
      viewTasks,
      viewSnapshot,
      /* 历史版本只读：沿用「快照校验通过即视为全部落地」的口径，
         所以通过的历史版仍显示 100%，未通过的显示未完成 —— 这是那一版的真实结论。 */
      readOnly ? readonlyTone : overlayRunId ? toneWithRun : toneOf,
    ),
    // toneWithRun / toneOf only depend on runTone / errorUids / snapshotOk / readOnly.
    [phasesQuery.data, viewTasks, viewSnapshot, readOnly, errorUids, snapshotOk, runTone, overlayRunId, readonlyTone],
  );

  const selected = useMemo(
    () => tasks.find((task) => task.task_uid === selectedUid) ?? null,
    [tasks, selectedUid],
  );

  /* 画布上的节点卡 uid 形如 node:<node_uid>；从同一个 selectedUid 里解析，
     这样节点和任务共用一套选中态，不会出现两份互相打架的选择。 */
  const selectedNodeUid = selectedUid?.startsWith("node:") ? selectedUid.slice("node:".length) : null;

  /* 任务行 / 左栏卡上的版本号。历史回看是另一份只读快照，没有「当前版本」可谈，
     所以 readOnly 时留空，避免把今天的 v7 印在昨天的快照上。 */
  const versionOf = useMemo(() => {
    const map = new Map<string, string>();
    if (readOnly) return map;
    tasks.forEach((task) => map.set(task.task_uid, task.version_label));
    return map;
  }, [tasks, readOnly]);

  /* ---------- 画布：节点 / 依赖 / 布局 ---------- */

  const [layoutDraft, setLayoutDraft] = useState<Record<string, Point>>({});
  // 左栏阶段折叠：默认全展开
  const [closedPhases, setClosedPhases] = useState<string[]>([]);
  /* 「工作流监视」里被点中的阶段卡（uid = stage:<columnKey>） */
  const [stageSel, setStageSel] = useState<string | null>(null);
  const [tab, setTab] = useState<PlanTab>("graph");
  // 可拖分栏：左栏宽度 / 底部活动区高度（高度 0 表示跟随内容）
  const [railW, setRailW] = useState(() => readSize("am.plan.railW", 288));
  const [lowerH, setLowerH] = useState(() => readSize("am.plan.lowerH", 0));
  /* 编排图表全屏：只把画布容器抬成 fixed 覆盖层，组件实例不重挂，
     视图（平移/缩放）与进行中的拖拽都不会丢。 */
  const [canvasFull, setCanvasFull] = useState(false);
  useEffect(() => {
    if (!canvasFull) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setCanvasFull(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [canvasFull]);

  useEffect(() => {
    setLayoutDraft({});
  }, [planId]);

  // 服务端保存的坐标优先；拖动中的草稿覆盖在上面。
  // 布局算法换过（阶段容器 + 网格铺卡），旧坐标会把阶段块拉得互相错位，
  // 所以只认带当前版本标记的布局，其余当没有自定义布局处理。
  const layout = useMemo(
    () => ({ ...savedLayout(plan?.layout), ...layoutDraft }),
    [plan?.layout, layoutDraft],
  );
  /* 撤销一次拖动要拿「按下前」的坐标：layout 是派生值，用 ref 存最新快照，
     这样撤销时不会把之后别的节点的移动一起抹掉。 */
  const layoutRef = useRef(layout);
  layoutRef.current = layout;

  const canvasNodes = useMemo<CanvasNode[]>(
    () => graphColumns.flatMap((column) =>
      column.tasks.map((task) => ({
        uid: task.uid,
        title: task.title,
        meta: ROLE_LABEL[task.role],
        /* 任务卡也按角色上色：dev 是执行色、test/review 是校验金、design/pm 是计划蓝 */
        roleKey: task.role,
        effort: task.effort,
        badge: task.uid,
        phase: column.key,
        phaseTitle: column.title,
        phaseIndex: column.index,
        /* 计划态：只有校验出错的任务标红，其余保持中性白卡（校验通过全染绿反而没信息）；
           运行叠加态：直接把运行状态色透到卡片上。 */
        tone: overlayRunId || task.tone === "bad" ? task.tone : "idle",
        done: task.tone === "ok",
        critical: task.critical,
      })),
    ),
    [graphColumns, overlayRunId],
  );

  const canvasEdges = useMemo<CanvasEdge[]>(() => {
    const known = new Set(viewTasks.map((task) => task.task_uid));
    const edges: CanvasEdge[] = [];
    viewTasks.forEach((task) => {
      task.deps.forEach((dep) => {
        if (!known.has(dep)) return;
        edges.push({ from: dep, to: task.task_uid, critical: criticalPath.includes(task.task_uid) });
      });
    });
    return edges;
  }, [viewTasks, criticalPath]);

  const columnTasks = useMemo(() => graphColumns.flatMap((column) => column.tasks), [graphColumns]);
  /* 节点层：计划 → 节点 → 任务 → 任务版本。
     画布一列一个阶段，列里放该阶段的节点卡；节点由后端 plan_nodes 提供
     （按章节自动建、也可手建），任务通过 node_uid 挂上去。 */
  const nodeQuery = useQuery({
    queryKey: ["plan-nodes", planId, taskFingerprint],
    queryFn: () => api.planNodes(planId),
    enabled: Boolean(planId) && !readOnly,
    staleTime: 10_000,
  });
  const planNodes = nodeQuery.data?.items ?? [];

  /* 运行节点 ↔ 计划节点对位表：dev 节点自带 config.node_uid（提交时写进 config），
     其余按类型对位（QA 门 ↔ verify、交叉判定 ↔ review、验收门 ↔ gate_accept）。
     对不上的节点没有结果行 —— 编排行只画它真的跑过的东西。 */
  const runNodeOf = useMemo(() => {
    const rows = overlayQuery.data?.nodes ?? [];
    const planRows = planNodes;
    const map = new Map<string, (typeof rows)[number]>();
    if (rows.length === 0) return map;
    for (const row of rows) {
      const uid = (row.config as { node_uid?: string } | null | undefined)?.node_uid;
      if (uid && !map.has(uid)) map.set(uid, row);
    }
    const verify = rows.find((row) => row.type === "VERIFY");
    const review = rows.find((row) => row.node_key === "review");
    const gate = rows.find((row) => row.type === "HUMAN_GATE");
    for (const planNode of planRows) {
      if (map.has(planNode.node_uid)) continue;
      if (planNode.type_key === "judge.sqa" && verify) map.set(planNode.node_uid, verify);
      else if (planNode.type_key === "judge.senior" && review) map.set(planNode.node_uid, review);
      else if (planNode.type_key === "human.gate" && gate) map.set(planNode.node_uid, gate);
    }
    return map;
  }, [overlayQuery.data, planNodes]);

  const runBadges = useMemo(() => {
    const artifacts = overlayQuery.data?.artifacts ?? [];
    const out: Record<string, RunNodeBadge> = {};
    for (const [uid, row] of runNodeOf) {
      const attempt = (
        row as {
          attempt?: {
            started_at: string | null;
            finished_at: string | null;
            tokens_in: number;
            tokens_out: number;
            error: string | null;
          } | null;
        }
      ).attempt;
      const ms =
        attempt?.started_at && attempt.finished_at
          ? Math.max(
              0,
              new Date(attempt.finished_at).getTime() - new Date(attempt.started_at).getTime(),
            )
          : undefined;
      const artifact = artifacts.find((item) => item.created_by_node === row.node_key);
      out[uid] = {
        status: row.status,
        tokens: attempt ? attempt.tokens_in + attempt.tokens_out : undefined,
        ms,
        artifact: artifact ? artifact.kind : undefined,
        note: attempt?.error || undefined,
      };
    }
    return out;
  }, [runNodeOf, overlayQuery.data]);


  /* 编译后的计划图：边自带 kind（flow / parallel / join / rework / reject / approve），
     端点用 node_uid 指代，加 `node:` 前缀才是画布 uid。 */
  const edgeQuery = useQuery({
    queryKey: ["plan-edges", planId],
    queryFn: () => api.planEdges(planId),
    enabled: Boolean(planId) && !readOnly,
    staleTime: 10_000,
  });
  const planEdges = edgeQuery.data?.items ?? [];
  /* 图例过滤只是「看图的视角」，纯前端状态，不落后端 */
  const [hiddenKinds, setHiddenKinds] = useState<PlanEdgeKind[]>([]);

  /* 节点类型注册表：节点抽屉要它，画布的就地编辑也要它——只按抽屉开关，
     用户双击节点时下拉会是空的，所以图视图常开。 */
  const nodeTypesQuery = useQuery({
    queryKey: ["node-types", "enabled"],
    queryFn: () => api.nodeTypes(),
    enabled: Boolean(planId) && (sheet === "node" || (!readOnly && tab === "graph")),
    staleTime: 5 * 60_000,
  });

  /* 角色目录是低频注册表数据，长 staleTime 让计划页里的节点卡和抽屉共用一份缓存。 */
  const roleCatalogQuery = useQuery({
    queryKey: ["role-catalog"],
    queryFn: () => api.roleCatalog(),
    staleTime: 5 * 60_000,
  });
  const roleNames = useMemo(() => {
    const byKey = new Map<string, string>();
    const byType = new Map<string, string>();
    (roleCatalogQuery.data?.roles ?? []).forEach((role) => {
      byKey.set(role.role_key, role.name);
      if (!byType.has(role.node_type)) byType.set(role.node_type, role.name);
    });
    return { byKey, byType };
  }, [roleCatalogQuery.data]);

  /* ---------------- 团队 / 节点分配 ----------------
     键与 TeamPage 共用：["teams"] 全量列表（这里只挑 plan_id 命中的那一份）、
     ["team", id] 详情、["team-heterogeneity", id] 体检、["team-candidates"] 候选。
     共用同一批键的好处是：用户去 /team 改完再回来，画布上的模型短名立刻是新值。 */
  const teamsQuery = useQuery({
    queryKey: ["teams"],
    queryFn: () => api.teamConfigs(),
    staleTime: 30_000,
  });
  const planTeam = useMemo(
    () => (teamsQuery.data?.items ?? []).find((item) => item.plan_id === planId) ?? null,
    [teamsQuery.data, planId],
  );
  const teamId = planTeam?.id ?? "";
  const teamDetailQuery = useQuery({
    queryKey: ["team", teamId],
    queryFn: () => api.getTeam(teamId),
    enabled: Boolean(teamId),
  });
  const teamAssignments = useMemo(
    () => teamDetailQuery.data?.assignments ?? [],
    [teamDetailQuery.data],
  );
  const candidatesQuery = useQuery({
    queryKey: ["team-candidates"],
    queryFn: () => api.teamCandidates(),
    staleTime: 60_000,
  });
  const candidates = useMemo(() => candidatesQuery.data?.items ?? [], [candidatesQuery.data]);
  const heterogeneityQuery = useQuery({
    queryKey: ["team-heterogeneity", teamId],
    queryFn: () => api.teamHeterogeneity(teamId),
    enabled: Boolean(teamId),
  });
  /* 候选名表：卡片 meta 与抽屉提示都只拿得到 model_id，名字从这里反查。 */
  const modelLabelById = useMemo(() => {
    const map = new Map<number, string>();
    candidates.forEach((item) => map.set(item.model_id, item.display_name || item.model_name));
    return map;
  }, [candidates]);
  const assignmentByNode = useMemo(() => {
    const map = new Map<string, TeamAssignment>();
    teamAssignments.forEach((item) => map.set(item.node_uid, item));
    return map;
  }, [teamAssignments]);

  const selectedNode = useMemo(
    () => planNodes.find((node) => node.node_uid === selectedNodeUid) ?? null,
    [planNodes, selectedNodeUid],
  );
  const nodeOfTask = useMemo(() => {
    const map = new Map<string, string>();
    viewTasks.forEach((task) => {
      const uid = (task as PlanTask & { node_uid?: string | null }).node_uid;
      if (uid) map.set(task.task_uid, uid);
    });
    return map;
  }, [viewTasks]);
  const stripSectionIndex = (title: string) => title.replace(/^\s*\d+[.、,:：\s]+/, "").trim();
  /* 展开的节点（画布内在节点卡下方直接长出任务区，不再弹抽屉） */
  const [openNodes, setOpenNodes] = useState<string[]>([]);
  function toggleNode(uid: string) {
    const key = uid.startsWith("node:") ? uid.slice(5) : uid;
    setOpenNodes((current) =>
      current.includes(key) ? current.filter((item) => item !== key) : [...current, key],
    );
  }
  /* 任务 → 所在列（阶段），节点卡靠它决定落在哪一列 */
  const columnOfTask = useMemo(() => {
    const map = new Map<string, { key: string; title: string; index: number }>();
    graphColumns.forEach((column) => {
      column.tasks.forEach((task) => {
        map.set(task.uid, { key: column.key, title: column.title, index: column.index });
      });
    });
    return map;
  }, [graphColumns]);
  const lastColumn = graphColumns[graphColumns.length - 1];
  /* 一个节点恰好一张卡：卡落在该节点第一个任务所在的列，
     没任务的新节点落在最后一列 —— 按列展开会同一节点在每列各画一次。 */
  const nodeCards = useMemo<CanvasNode[]>(
    () =>
      planNodes.map((node) => {
        const members = columnTasks.filter((task) => nodeOfTask.get(task.uid) === node.node_uid);
        const home = members.length
          ? columnOfTask.get(members[0].uid)
          : lastColumn
            ? { key: lastColumn.key, title: lastColumn.title, index: lastColumn.index }
            : undefined;
        const bad = members.some((task) => task.tone === "bad");
        const ok = members.length > 0 && members.every((task) => task.tone === "ok");
        const live = members.some((task) => task.tone === "run" || task.tone === "wait");
        const open = openNodes.includes(node.node_uid);
        /* 后端的 role_key 已是有效角色；老响应没有时按 type_key 的默认角色兜底。 */
        const roleName = (node.role_key ? roleNames.byKey.get(node.role_key) : undefined)
          ?? roleNames.byType.get(node.type_key)
          ?? node.role_key
          ?? "";
        const assigned = assignmentByNode.get(node.node_uid);
        const assignedName = assigned && assigned.model_id != null
          ? modelLabelById.get(assigned.model_id) ?? assigned.model_name ?? ""
          : "";
        /* 有分配就把模型短名顶到最前面（卡片只有 176px，尾巴会被省略号吃掉），
           display_name 超长截断到 10 字，别把角色和任务数挤没 */
        const modelShort = assignedName
          ? `${assignedName.length > 10 ? `${assignedName.slice(0, 10)}…` : assignedName} · `
          : "";
        const baseMeta = `${roleName ? `${roleName} · ` : ""}${node.task_count} 任务 · v${node.latest_version ?? "1.0.0"}`;
        return {
          uid: `node:${node.node_uid}`,
          title: node.name,
          meta: `${modelShort}${baseMeta}`,
          /* 家族视觉：type_key 决定颜色 / 图标 / 小标签，role_key 兜底 */
          typeKey: node.type_key,
          roleKey: node.role_key,
          description: node.description ?? "",
          open,
          tasks: open
            ? members.map((task) => ({
                uid: task.uid,
                title: task.title,
                version: versionOf.get(task.uid),
              }))
            : undefined,
          badge: node.node_uid,
          phase: home?.key ?? "all",
          phaseTitle: home?.title ?? "",
          phaseIndex: home?.index ?? 1,
          /* 计划还没跑：只有校验出错标红，其余中性 —— 全绿等于没有状态 */
          tone: bad ? "bad" : overlayRunId ? (ok ? "ok" : live ? "run" : "idle") : "idle",
          done: ok,
          critical: members.some((task) => task.critical),
        };
      }),
    [planNodes, columnTasks, nodeOfTask, columnOfTask, lastColumn, overlayRunId, openNodes, versionOf, roleNames, assignmentByNode, modelLabelById],
  );
  /* 画布从左到右按阶段顺序，节点卡也跟着排，避免 N3 跑到 N4 前面 */
  const orderedNodeCards = useMemo(
    () => [...nodeCards].sort((a, b) => a.phaseIndex - b.phaseIndex),
    [nodeCards],
  );

  const nodeEdges = useMemo<CanvasEdge[]>(() => {
    const seen = new Set<string>();
    const edges: CanvasEdge[] = [];
    viewTasks.forEach((task) => {
      const to = nodeOfTask.get(task.task_uid);
      if (!to) return;
      task.deps.forEach((dep) => {
        const from = nodeOfTask.get(dep);
        if (!from || from === to) return;
        const key = `${from}->${to}`;
        if (seen.has(key)) return;
        seen.add(key);
        edges.push({ from: `node:${from}`, to: `node:${to}`, critical: criticalPath.includes(task.task_uid) });
      });
    });
    return edges;
  }, [viewTasks, nodeOfTask, criticalPath]);

  /* 后端编译出的边优先（带 kind：扇出 / 汇聚 / 返工 / 驳回 / 通过）；
     编译边没覆盖到的节点对，再按任务依赖补一条纯 flow —— 手工加一条边时
     不能把其余「还没编译进图」的依赖线全弄丢。端点必须落在画布上确实存在的
     节点卡上，否则会拉出一条指向 (0,0) 的杂线。 */
  const graphEdges = useMemo<CanvasEdge[]>(() => {
    const known = new Set(orderedNodeCards.map((card) => card.uid));
    /* 同一对节点可能同时有 flow 与 rework，但同类型重复只画一次（后端重编译时会有旧边残留） */
    const seen = new Set<string>();
    /* 编译边已经覆盖的节点对：同一对不再补依赖线，否则一根线画两遍 */
    const covered = new Set<string>();
    const edges: CanvasEdge[] = [];
    planEdges.forEach((edge) => {
      const from = `node:${edge.from_node}`;
      const to = `node:${edge.to_node}`;
      if (!known.has(from) || !known.has(to)) return;
      covered.add(`${from}->${to}`);
      const key = `${from}->${to}->${edge.kind}`;
      if (seen.has(key)) return;
      seen.add(key);
      edges.push({
        from,
        to,
        kind: edge.kind,
        label: edge.label ?? undefined,
        condition: edge.condition ?? undefined,
      });
    });
    /* 编译边没覆盖到的节点对，补上依赖推导的纯 flow 线 */
    nodeEdges.forEach((edge) => {
      if (covered.has(`${edge.from}->${edge.to}`)) return;
      if (!known.has(edge.from) || !known.has(edge.to)) return;
      edges.push(edge);
    });
    return edges;
  }, [planEdges, nodeEdges, orderedNodeCards]);

  /* 图例只列当前图里真有的家族：空家族不占位置 */
  const graphFamilies = useMemo<NodeFamily[]>(() => {
    const seen = new Set<NodeFamily>();
    orderedNodeCards.forEach((card) => seen.add(nodeFamily(card.typeKey, card.roleKey)));
    return FAMILY_ORDER.filter((family) => seen.has(family));
  }, [orderedNodeCards]);
  /* 节点卡与任务卡各用一套坐标：节点卡的 key 以 ``node:`` 开头，
     老的任务坐标不会被套到节点上（否则卡片会散落到奇怪的位置）。 */
  const nodeLayout = useMemo(
    () => Object.fromEntries(Object.entries(layout).filter(([key]) => key.startsWith("node:"))),
    [layout],
  );
  /* 新建的节点默认落在 agent.task；建完直接把抽屉打开，类型选择器就在最上面，
     省得再点一次卡片才知道新节点是什么类型。 */
  async function addNode() {
    const node = await api.createPlanNode(planId, { name: "新节点" });
    await nodeQuery.refetch();
    setSelectedUid(`node:${node.node_uid}`);
    setSheet("node");
  }
  async function renameNode(uid: string, name: string) {
    await api.patchPlanNode(planId, uid, { name });
    await nodeQuery.refetch();
  }

  /* 「工作流监视」是粗颗粒度视图：一张卡 = 一个阶段，卡只报完成度与聚合状态。
     细到任务、可拖拽连线的图在「编排图表」里。
     聚合口径与运行页共用 stage-view，避免同一个阶段在两页显示成两种颜色。 */
  const stageCells = useMemo<StageCell[]>(
    () =>
      graphColumns.map((column) => ({
        key: column.key,
        index: column.index,
        title: column.title || `阶段 ${column.index}`,
        subtitle: column.title,
        tones: column.tasks.map<MemberTone>((task) => (task.tone === "stop" ? "idle" : task.tone)),
        done: column.tasks.filter((task) => task.tone === "ok").length,
        total: column.tasks.length,
      })),
    [graphColumns],
  );

  const stageNodes = useMemo<CanvasNode[]>(
    () => buildStageNodes(stageCells, { unit: "任务" }),
    [stageCells],
  );

  const stageEdges = useMemo<CanvasEdge[]>(
    () =>
      buildStageEdges(
        graphColumns.flatMap((column) =>
          column.tasks.map((task) => ({ uid: task.uid, stage: column.key, deps: task.deps })),
        ),
      ),
    [graphColumns],
  );

  const saveLayout = useMutation({
    mutationFn: (positions: Record<string, Point>) => api.savePlanLayout(planId, positions),
    onError: (error: Error) => notify("bad", `布局保存失败：${error.message}`),
  });

  /* 图上新建一条连线：走编译边接口（带 kind）。RunPage 复用画布时只给 deps，
     但这里的目标是节点级编排，node:N1 → N1 的转换在下面 connectNodes 统一做。 */
  const connectEdge = useMutation({
    mutationFn: (edge: { from: string; to: string; kind: PlanEdgeKind }) =>
      api.addPlanEdge(planId, { from_node: edge.from, to_node: edge.to, kind: edge.kind }),
    onSuccess: (_result, edge) => {
      notify("ok", `已建立 ${edge.kind.toUpperCase()} 连线 ${edge.from} → ${edge.to}`);
      void client.invalidateQueries({ queryKey: ["plan-edges", planId] });
      refreshAll();
      scheduleValidate();
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  /* ---------- 图改动的撤销栈 ----------
     只回滚「边 / 节点属性 / 依赖」这三类可重放操作，栈上限 20 条。
     删节点不进栈：uid 由后端重建，撤销会得到一个同名不同 id 的新节点，
     看着像撤销实际把引用全断了，不如不做（画布和面板都写明了这一点）。 */
  type UndoEntry = { label: string; run: () => Promise<void> };
  const undoStack = useRef<UndoEntry[]>([]);
  const [undoCount, setUndoCount] = useState(0);
  const undoing = useRef(false);
  const undoRef = useRef<() => void>(() => {});

  function pushUndo(entry: UndoEntry) {
    undoStack.current = [...undoStack.current.slice(-19), entry];
    setUndoCount(undoStack.current.length);
  }

  async function undoLast() {
    if (undoing.current || readOnly) return;
    const entry = undoStack.current[undoStack.current.length - 1];
    if (!entry) {
      notify("bad", "没有可撤销的图改动");
      return;
    }
    undoing.current = true;
    try {
      await entry.run();
      undoStack.current = undoStack.current.slice(0, -1);
      setUndoCount(undoStack.current.length);
      notify("ok", `已撤销：${entry.label}`);
      void client.invalidateQueries({ queryKey: ["plan-edges", planId] });
      void client.invalidateQueries({ queryKey: ["plan-nodes", planId] });
      refreshAll();
      scheduleValidate();
    } catch (error) {
      notify("bad", `撤销失败：${(error as Error).message}`);
    } finally {
      undoing.current = false;
    }
  }
  undoRef.current = () => {
    void undoLast();
  };

  /* Ctrl/⌘+Z 撤销最近一次图改动：输入框里不拦（那是文本撤销） */
  useEffect(() => {
    function onUndoKey(event: KeyboardEvent) {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "z") return;
      const target = event.target as HTMLElement | null;
      const tag = target?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target?.isContentEditable) return;
      event.preventDefault();
      undoRef.current();
    }
    window.addEventListener("keydown", onUndoKey);
    return () => window.removeEventListener("keydown", onUndoKey);
  }, []);

  /* A 节点下所有任务 → B 节点下所有任务：能删的依赖全删，返回删成功的对。
     画布上「依赖推导出来的线」是 task.deps 推的（见 nodeEdges），拿不到它的 id，
     只能按端点两两试删；本来就没依赖的那几对会 404，直接跳过。 */
  async function dropTaskDepsBetween(fromNode: string, toNode: string) {
    const sources = planNodes.find((node) => node.node_uid === fromNode)?.task_uids ?? [];
    const targets = planNodes.find((node) => node.node_uid === toNode)?.task_uids ?? [];
    const removed: { source: string; target: string }[] = [];
    /* 一对节点底下可能各有几十个任务，两两试删会打出上百个 404：
       最多试 36 对，够覆盖常见的 3×3 以内编排，剩下的等 Compile 重建。 */
    let attempts = 0;
    for (const target of targets) {
      for (const source of sources) {
        if (attempts >= 36) return removed;
        attempts += 1;
        try {
          await api.removePlanDep(planId, source, target);
          removed.push({ source, target });
        } catch {
          /* 这对任务本来就没依赖：跳过，不打断整批 */
        }
      }
    }
    return removed;
  }

  /* 删一条连线：编译边按 kind 精确删（同一对节点可以并存 flow + rework）；
     没有编译边时说明这根线是任务依赖推导出来的，就去删底层依赖。
     先做本地乐观更新（线立刻消失），失败回滚并刷一次真数据兜底。 */
  async function removeGraphEdge(from: string, to: string, kind?: PlanEdgeKind) {
    if (readOnly) return;
    const fromNode = from.startsWith("node:") ? from.slice(5) : from;
    const toNode = to.startsWith("node:") ? to.slice(5) : to;
    const matched = planEdges.filter(
      (edge) =>
        edge.from_node === fromNode &&
        edge.to_node === toNode &&
        (!kind || edge.kind === kind),
    );
    if (matched.length === 0) {
      const removed = await dropTaskDepsBetween(fromNode, toNode);
      if (removed.length === 0) {
        notify("bad", "这条线来自任务依赖，但没找到可删的依赖；试试先 Compile 成编排边");
        return;
      }
      notify("ok", `已删除 ${removed.length} 条任务依赖 ${fromNode} → ${toNode}`);
      pushUndo({
        label: `${fromNode} → ${toNode} 的任务依赖`,
        run: async () => {
          for (const item of removed) await api.addPlanDep(planId, item.source, item.target);
        },
      });
      refreshAll();
      scheduleValidate();
      return;
    }
    const cacheKey = ["plan-edges", planId] as const;
    const before = client.getQueryData<PlanEdges>(cacheKey);
    client.setQueryData<PlanEdges>(cacheKey, (current) =>
      current
        ? {
            ...current,
            total: Math.max(0, current.total - matched.length),
            items: current.items.filter(
              (edge) =>
                !matched.some(
                  (hit) =>
                    hit.from_node === edge.from_node &&
                    hit.to_node === edge.to_node &&
                    hit.kind === edge.kind,
                ),
            ),
          }
        : current,
    );
    try {
      for (const edge of matched) {
        await api.removePlanEdge(planId, fromNode, toNode, edge.kind);
      }
      /* 顺手清掉同一对节点的任务依赖：不清的话依赖线会立刻把删掉的边补回来，
         用户看到的就是「点了 × 线还在」。清不掉不算失败。 */
      let depRemoved: { source: string; target: string }[] = [];
      try {
        depRemoved = await dropTaskDepsBetween(fromNode, toNode);
      } catch {
        depRemoved = [];
      }
      notify(
        "ok",
        `已删除 ${matched.length} 条连线 ${fromNode} → ${toNode}` +
          (depRemoved.length > 0 ? `，同时清掉 ${depRemoved.length} 条任务依赖` : ""),
      );
      pushUndo({
        label: `${fromNode} → ${toNode} 的 ${matched.length} 条连线`,
        run: async () => {
          for (const edge of matched) {
            await api.addPlanEdge(planId, {
              from_node: edge.from_node,
              to_node: edge.to_node,
              kind: edge.kind,
              label: edge.label,
              condition: edge.condition,
            });
          }
          for (const item of depRemoved) await api.addPlanDep(planId, item.source, item.target);
        },
      });
      void client.invalidateQueries({ queryKey: cacheKey });
      refreshAll();
      scheduleValidate();
    } catch (error) {
      if (before) client.setQueryData(cacheKey, before);
      notify("bad", `删除连线失败：${(error as Error).message}`);
      void client.invalidateQueries({ queryKey: cacheKey });
    }
  }

  /* 画布上把 A 的把手拖到 B：节点 uid 去掉 node: 前缀再落库，
     同一对节点已经有线就不重复建（后端会回 409）。 */
  function connectNodes(from: string, to: string) {
    if (readOnly || from === to) return;
    const fromNode = from.startsWith("node:") ? from.slice(5) : from;
    const toNode = to.startsWith("node:") ? to.slice(5) : to;
    const exists = graphEdges.some((edge) => edge.from === from && edge.to === to);
    if (exists) {
      notify("bad", `${fromNode} → ${toNode} 已经有连线了`);
      return;
    }
    connectEdge.mutate({ from: fromNode, to: toNode, kind: "flow" });
  }

  /* 就地编辑节点：先乐观改缓存（标题/类型/描述立刻反映到卡片和右侧详情），
     失败回滚；成功后失效节点与计划缓存，让计数、阶段统计、校验都重算。 */
  async function saveNodeEdit(uid: string, patch: NodeEditPatch) {
    if (readOnly) throw new Error("计划已提交或归档，节点只读");
    const nodeUid = uid.startsWith("node:") ? uid.slice(5) : uid;
    const cacheKey = ["plan-nodes", planId, taskFingerprint] as const;
    const before = client.getQueryData<PlanNodes>(cacheKey);
    const prev = before?.items.find((node) => node.node_uid === nodeUid);
    client.setQueryData<PlanNodes>(cacheKey, (current) =>
      current
        ? {
            ...current,
            items: current.items.map((node) =>
              node.node_uid === nodeUid
                ? {
                    ...node,
                    name: patch.title ?? node.name,
                    type_key: patch.typeKey ?? node.type_key,
                    ...(patch.roleKey !== undefined ? { role_key: patch.roleKey || null } : {}),
                    ...(patch.description !== undefined ? { description: patch.description } : {}),
                  }
                : node,
            ),
          }
        : current,
    );
    try {
      await api.patchPlanNode(planId, nodeUid, {
        name: patch.title,
        type_key: patch.typeKey,
        role_key: patch.roleKey,
        description: patch.description,
      });
      notify("ok", `已更新节点 ${nodeUid}`);
      if (prev) {
        pushUndo({
          label: `${nodeUid} 的属性`,
          run: () =>
            api
              .patchPlanNode(planId, nodeUid, {
                name: prev.name,
                type_key: prev.type_key,
                role_key: prev.role_key ?? "",
                description: prev.description ?? "",
              })
              .then(() => undefined),
        });
      }
      void client.invalidateQueries({ queryKey: ["plan-nodes", planId] });
      void client.invalidateQueries({ queryKey: ["plan"] });
      void client.invalidateQueries({ queryKey: ["plan-phases", planId] });
      scheduleValidate();
    } catch (error) {
      if (before) client.setQueryData(cacheKey, before);
      notify("bad", `节点保存失败：${(error as Error).message}`);
      throw error;
    }
  }

  /* 批量删节点：后端在节点下还挂任务时会拒绝，所以逐个别删、统计成败，
     不让一个失败把整批回滚掉（用户框选十张卡，能删几张是几张）。 */
  async function deleteNodes(uids: string[]) {
    if (readOnly || uids.length === 0) return;
    const plain = uids.map((uid) => (uid.startsWith("node:") ? uid.slice(5) : uid));
    const failed: string[] = [];
    let done = 0;
    for (const uid of plain) {
      try {
        await api.deletePlanNode(planId, uid);
        done += 1;
      } catch {
        failed.push(uid);
      }
    }
    if (done === 0) {
      notify("bad", `没删掉：${failed.join("、")} 下面还挂着任务，先移走任务再删节点`);
      return;
    }
    notify(
      failed.length ? "bad" : "ok",
      failed.length
        ? `已删 ${done} 个节点；${failed.join("、")} 有任务，未删`
        : `已删除 ${done} 个节点`,
    );
    setSelectedUid((current) =>
      current && plain.includes(current.startsWith("node:") ? current.slice(5) : current) ? null : current,
    );
    if (sheet === "node") setSheet("none");
    refreshAll();
    scheduleValidate();
  }

  const quickPatch = useMutation({    mutationFn: (patch: Record<string, unknown>) => {
      if (!selectedUid) throw new Error("未选中节点");
      return api.patchPlanTask(planId, selectedUid, patch);
    },
    onSuccess: () => {
      notify("ok", "已更新节点设置");
      refreshAll();
      scheduleValidate();
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  /* 换节点类型就是换 PATCH 的 type_key：后端会重算默认角色，
     显式指定过角色的节点不动（role_explicit），所以这里不碰 role_key。 */
  const switchNodeType = useMutation({
    mutationFn: (vars: { nodeUid: string; typeKey: string }) =>
      api.patchPlanNode(planId, vars.nodeUid, { type_key: vars.typeKey }),
    onSuccess: (_saved, vars) => {
      const type = (nodeTypesQuery.data?.items ?? []).find((item) => item.type_key === vars.typeKey);
      notify("ok", `节点类型已切到 ${type?.name ?? vars.typeKey}`);
      void client.invalidateQueries({ queryKey: ["plan-nodes", planId] });
      void client.invalidateQueries({ queryKey: ["plan-node-role", planId, vars.nodeUid] });
      refreshAll();
      scheduleValidate();
    },
    onError: (error: Error) => notify("bad", `换类型失败：${error.message}`),
  });

  const focusUids = useMemo<string[] | null>(() => {
    if (!focusSection || !coverage) return null;
    const section = coverage.sections.find((item) => item.key === focusSection);
    return section && section.tasks.length > 0 ? section.tasks : null;
  }, [focusSection, coverage]);

  const highlight = useMemo<Set<string> | null>(() => {
    if (focusUids && focusUids.length > 0) return new Set(focusUids);
    if (!selectedUid) return null;
    const known = new Set(tasks.map((task) => task.task_uid));
    if (!known.has(selectedUid)) return null;
    const children = new Map<string, string[]>();
    tasks.forEach((task) => {
      task.deps.forEach((dep) => {
        const bucket = children.get(dep) ?? [];
        bucket.push(task.task_uid);
        children.set(dep, bucket);
      });
    });
    const seen = new Set<string>([selectedUid]);
    const walk = (pick: (uid: string) => string[]) => {
      const stack = [selectedUid];
      while (stack.length > 0) {
        const current = stack.pop() as string;
        pick(current).forEach((uid) => {
          if (!seen.has(uid) && known.has(uid)) {
            seen.add(uid);
            stack.push(uid);
          }
        });
      }
    };
    walk((uid) => tasks.find((task) => task.task_uid === uid)?.deps ?? []);
    walk((uid) => children.get(uid) ?? []);
    return seen;
  }, [selectedUid, tasks, focusUids]);

  const depOptions = useMemo(
    () => tasks
      .filter((task) => task.task_uid !== selectedUid && !draft?.deps.includes(task.task_uid))
      .map((task) => ({ uid: task.task_uid, title: task.title })),
    [tasks, selectedUid, draft],
  );

  const activityItems = activityQuery.data?.items ?? [];
  const snapshotRows = snapshotsQuery.data?.items ?? [];

  /* ---------- feedback ---------- */

  const notify = (tone: "ok" | "bad", text: string) => {
    setNote({ tone, text });
    if (noteTimer.current) window.clearTimeout(noteTimer.current);
    noteTimer.current = window.setTimeout(() => setNote(null), 6000);
  };

  /* 一帧只提交一次：把 ref 里的全文交给 state，滚动 effect 依旧跟着 genText 走。 */
  const flushGenText = useCallback(() => {
    genFlushRef.current = null;
    setGenText(genBufRef.current);
  }, []);

  /* 清空要连待提交的帧一起撤掉，否则取消后还会有一帧把旧尾巴补回来。 */
  const resetGenText = useCallback(() => {
    if (genFlushRef.current !== null) {
      window.cancelAnimationFrame(genFlushRef.current);
      genFlushRef.current = null;
    }
    genBufRef.current = "";
    setGenText("");
  }, []);

  /* ---------- effects ---------- */

  useEffect(() => subscribePlan(planId, (event) => {
    if (event.type === "plan_token") {
      const chunk = typeof event.payload.token === "string" ? event.payload.token : "";
      if (chunk) {
        genBufRef.current += chunk;
        if (genFlushRef.current === null) {
          genFlushRef.current = window.requestAnimationFrame(flushGenText);
        }
      }
      return;
    }
    if (event.type === "plan_generated") {
      resetGenText();
      /* 生成结束就顺手编译一次图：节点与「非串行」的边（扇出 / 汇合 / 返工 / 驳回）
         都是编译产出的，不编译就只有依赖推导出来的直线。失败不挡生成结果。 */
      void api
        .compilePlan(planId, { force: true })
        .then(() => {
          void client.invalidateQueries({ queryKey: ["plan-nodes", planId] });
          void client.invalidateQueries({ queryKey: ["plan-edges", planId] });
        })
        .catch(() => undefined);
      void client.invalidateQueries({ queryKey: ["plan", planId] });
      void client.invalidateQueries({ queryKey: ["plans"] });
      return;
    }
    resetGenText();
    setNote({ tone: "bad", text: "生成失败，查看计划错误信息" });
    void client.invalidateQueries({ queryKey: ["plan", planId] });
  }), [planId, client, flushGenText, resetGenText]);

  useEffect(() => {
    const node = streamRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [genText]);

  useEffect(() => {
    if (!selectedUid && tasks.length > 0) setSelectedUid(tasks[0].task_uid);
  }, [selectedUid, tasks]);

  useEffect(() => () => {
    if (noteTimer.current) window.clearTimeout(noteTimer.current);
    if (validateTimer.current) window.clearTimeout(validateTimer.current);
    /* 离场时撤掉未提交的帧，否则回调落在已卸载组件上。 */
    if (genFlushRef.current !== null) window.cancelAnimationFrame(genFlushRef.current);
  }, []);

  /* ---------- mutations ---------- */

  function refreshAll() {
    void client.invalidateQueries({ queryKey: ["plan", planId] });
    void client.invalidateQueries({ queryKey: ["plan-phases"] });
    void client.invalidateQueries({ queryKey: ["plan-nodes", planId] });
    void client.invalidateQueries({ queryKey: ["plan-activity"] });
    void client.invalidateQueries({ queryKey: ["plan-snapshots", planId] });
    void client.invalidateQueries({ queryKey: ["plan-edges", planId] });
    void client.invalidateQueries({ queryKey: ["plans"] });
  }

  function scheduleValidate() {
    if (validateTimer.current) window.clearTimeout(validateTimer.current);
    validateTimer.current = window.setTimeout(async () => {
      try {
        await api.validatePlan(planId);
        void client.invalidateQueries({ queryKey: ["plan", planId] });
        void client.invalidateQueries({ queryKey: ["plan-phases"] });
        void client.invalidateQueries({ queryKey: ["plan-activity"] });
      } catch (error) {
        notify("bad", (error as Error).message);
      }
    }, 400);
  }

  async function validateNow() {
    if (!planId) return;
    setBusy("validate");
    try {
      const next = await api.validatePlan(planId);
      notify("ok", next.snapshot?.validation.ok ? "校验通过" : "校验完成，仍有问题");
      refreshAll();
    } catch (error) {
      notify("bad", (error as Error).message);
    } finally {
      setBusy(null);
    }
  }

  const generate = useMutation({
    mutationFn: () => api.generatePlan(planId),
    onSuccess: () => {
      setSelectedUid(null);
      resetGenText();
      notify("ok", "已开始生成");
      refreshAll();
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  /* 「Compile」：把节点编排重新编译成非串行的图（扇出 / 汇合 / 返工 / 驳回）。
     force = 即使已经算过也重算：用户按这颗按钮就是想重排一次。 */
  const compileGraph = useMutation({
    mutationFn: () => api.compilePlan(planId, { force: true }),
    onSuccess: (result) => {
      notify("ok", `已编译图 · ${result.nodes} 个节点 / ${result.edges} 条边`);
      void client.invalidateQueries({ queryKey: ["plan-nodes", planId] });
      void client.invalidateQueries({ queryKey: ["plan-edges", planId] });
      void client.invalidateQueries({ queryKey: ["plan", planId] });
    },
    onError: (error: Error) => notify("bad", `编译失败：${error.message}`),
  });

  const cancel = useMutation({
    mutationFn: () => api.cancelPlan(planId),
    onSuccess: () => {
      notify("ok", "已取消生成");
      void client.invalidateQueries({ queryKey: ["plan", planId] });
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  const archive = useMutation({
    mutationFn: () => api.archivePlan(planId),
    onSuccess: () => {
      notify("ok", "计划已归档");
      refreshAll();
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  const restore = useMutation({
    mutationFn: (version: number) => api.restorePlanSnapshot(planId, version),
    onSuccess: (_data, version) => {
      setRestoreTarget(null);
      notify("ok", `已恢复到 v${version}`);
      refreshAll();
      scheduleValidate();
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  const commit = useMutation({
    mutationFn: (mode: "save" | "run") => api.commitPlan(
      planId,
      mode,
      mode === "run" ? commitBudget : null,
      mode === "run" ? commitReview : false,
      mode === "run" ? commitAccept : false,
    ),
    onSuccess: (result, mode) => {
      setSheet("none");
      notify(
        "ok",
        mode === "run"
          ? `已提交并创建运行${result.run_id ? ` ${result.run_id}` : ""}`
          : "已保存为已提交计划",
      );
      refreshAll();
    },
    onError: (error: Error) => notify("bad", error.message),
  });

  async function saveTask() {
    if (!selected || !draft) return;
    const title = draft.title.trim();
    if (!title) {
      notify("bad", "标题不能为空");
      return;
    }
    setBusy("save");
    try {
      /* version_note 跟着内容一起提交：后端只在内容真有变化时升版并留档，
         所以「打开抽屉点了保存」不会刷出一个空版本。 */
      const saved = await api.patchPlanTask(planId, selected.task_uid, {
        title,
        description: draft.description.trim(),
        deps: draft.deps,
        design_section: draft.section,
        acceptance: draft.acceptance.split("\n").map((line) => line.trim()).filter(Boolean),
        role_key: draft.role,
        effort: draft.effort,
        priority: draft.priority,
        version_note: draft.note.trim() || null,
      });
      setSheet("none");
      setDraft(null);
      notify(
        "ok",
        saved.version > selected.version
          ? `已保存 ${selected.task_uid} · v${saved.version_label}`
          : `已保存 ${selected.task_uid}，内容没变，未升版`,
      );
      refreshAll();
      /* 版本变了，浮层里那份历史也就旧了 */
      void client.invalidateQueries({ queryKey: ["task-versions", planId] });
      scheduleValidate();
    } catch (error) {
      notify("bad", (error as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function createTask() {
    if (!plan) return;
    setBusy("create");
    try {
      const created = await api.createPlanTask(planId, {
        title: "新任务",
        description: "补充任务描述与验收标准。",
        deps: [],
        design_section: plan.sections[0]?.title ?? "",
        acceptance: [],
        role_key: "dev",
        effort: "M",
        priority: "P1",
      });
      setSelectedUid(created.task_uid);
      notify("ok", `已新增 ${created.task_uid}`);
      refreshAll();
      scheduleValidate();
    } catch (error) {
      notify("bad", (error as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function deleteTask() {
    if (!selected) return;
    setBusy("delete");
    try {
      const result = await api.deletePlanTask(planId, selected.task_uid);
      notify("ok", `已删除 ${selected.task_uid}，解除 ${result.removed_from.length} 处依赖`);
      setSelectedUid(null);
      setDraft(null);
      setSheet("none");
      setConfirmDelete(false);
      refreshAll();
      scheduleValidate();
    } catch (error) {
      notify("bad", (error as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function addDependency(source: string) {
    if (!selected || !source) return;
    setBusy("dep");
    try {
      await api.addPlanDep(planId, source, selected.task_uid);
      setDepPick("");
      refreshAll();
      scheduleValidate();
    } catch (error) {
      notify("bad", (error as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function removeDependency(source: string) {
    if (!selected) return;
    setBusy("dep");
    try {
      await api.removePlanDep(planId, source, selected.task_uid);
      refreshAll();
      scheduleValidate();
    } catch (error) {
      notify("bad", (error as Error).message);
    } finally {
      setBusy(null);
    }
  }

  /* ---------- sheet openers ---------- */

  function openTaskSheet() {
    if (!selected || locked) return;
    setDraft(draftOf(selected));
    setConfirmDelete(false);
    setDepPick("");
    setSheet("task");
  }

  function openCommit() {
    if (!plan) return;
    const budget = plan.budget_tokens && plan.budget_tokens >= 10_000 ? plan.budget_tokens : 400_000;
    setCommitBudget(budget);
    setCommitMode(tasks.length > 0 ? "run" : "save");
    setSheet("commit");
  }

  function pickTask(uid: string) {
    setSelectedUid(uid);
    setDraft(null);
  }

  /* 点版本徽标 → 版本历史浮层；先预选点开的那一版，打开就有内容可看 */
  /* 只带 uid：打开时按「当前版」自动定位，徽标不需要知道序号 */
  function openTaskVersions(uid: string) {
    setVerUid(uid);
    setVerPick(null);
  }

  function closeTaskVersions() {
    setVerUid(null);
    setVerPick(null);
  }

  /* 双击节点 / 点「编辑任务」→ 右侧抽屉（单栏布局里靠它编辑） */
  function openTaskByUid(uid: string | null) {
    if (!uid || locked) return;
    const hit = tasks.find((task) => task.task_uid === uid);
    if (!hit) return;
    setSelectedUid(uid);
    setDraft(draftOf(hit));
    setConfirmDelete(false);
    setDepPick("");
    setSheet("task");
  }

  /* ---------- 节点资源分配 ---------- */

  /* 团队配置是 session 级入口：一次配完当前计划的所有节点，所以打开时
     不带任何节点定位；面板内部点某一行再由 onTargetChange 回传高亮。 */
  function openPanel() {
    setAssignUid(null);
    setTeamPanelOpen(true);
  }

  function closeAssign() {
    setTeamPanelOpen(false);
    setAssignUid(null);
  }


  function toggleSection(key: string) {
    if (focusSection === key) {
      setFocusSection(null);
      return;
    }
    setFocusSection(key);
    const section = coverage?.sections.find((item) => item.key === key);
    if (section && section.tasks.length > 0) setSelectedUid(section.tasks[0]);
  }

  /* ---------- early states ---------- */

  if (!planId) {
    return (
      <Shell>
        <PageHeader eyebrow="计划" title="缺少计划 ID" sub="地址里没有 /plans/:planId" />
        <div className="mc-plan-body">
          <div className="mc-plan-left">
            <div className="mc-plan-sec">
              <Empty
                icon="plans"
                title="没有可打开的计划"
                hint="从计划列表进入，或检查地址栏。"
                action={<Btn onClick={() => navigate("/plans")}>返回计划列表</Btn>}
              />
            </div>
          </div>
        </div>
        <div className="mc-plan-foot"><span>缺少计划 ID</span></div>
      </Shell>
    );
  }

  if (planQuery.isPending || (!detail && planQuery.isFetching)) {
    return (
      <Shell>
        <PageHeader
          title="加载计划…"
          facts={<span>读取任务与快照</span>}
          right={<IconButton icon="refresh" label="刷新" onClick={() => void planQuery.refetch()} />}
        />
        <div className="mc-plan-body">
          <div className="mc-plan-left">
            <div className="mc-plan-skel">
              {[0, 1, 2, 3, 4, 5].map((row) => (
                <div className="mc-plan-skel-row" key={row}>
                  <span className="mc-skel" style={{ height: 10 }} />
                  <span className="mc-skel" style={{ height: 10 }} />
                  <span className="mc-skel" style={{ height: 10 }} />
                </div>
              ))}
            </div>
          </div>
        </div>
        <div className="mc-plan-foot"><span>读取中…</span></div>
      </Shell>
    );
  }

  if (planQuery.isError || !plan || !detail) {
    const message = planQuery.error instanceof Error ? planQuery.error.message : "计划加载失败";
    return (
      <Shell>
        <PageHeader
          title="计划加载失败"
          facts={<span>GET /plans/{planId}</span>}
          right={<IconButton icon="back" label="返回计划列表" onClick={() => navigate("/plans")} />}
        />
        <div className="mc-plan-body">
          <div className="mc-plan-left">
            <div className="mc-plan-sec">
              <div className="mc-plan-errbar">
                <Icon name="alert" size={13} />
                <span><b>错误</b>{message}</span>
              </div>
              <div className="mc-plan-insp-actions">
                <Btn primary onClick={() => void planQuery.refetch()}>重试</Btn>
                <Btn onClick={() => navigate("/plans")}>返回列表</Btn>
              </div>
            </div>
          </div>
        </div>
        <div className="mc-plan-foot"><span>请求失败</span></div>
      </Shell>
    );
  }

  /* ---------- status bar copy ---------- */

  const statusLine = (() => {
    if (generating) return "生成中，正在接收 PM 输出…";
    if (empty) return "还没有任务：先点「生成任务」让 PM 拆解设计章节。";
    if (!snapshot) return "尚无快照：生成完成后会自动落一版。";
    if (!snapshot.validation.ok) return `校验未通过：${errors.length} 个问题，右侧可跳到对应任务。`;
    if (plan.status === "committed") return plan.run_id ? "已提交并创建运行。" : "已提交为计划快照。";
    if (plan.status === "archived") return "已归档，只读。";
    if (plan.status === "editing") return "编辑中：改动会自动校验。";
    return "校验通过，可提交计划。";
  })();

  /* 阶段/任务数由画布派生（canvasNodes/stageNodes），页头不再承载库存数字。 */
  /* 进度面板：完成数取「校验通过」的任务（无 run 时这是唯一可核实的完成信号）。 */
  const flatGraphTasks = graphColumns.flatMap((column) => column.tasks);
  const doneCount = flatGraphTasks.filter((task) => task.tone === "ok").length;
  const donePct = flatGraphTasks.length ? Math.round((doneCount / flatGraphTasks.length) * 100) : 0;
  const runNodes = tasks.length + 1 + (commitReview ? 1 : 0) + (commitAccept ? 1 : 0);
  const budgetValid = commitBudget >= 10_000 && commitBudget <= 20_000_000;
  const activityVisible = showAllActivity ? activityItems : activityItems.slice(0, 8);

  return (
    <Shell>
      <PageHeader
        title={plan.product_name || "未命名计划"}
        facts={(
          <>
            <span className="mc-run-status">
              <Dot tone={PLAN_TONE[plan.status] ?? "idle"} />
              {STATUS_LABEL[plan.status]}
            </span>
            <SnapshotPicker
              items={snapshotsQuery.data?.items ?? []}
              current={snapshot?.version ?? 0}
              viewing={viewing}
              onSelect={setViewing}
              onReset={() => setViewing(null)}
            />
            <span title={absTime(plan.updated_at)}>更新于 {relTime(plan.updated_at)}</span>
          </>
        )}
        right={(
          <div className="mc-plan-tools">
            <IconButton icon="back" label="返回计划列表" onClick={() => navigate("/plans")} />
            <IconButton
              icon="refresh"
              label="刷新"
              onClick={() => void planQuery.refetch()}
            />
            <IconButton icon="file" label="设计来源" onClick={() => setSheet("source")} />
            <Btn onClick={openTaskSheet} disabled={locked || !selected}>
              编辑任务
            </Btn>
            <Btn onClick={() => void validateNow()} disabled={busy === "validate" || empty}>
              <Icon name="bolt" size={12} />校验
            </Btn>
            {/* 团队配置只有这一个入口：就地打开面板，一次配完当前计划的全部节点 */}
            <Btn onClick={openPanel}>团队配置</Btn>
            {generating ? (
              <Btn onClick={() => cancel.mutate()} disabled={cancel.isPending}>
                <Icon name="stop" size={12} />取消生成
              </Btn>
            ) : !locked ? (
              <Btn primary={empty} onClick={() => generate.mutate()} disabled={generate.isPending}>
                <Icon name="bolt" size={12} />{tasks.length > 0 ? "重新生成" : "生成任务"}
              </Btn>
            ) : null}
            {plan.run_id ? (
              <Btn onClick={() => navigate(`/plans/${planId}?run=${plan.run_id}`)}>
                <Icon name="play" size={12} />打开运行
              </Btn>
            ) : null}
            {canCommit ? (
              <Btn primary onClick={openCommit}>
                <Icon name="check" size={12} />提交计划
              </Btn>
            ) : null}
            {!locked ? (
              <IconButton
                icon="trash"
                label="归档计划"
                onClick={() => archive.mutate()}
                disabled={archive.isPending}
              />
            ) : null}
          </div>
        )}
      />

      {readOnly ? (
        <div className="mc-plan-runbar is-idle">
          <Icon name="layers" size={12} />
          <b className="mc-plan-runbar-title">正在查看 v{viewing}</b>
          <span className="mc-plan-runbar-meta">
            {snapViewQuery.isLoading
              ? "载入该版本…"
              : `${past?.is_valid ? "校验通过" : "未通过校验"} · ${relTime(past?.created_at)} · 按该版章节分组`}
          </span>
          <span className="mc-plan-runbar-tools">
            <button
              type="button"
              className="mc-plan-link"
              onClick={() => setViewing(null)}
            >
              返回最新 v{snapshot?.version ?? 0}
            </button>
          </span>
        </div>
      ) : null}

      {overlayRunId ? (
        <div className={`mc-plan-runbar is-${overlayRun ? statusTone(overlayRun.status) : "idle"}`}>
          <Dot tone={overlayRun ? statusTone(overlayRun.status) : "idle"} />
          <b className="mc-plan-runbar-title">运行 {overlayRunId}</b>
          <span className="mc-plan-runbar-meta">
            {overlayRun
              ? `${RUN_STATUS_LABEL[overlayRun.status]} · ${phaseLabel(overlayRun.current_phase)} · ${
                  overlayRun.nodes_done ?? 0
                }/${overlayRun.nodes_total ?? 0} 节点`
              : overlayQuery.isError
                ? "运行不存在或已删除"
                : "载入中…"}
            {overlayRun?.plan_version ? ` · 来自 v${overlayRun.plan_version}` : " · 非编排产生"}
          </span>
          {runRunning ? (
            <span className="mc-plan-runbar-hint">运行中不能改图，先暂停</span>
          ) : runPaused ? (
            <span className="mc-plan-runbar-hint is-ok">已暂停，可以改图</span>
          ) : null}
          <span className="mc-plan-runbar-tools">
            {overlayRun && (runRunning || runPaused) ? (
              <button
                type="button"
                className="mc-plan-link is-strong"
                disabled={pauseRun.isPending || resumeRun.isPending}
                onClick={() => (runPaused ? resumeRun.mutate() : pauseRun.mutate())}
                title={runPaused ? "继续执行剩下的节点" : "在节点边界暂停，改完再继续"}
              >
                {pauseRun.isPending || resumeRun.isPending
                  ? "处理中…"
                  : runPaused
                    ? "继续运行"
                    : "暂停改图"}
              </button>
            ) : null}
            <button
              type="button"
              className="mc-plan-link"
              onClick={() => navigate(`/plans/${planId}`, { replace: true })}
            >
              退出运行态
            </button>
          </span>
        </div>
      ) : null}

      <div className="mc-plan-body">
        <aside className="mc-plan-rail" style={{ width: railW }}>
          <div className="mc-plan-rail-head">
            <div className="mc-plan-rail-headrow">
              <span className="mc-plan-rail-title">进度</span>
              <span className={`mc-plan-rail-pct${donePct === 100 ? " is-full" : donePct > 0 ? " is-part" : ""}`}>
                {donePct}%
              </span>
            </div>
            <div className="mc-plan-rail-track" role="progressbar" aria-valuenow={donePct} aria-valuemin={0} aria-valuemax={100}>
              <i style={{ width: `${donePct}%` }} />
            </div>
            <div className="mc-plan-rail-meta">
              {doneCount} / {tasks.length} 任务
            </div>
          </div>

          {empty ? (
            <div className="mc-plan-rail-empty">
              <Empty icon="file" title="还没有任务" hint="生成后按阶段列在这里。" />
            </div>
          ) : (
            <div className="mc-plan-rail-scroll">
              {graphColumns.map((column) => {
                const closed = closedPhases.includes(column.key);
                const phaseDone = column.tasks.filter((task) => task.tone === "ok").length;
                const phasePct = column.tasks.length
                  ? Math.round((phaseDone / column.tasks.length) * 100)
                  : 0;
                return (
                  <div className="mc-plan-rail-group" key={column.key}>
                    <button
                      type="button"
                      className={`mc-plan-rail-phase${closed ? " is-closed" : ""}`}
                      onClick={() =>
                        setClosedPhases((current) =>
                          current.includes(column.key)
                            ? current.filter((key) => key !== column.key)
                            : [...current, column.key],
                        )
                      }
                      aria-expanded={!closed}
                      title={column.title}
                    >
                      <Icon name={closed ? "right" : "down"} size={11} />
                      <span className="mc-plan-rail-name">阶段 {column.index}</span>
                      <span
                        className={`mc-plan-rail-count${
                          column.tasks.length > 0 && phasePct === 100
                            ? " is-full"
                            : phaseDone > 0
                              ? " is-part"
                              : ""
                        }`}
                      >
                        {phaseDone}/{column.tasks.length}
                        <span className="mc-plan-rail-count-pct">({phasePct}%)</span>
                      </span>
                    </button>

                    {closed ? null : (
                      <div className="mc-plan-rail-tasks">
                        {column.tasks.map((task) => {
                          const on = selectedUid === task.uid;
                          const versionLabel = versionOf.get(task.uid);
                          /* 完成 = 校验通过；进行中 = 运行中/等待人工（有运行数据时才出现）；其余算未完成 */
                          const markState =
                            task.tone === "ok"
                              ? "done"
                              : task.tone === "run" || task.tone === "wait"
                                ? "doing"
                                : "todo";
                          return (
                            <button
                              key={task.uid}
                              type="button"
                              className={[
                                "mc-plan-rail-task",
                                on ? "is-on" : "",
                                task.tone === "bad" ? "is-bad" : "",
                              ].join(" ").trim()}
                              onClick={() => pickTask(task.uid)}
                              title={`${task.uid} · ${task.title}`}
                            >
                              <TaskMark state={markState} />
                              <span className="mc-plan-rail-task-main">
                                <span className="mc-plan-rail-task-title">{task.title}</span>
                                <span className="mc-task-ver-meta">
                                  <span className="mc-plan-rail-task-meta">
                                    {task.uid} · {ROLE_LABEL[task.role]}
                                  </span>
                                  {versionLabel == null ? null : (
                                    <VersionBadge
                                      label={versionLabel}
                                      onOpen={() => openTaskVersions(task.uid)}
                                    />
                                  )}
                                </span>
                              </span>
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </aside>

        <SplitHandle
          orientation="v"
          label="调整进度栏宽度"
          onDelta={(delta) =>
            setRailW((current) => {
              const next = clamp(current + delta, 220, 520);
              writeSize("am.plan.railW", next);
              return next;
            })
          }
        />

        <div className="mc-plan-left">
          <div className="mc-plan-viewbar">
            <Tabs
              items={[
                { value: "tasks", label: "任务明细" },
                /* 计数一律取画布真正画出来的量：阶段 = 阶段卡数，任务 = 卡片数，
                   不再用 tasks.length，避免「tab 写 19、画布画 18」。 */
                { value: "flow", label: "工作流监视", count: stageNodes.length },
                { value: "activity", label: "具体活动", count: activityItems.length },
                { value: "graph", label: "编排图表", count: canvasNodes.length },
              ]}
              value={tab}
              onChange={setTab}
            />
            <div className="mc-plan-viewbar-meta">
              <span className="mc-plan-sec-note">
                {tab === "graph"
                  ? `${canvasEdges.length} 条依赖`
                  : tab === "flow"
                    ? `${stageEdges.length} 条阶段依赖`
                    : ""}
              </span>
              {tab === "graph" && focusSection ? (
                <button type="button" className="mc-plan-link" onClick={() => setFocusSection(null)}>
                  清除聚焦
                </button>
              ) : null}
              {tab === "graph" ? (
                <button
                  type="button"
                  className="mc-plan-link"
                  onClick={() => {
                    setLayoutDraft({});
                    saveLayout.mutate({});
                  }}
                  disabled={locked}
                >
                  重置排布
                </button>
              ) : null}
            </div>
          </div>

          {plan.error ? (
            <div className="mc-plan-errbar">
              <Icon name="alert" size={13} />
              <span><b>错误</b>{plan.error}</span>
            </div>
          ) : null}

          {tab === "tasks" ? (
            <section className="mc-plan-sec">
              {empty ? (
                <div className="mc-plan-empty">
                  <Empty
                    icon="file"
                    title="还没有任务"
                    hint="生成后每条任务一行，右侧的 v 号能翻它的历史版本。"
                  />
                </div>
              ) : (
                <div className="mc-plan-groups">
                  {graphColumns.map((column) => (
                    <div className="mc-plan-group" key={column.key}>
                      <div className="mc-plan-group-head">
                        <span className="mc-plan-group-index">
                          {String(column.index).padStart(2, "0")}
                        </span>
                        <span className="mc-plan-group-title">{column.title}</span>
                        <span className="mc-plan-group-meta">{column.tasks.length} 任务</span>
                      </div>
                      {column.tasks.map((task) => {
                        const on = selectedUid === task.uid;
                        const versionLabel = versionOf.get(task.uid);
                        return (
                          <button
                            key={task.uid}
                            type="button"
                            className={`mc-plan-row${on ? " is-on" : ""}`}
                            onClick={() => pickTask(task.uid)}
                            title={`${task.uid} · ${task.title} · ${ROLE_LABEL[task.role]} · ${EFFORT_LABEL[task.effort]} · ${task.priority}`}
                          >
                            <span className="mc-plan-row-uid">{task.uid}</span>
                            <span className="mc-plan-row-title">{task.title}</span>
                            <span className="mc-plan-row-meta">
                              {ROLE_LABEL[task.role]} · {task.priority}
                            </span>
                            <span className="mc-plan-row-pt">
                              {versionLabel == null ? null : (
                                <VersionBadge
                                  label={versionLabel}
                                  onOpen={() => openTaskVersions(task.uid)}
                                />
                              )}
                            </span>
                            <span
                              className={`mc-plan-mark${
                                task.tone === "bad" ? " is-bad" : task.tone === "ok" ? " is-ok" : ""
                              }`}
                            />
                          </button>
                        );
                      })}
                    </div>
                  ))}
                </div>
              )}
            </section>
          ) : null}

          {tab === "activity" ? (
            <section className="mc-plan-sec">
              <div className="mc-plan-empty">
                <Empty icon="clock" title="具体活动" hint="接口已就绪，活动内容待接入。" />
              </div>
            </section>
          ) : null}

          {tab === "flow" ? (
            <section className="mc-plan-sec">
              {empty ? (
                <div className="mc-plan-empty">
                  <Empty
                    icon="branch"
                    title="还没有任务"
                    hint="生成后这里按阶段汇总整条流水线。"
                  />
                </div>
              ) : (
                <div className="mc-plan-canvas-wrap">
                  <PlanCanvas
                    nodes={stageNodes}
                    edges={stageEdges}
                    selected={stageSel}
                    onSelect={(uid) => {
                      setStageSel(uid);
                      const key = uid ? stageKeyOf(uid) : null;
                      if (key) setClosedPhases((current) => current.filter((item) => item !== key));
                    }}
                    readonly
                    wrap={4}
                    emptyHint="还没有任务"
                  />
                </div>
              )}
            </section>
          ) : null}

          {tab === "graph" ? (
            <>
          {genText ? (
            <div className="mc-plan-sec">
              <div className="mc-plan-sec-head">
                <b className="mc-plan-sec-title">生成流</b>
                <span className="mc-plan-sec-note">{genText.length} 字</span>
              </div>
              <pre className="mc-plan-stream" ref={streamRef}>{genText}</pre>
            </div>
          ) : null}

          <section className="mc-plan-sec is-bare">

            {empty ? (
              <div className="mc-plan-empty">
                <Empty
                  icon="branch"
                  title="还没有任务"
                  hint="生成后每个设计阶段成一列，节点按阶段纵排，边是依赖。"
                  action={locked ? undefined : (
                    <Btn primary onClick={() => generate.mutate()} disabled={generate.isPending}>
                      生成任务
                    </Btn>
                  )}
                />
              </div>
            ) : (
              <>
                {/* 图例 + 边过滤：一行解决「这张卡是什么」「这条线是哪一类」两件事 */}
                <div className="mc-plan-gbar">
                  <span className="mc-plan-gbar-title">流程图</span>
                  <span className="mc-plan-gbar-group">
                    <span className="mc-plan-gbar-note">图例</span>
                    {graphFamilies.map((family) => (
                      <span className="mc-plan-gbar-fam" key={family}>
                        <i
                          className="mc-plan-gbar-famdot"
                          style={{ background: FAMILY_STYLE[family].accent }}
                        />
                        {FAMILY_STYLE[family].tag}
                      </span>
                    ))}
                  </span>
                  <span className="mc-plan-gbar-group">
                    <span className="mc-plan-gbar-note">连线</span>
                    {EDGE_KINDS.map((kind) => {
                      const on = !hiddenKinds.includes(kind);
                      return (
                        <button
                          key={kind}
                          type="button"
                          className={`mc-plan-gbar-kind${on ? "" : " is-off"}`}
                          aria-pressed={on}
                          onClick={() =>
                            setHiddenKinds((current) =>
                              current.includes(kind)
                                ? current.filter((item) => item !== kind)
                                : [...current, kind],
                            )
                          }
                        >
                          <i
                            className="mc-plan-gbar-kinddot"
                            style={{ background: EDGE_LOOK[kind].color }}
                          />
                          {kind.toUpperCase()}
                        </button>
                      );
                    })}
                  </span>
                  <span className="mc-plan-gbar-count">
                    {orderedNodeCards.length} nodes · {graphEdges.length} edges
                  </span>
                </div>
                <div className={`mc-plan-canvas-wrap${canvasFull ? " is-full" : ""}`}>
                  <PlanCanvas
                    nodes={orderedNodeCards}
                    edges={graphEdges}
                    runNodes={overlayRunId ? runBadges : undefined}
                    hiddenKinds={hiddenKinds}
                    positions={nodeLayout}
                    fitKey={canvasFull ? "full" : "inline"}
                    selected={selectedUid}
                    onSelect={(uid) => {
                      if (readOnly) return;
                      if (!uid) {
                        setSelectedUid(null);
                        setInspectUid(null);
                        if (sheet === "node") setSheet("none");
                        closeAssign();
                        return;
                      }
                      /* 画布里 Shift 多选后点中的那张卡就是主选中：右侧详情跟它走 */
                      setSelectedUid(uid);
                      if (sheet === "node") setSheet("none");
                      /* 运行态：单击节点直接打开运行检视（就是原来的运行页左栏） */
                      if (overlayRunId && uid.startsWith("node:")) {
                        setInspectUid(uid.slice("node:".length));
                      }
                    }}
                    onOpen={(uid) => {
                      if (readOnly) return;
                      /* 点卡片只在它下面展开/收起挂着的任务：配置是 session 级的事，
                         节点不再是配置入口，否则一碰卡片就被面板盖住画布。 */
                      setSelectedUid(uid);
                      if (sheet === "node") setSheet("none");
                      toggleNode(uid);
                    }}
                    onTaskOpen={(uid) => {
                      if (readOnly) return;
                      openTaskByUid(uid);
                    }}
                    onMove={(uid, point) => {
                      const previous = layout[uid];
                      const next = { ...layout, [uid]: point };
                      setLayoutDraft(next);
                      saveLayout.mutate(withLayoutStamp(next));
                      /* 拖动落点也进撤销栈：Ctrl+Z 把这张卡放回原位 */
                      if (previous && (previous.x !== point.x || previous.y !== point.y)) {
                        const before = { x: previous.x, y: previous.y };
                        pushUndo({
                          label: `${uid.replace(/^node:/, "")} 的位置`,
                          run: async () => {
                            const back = { ...layoutRef.current, [uid]: before };
                            setLayoutDraft(back);
                            await api.savePlanLayout(planId, withLayoutStamp(back));
                          },
                        });
                      }
                    }}
                    onConnect={connectNodes}
                    onEdgeDelete={removeGraphEdge}
                    onNodeEdit={saveNodeEdit}
                    onNodesDelete={deleteNodes}
                    onAddNode={addNode}
                    nodeTypes={nodeTypesQuery.data?.items ?? []}
                    roles={roleCatalogQuery.data?.roles ?? []}
                    readonly={locked}
                    toolbarExtra={
                      <>
                        {locked ? null : (
                          <>
                            <button
                              type="button"
                              className="mc-plan-canvas-full"
                              onClick={() => undoRef.current()}
                              disabled={undoCount === 0}
                              title="撤销最近一次图改动（Ctrl/⌘+Z）：删连线、节点属性、布局"
                            >
                              <Icon name="back" size={12} />
                              撤销{undoCount > 0 ? ` ${undoCount}` : ""}
                            </button>
                            <button
                              type="button"
                              className="mc-plan-canvas-compile"
                              onClick={() => compileGraph.mutate()}
                              disabled={compileGraph.isPending}
                              title="按这份计划编译节点与连线"
                            >
                              <Icon name="branch" size={12} />
                              {compileGraph.isPending ? "Compiling" : "Compile"}
                            </button>
                            <button type="button" className="mc-plan-canvas-full" onClick={addNode}>
                              <Icon name="plus" size={12} />
                              新建节点
                            </button>
                          </>
                        )}
                      <button
                        type="button"
                        className="mc-plan-canvas-full"
                        aria-pressed={canvasFull}
                        title={canvasFull ? "退出沉浸（Esc）" : "沉浸：整屏看编排"}
                        onClick={() => setCanvasFull((value) => !value)}
                      >
                        <Icon name={canvasFull ? "back" : "open"} size={12} />
                        {canvasFull ? "退出沉浸" : "沉浸"}
                      </button>
                      </>
                    }
                  />
                </div>
              </>
            )}
          </section>

          <SplitHandle
            orientation="h"
            label="调整活动区高度"
            onDelta={(delta) =>
              setLowerH((current) => {
                const next = clamp((current || 260) - delta, 160, 720);
                writeSize("am.plan.lowerH", next);
                return next;
              })
            }
          />

          <div className="mc-plan-lower" style={lowerH ? { height: lowerH } : undefined}>
            <section>
              <div className="mc-plan-sec-head">
                <b className="mc-plan-sec-title">计划活动</b>
                <span className="mc-plan-sec-note">{activityItems.length} 条</span>
                <div className="mc-plan-sec-more">
                  {activityItems.length > 8 ? (
                    <button
                      type="button"
                      className="mc-plan-link"
                      onClick={() => setShowAllActivity((value) => !value)}
                    >
                      {showAllActivity ? "只看最近 8 条" : `全部 ${activityItems.length} 条`}
                    </button>
                  ) : null}
                </div>
              </div>

              {activityQuery.isError ? (
                <div className="mc-plan-errbar">
                  <Icon name="alert" size={13} />
                  <span>
                    <b>活动</b>
                    {activityQuery.error instanceof Error ? activityQuery.error.message : "活动加载失败"}
                  </span>
                </div>
              ) : activityItems.length === 0 ? (
                <Empty icon="clock" title="还没有活动" hint="生成、校验、提交都会记在这里。" />
              ) : (
                activityVisible.map((item, index) => {
                  const problems = normalizeLines(item.errors);
                  const stats = item.stats;
                  const sub = [
                    item.version ? `v${item.version}` : "",
                    item.ok === true ? "通过" : item.ok === false ? "未通过" : "",
                    stats ? `${stats.tasks} 任务 · ${stats.covered}/${stats.sections} 章节` : "",
                    problems.length > 0 ? `${problems.length} 错误` : "",
                    item.run_id ? `RUN ${item.run_id}` : "",
                  ].filter(Boolean).join(" · ");
                  return (
                    <div className="mc-plan-act-row" key={`${item.at ?? "t"}-${item.kind}-${index}`}>
                      <span className="mc-plan-act-time">{stamp(item.at)}</span>
                      <span className="mc-plan-act-kind">{KIND_LABEL[item.kind] ?? item.kind}</span>
                      <span className="mc-plan-act-main">
                        <b className="mc-plan-act-title">{item.title || item.detail || "—"}</b>
                        {sub ? <span className="mc-plan-act-sub">{sub}</span> : null}
                      </span>
                    </div>
                  );
                })
              )}
            </section>

            <section>
              <div className="mc-plan-sec-head">
                <b className="mc-plan-sec-title">快照</b>
                <span className="mc-plan-sec-note">
                  {snapshotRows.length} 版 · 当前 v{snapshot?.version ?? 0}
                </span>
              </div>

              {snapshotsQuery.isError ? (
                <div className="mc-plan-errbar">
                  <Icon name="alert" size={13} />
                  <span>
                    <b>快照</b>
                    {snapshotsQuery.error instanceof Error ? snapshotsQuery.error.message : "快照加载失败"}
                  </span>
                </div>
              ) : snapshotRows.length === 0 ? (
                <Empty icon="layers" title="还没有快照" hint="生成完成后会自动写入第一版。" />
              ) : (
                snapshotRows.map((row) => (
                  <div className="mc-plan-snap-row" key={row.version}>
                    <b className="mc-plan-snap-v">v{row.version}</b>
                    <span className="mc-plan-snap-meta">
                      {row.metrics.task_count ?? "—"} 任务 · {row.metrics.wave_count ?? "—"} 波 · {relTime(row.created_at)}
                    </span>
                    <span className={row.is_valid ? "mc-ok-mark" : undefined}>
                      {row.is_valid ? <Icon name="checkCircle" size={13} /> : null}
                      {/* 与页头版本下拉保持同一套语言：只有通过才上色。 */}
                      <Chip tone={row.is_valid ? "ok" : undefined}>
                        {row.is_valid ? "有效" : "未通过"}
                      </Chip>
                    </span>
                    {restoreTarget === row.version ? (
                      <span className="mc-plan-snap-confirm">
                        <button
                          type="button"
                          className="mc-plan-link"
                          onClick={() => restore.mutate(row.version)}
                          disabled={restore.isPending}
                        >
                          {restore.isPending ? "恢复中…" : `确认恢复 v${row.version}`}
                        </button>
                        <button type="button" className="mc-plan-link" onClick={() => setRestoreTarget(null)}>
                          取消
                        </button>
                      </span>
                    ) : (
                      <button
                        type="button"
                        className="mc-plan-link"
                        onClick={() => setRestoreTarget(row.version)}
                        disabled={locked}
                      >
                        恢复
                      </button>
                    )}
                  </div>
                ))
              )}
            </section>
          </div>
            </>
          ) : null}
        </div>

        {/* 团队配置面板：宽覆盖层，左表右体检。从 session 入口打开时不定位节点，
            面板内点行才通过 onTargetChange 把选中回写到画布。 */}
        {teamPanelOpen ? (
          <PlanTeamPanel
            planId={planId}
            planName={plan?.product_name ?? ""}
            readOnly={locked}
            targetUid={assignUid}
            onTargetChange={(uid) => {
              setAssignUid(uid);
              if (uid) setSelectedUid(`node:${uid}`);
            }}
            onClose={closeAssign}
            onNotice={(tone, text) => notify(tone, text)}
          />
        ) : null}
      </div>

      <div className="mc-plan-foot">
        <Dot tone={planTone(plan.status)} />
        <span>{statusLine}</span>
        <div className="mc-plan-foot-right">
          {note ? (
            <span className={`mc-plan-note is-${note.tone}`}>{note.text}</span>
          ) : null}
          {/* 版本、任务数、阶段数都已在页头与 tab 上出现过，底栏不再重复。 */}
          {selectedUid ? <code>{selectedUid}</code> : null}
        </div>
      </div>

      {sheet === "source" ? (
        <Sheet
          title="设计来源"
          sub={SOURCE_LABEL[plan.source_type] ?? plan.source_type}
          wide
          onClose={() => setSheet("none")}
          footer={<Btn onClick={() => setSheet("none")}>关闭</Btn>}
        >
          <KV k="来源" v={plan.source_ref || "手动粘贴"} />
          <KV k="模型" v={plan.model_name || "未分配"} />
          <KV k="章节" v={`${plan.sections.length} 节`} />
          <KV k="状态" v={STATUS_LABEL[plan.status]} />

          <span className="mc-plan-kicker">章节索引</span>
          {plan.sections.length === 0 ? (
            <p className="mc-plan-desc">未识别到章节。</p>
          ) : (
            plan.sections.map((section) => (
              <div className="mc-plan-section-row is-on" key={`${section.line}-${section.key}`}>
                <span className="mc-plan-section-line">{String(section.line).padStart(3, "0")}</span>
                <span className="mc-plan-section-title">{"·".repeat(Math.max(0, section.level - 1))} {section.title}</span>
                <span className="mc-plan-section-count">L{section.level}</span>
              </div>
            ))
          )}

          <span className="mc-plan-kicker">设计原文</span>
          <pre className="mc-plan-pre">{plan.design_text || "—"}</pre>

          {plan.raw_output ? (
            <>
              <span className="mc-plan-kicker">PM 原始输出</span>
              <pre className="mc-plan-pre">{plan.raw_output}</pre>
            </>
          ) : null}
        </Sheet>
      ) : null}

      {sheet === "commit" ? (
        <Sheet
          title="提交计划"
          sub={`${tasks.length} 任务 · v${snapshot?.version ?? 0}`}
          onClose={() => setSheet("none")}
          footer={(
            <>
              <Btn onClick={() => setSheet("none")}>取消</Btn>
              <Btn
                primary
                onClick={() => commit.mutate(commitMode)}
                disabled={commit.isPending || (commitMode === "run" && !budgetValid)}
              >
                {commit.isPending ? "提交中…" : commitMode === "run" ? "提交并运行" : "保存快照"}
              </Btn>
            </>
          )}
        >
          <div className="mc-plan-form">
            <div className="mc-plan-form-row">
              <span className="mc-plan-form-label">模式</span>
              <Seg
                items={[{ value: "save", label: "仅提交" }, { value: "run", label: "提交并运行" }]}
                value={commitMode}
                onChange={(next) => setCommitMode(next)}
              />
            </div>

            {commitMode === "run" ? (
              <>
                <div className="mc-plan-form-row">
                  <span className="mc-plan-form-label">预算 tokens</span>
                  <input
                    className="mc-plan-input"
                    type="number"
                    min={10_000}
                    max={20_000_000}
                    step={100_000}
                    value={commitBudget}
                    onChange={(event) => setCommitBudget(Number(event.target.value) || 0)}
                  />
                </div>
                <div className="mc-plan-form-row">
                  <span className="mc-plan-form-label">节点</span>
                  <span className="mc-plan-check">
                    <label>
                      <input
                        type="checkbox"
                        checked={commitReview}
                        onChange={(event) => setCommitReview(event.target.checked)}
                      />{" "}
                      评审节点 +1
                    </label>
                    <label>
                      <input
                        type="checkbox"
                        checked={commitAccept}
                        onChange={(event) => setCommitAccept(event.target.checked)}
                      />{" "}
                      验收门 +1
                    </label>
                  </span>
                </div>
                <p className="mc-plan-desc">
                  运行时共 {runNodes} 个节点 = {tasks.length} 任务 + 1 起始
                  {commitReview ? " + 1 评审" : ""}{commitAccept ? " + 1 验收门" : ""}。
                </p>
                {!budgetValid ? (
                  <p className="mc-plan-sheet-err">预算需在 10000 – 20000000 之间。</p>
                ) : null}
              </>
            ) : (
              <p className="mc-plan-desc">仅把当前快照标为已提交，不创建运行。</p>
            )}

            {commit.isError ? (
              <p className="mc-plan-sheet-err">
                {commit.error instanceof Error ? commit.error.message : "提交失败"}
              </p>
            ) : null}
          </div>
        </Sheet>
      ) : null}

      {verUid ? (
        <Sheet
          title="版本历史"
          sub={verCurrent ? `${verUid} · 当前 v${verCurrent.version_label}` : verUid}
          wide
          onClose={closeTaskVersions}
          footer={<Btn onClick={closeTaskVersions}>关闭</Btn>}
        >
          <div className="mc-task-ver">
            <div className="mc-task-ver-list">
              {taskVersionsQuery.isPending ? (
                <p className="mc-task-ver-blank">载入版本…</p>
              ) : null}
              {taskVersionsQuery.isError ? (
                <p className="mc-task-ver-blank is-bad">
                  {(taskVersionsQuery.error as Error).message}
                </p>
              ) : null}
              {!taskVersionsQuery.isPending && !taskVersionsQuery.isError && verItems.length === 0 ? (
                <p className="mc-task-ver-blank">这条任务还没留过档。</p>
              ) : null}
              {verItems.map((item) => (
                <button
                  key={item.version}
                  type="button"
                  className={`mc-task-ver-item${item.version === verPick ? " is-on" : ""}`}
                  onClick={() => setVerPick(item.version)}
                  title={item.title}
                >
                  <span className="mc-task-ver-item-top">
                    <span className="mc-task-ver-badge is-static">v{item.label}</span>
                    <span className="mc-task-ver-by">{authorLabel(item.created_by)}</span>
                    <span className="mc-task-ver-when">{relTime(item.created_at)}</span>
                  </span>
                  <span className="mc-task-ver-note">{item.note?.trim() || item.title}</span>
                </button>
              ))}
            </div>
            <div className="mc-task-ver-body">
              {taskVersionQuery.isPending ? (
                <p className="mc-task-ver-blank">载入这一版…</p>
              ) : null}
              {taskVersionQuery.isError ? (
                <p className="mc-task-ver-blank is-bad">
                  {(taskVersionQuery.error as Error).message}
                </p>
              ) : null}
              {taskVersionQuery.isSuccess ? (
                <VersionDetail row={taskVersionQuery.data} current={verCurrent} />
              ) : null}
            </div>
          </div>
        </Sheet>
      ) : null}

      {overlayRun && overlayRunId && inspectUid
        ? (() => {
            const runNode = runNodeOf.get(inspectUid);
            if (!runNode) return null;
            const gate = overlayQuery.data?.gates.find(
              (item) => item.node_id === runNode.id && item.status === "pending",
            );
            return (
              <RunNodeInspector
                runId={overlayRunId}
                node={runNode}
                gateHint={gate?.title || gate?.description || null}
                onClose={() => setInspectUid(null)}
                onNotice={notify}
              />
            );
          })()
        : null}

      {sheet === "node" && selectedNodeUid ? (
        <Sheet
          title={selectedNode?.name ?? selectedNodeUid}
          sub={[selectedNodeUid, selectedNode?.role_key].filter(Boolean).join(" · ")}
          side
          onClose={() => setSheet("none")}
          footer={<Btn onClick={() => setSheet("none")}>关闭</Btn>}
        >
          <NodeTypePicker
            types={nodeTypesQuery.data?.items ?? []}
            value={selectedNode?.type_key ?? ""}
            onChange={(typeKey) => {
              if (!selectedNodeUid) return;
              switchNodeType.mutate({ nodeUid: selectedNodeUid, typeKey });
            }}
            disabled={locked || switchNodeType.isPending}
            loading={nodeTypesQuery.isLoading}
            error={nodeTypesQuery.isError ? (nodeTypesQuery.error as Error).message : null}
            hint="换类型会跟着换默认角色；手动指定过角色的节点保持原角色。"
          />
          <RolePanel
            planId={planId}
            nodeUid={selectedNodeUid}
            roleKey={selectedNode?.role_key}
            roleExplicit={selectedNode?.role_explicit}
            readOnly={locked}
          />
        </Sheet>
      ) : null}

      {sheet === "task" && selected && draft ? (
        <Sheet
          title="编辑任务"
          sub={`${selected.task_uid} · 当前 v${selected.version_label}`}
          wide
          side
          onClose={() => {
            setSheet("none");
            setDraft(null);
            setConfirmDelete(false);
          }}
          footer={(
            <>
              <button
                type="button"
                className="mc-plan-danger"
                onClick={() => {
                  if (confirmDelete) void deleteTask();
                  else setConfirmDelete(true);
                }}
                disabled={busy === "delete" || locked}
              >
                {busy === "delete"
                  ? "删除中…"
                  : confirmDelete ? `确认删除 ${selected.task_uid}` : "删除任务"}
              </button>
              <span className="mc-plan-grow" />
              <Btn
                onClick={() => {
                  setSheet("none");
                  setDraft(null);
                  setConfirmDelete(false);
                }}
              >
                取消
              </Btn>
              <Btn primary onClick={() => void saveTask()} disabled={busy === "save" || locked}>
                {busy === "save" ? "保存中…" : "保存并校验"}
              </Btn>
            </>
          )}
        >
          <div className="mc-plan-form">
            <div className="mc-plan-form-row">
              <span className="mc-plan-form-label">标题</span>
              <input
                className="mc-plan-input"
                value={draft.title}
                maxLength={40}
                onChange={(event) => setDraft({ ...draft, title: event.target.value })}
                placeholder="6–40 字，说清楚交付物"
              />
            </div>

            <div className="mc-plan-form-row is-top">
              <span className="mc-plan-form-label">描述</span>
              <textarea
                className="mc-plan-textarea"
                value={draft.description}
                onChange={(event) => setDraft({ ...draft, description: event.target.value })}
                placeholder="任务范围、输入输出、边界"
              />
            </div>

            <div className="mc-plan-form-row">
              <span className="mc-plan-form-label">设计章节</span>
              <select
                className="mc-plan-select"
                value={draft.section}
                onChange={(event) => setDraft({ ...draft, section: event.target.value })}
              >
                <option value="">（未指定）</option>
                {plan.sections.map((section) => (
                  <option key={`${section.line}-${section.key}`} value={section.title}>
                    {String(section.line).padStart(3, "0")} · {section.title}
                  </option>
                ))}
              </select>
            </div>

            <div className="mc-plan-form-row is-top">
              <span className="mc-plan-form-label">依赖</span>
              <div>
                {draft.deps.length === 0 ? (
                  <p className="mc-plan-desc">无依赖，可并行。</p>
                ) : (
                  <div className="mc-plan-chips">
                    {draft.deps.map((dep) => (
                      <button
                        key={dep}
                        type="button"
                        className="mc-plan-chip"
                        onClick={() => setDraft({
                          ...draft,
                          deps: draft.deps.filter((item) => item !== dep),
                        })}
                        title="移除"
                      >
                        {dep} <span>×</span>
                      </button>
                    ))}
                  </div>
                )}
                <select
                  className="mc-plan-select"
                  style={{ marginTop: 6 }}
                  value=""
                  onChange={(event) => {
                    const uid = event.target.value;
                    if (!uid || draft.deps.includes(uid)) return;
                    setDraft({ ...draft, deps: [...draft.deps, uid] });
                  }}
                >
                  <option value="">+ 选择前置任务…</option>
                  {tasks
                    .filter((task) => task.task_uid !== selected.task_uid && !draft.deps.includes(task.task_uid))
                    .map((task) => (
                      <option key={task.task_uid} value={task.task_uid}>
                        {task.task_uid} · {task.title}
                      </option>
                    ))}
                </select>
              </div>
            </div>

            <div className="mc-plan-form-row is-top">
              <span className="mc-plan-form-label">验收标准</span>
              <textarea
                className="mc-plan-textarea"
                value={draft.acceptance}
                onChange={(event) => setDraft({ ...draft, acceptance: event.target.value })}
                placeholder="一行一条"
              />
            </div>

            <div className="mc-plan-form-grid">
              <label>
                <span className="mc-plan-form-label">角色</span>
                <select
                  className="mc-plan-select"
                  value={draft.role}
                  onChange={(event) =>
                    setDraft({ ...draft, role: event.target.value as TaskRole })
                  }
                >
                  {ROLES.map((role) => (
                    <option key={role} value={role}>{ROLE_LABEL[role]}</option>
                  ))}
                </select>
              </label>
              <label>
                <span className="mc-plan-form-label">工作量</span>
                <select
                  className="mc-plan-select"
                  value={draft.effort}
                  onChange={(event) => setDraft({ ...draft, effort: event.target.value as TaskEffort })}
                >
                  {EFFORTS.map((effort) => (
                    <option key={effort} value={effort}>
                      {EFFORT_LABEL[effort]}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <span className="mc-plan-form-label">优先级</span>
                <select
                  className="mc-plan-select"
                  value={draft.priority}
                  onChange={(event) => setDraft({ ...draft, priority: event.target.value as TaskPriority })}
                >
                  {PRIORITIES.map((priority) => (
                    <option key={priority} value={priority}>{priority}</option>
                  ))}
                </select>
              </label>
            </div>

            <div className="mc-plan-form-row">
              <span className="mc-plan-form-label">改动说明</span>
              <input
                className="mc-plan-input"
                value={draft.note}
                maxLength={60}
                onChange={(event) => setDraft({ ...draft, note: event.target.value })}
                placeholder="这次改了什么（可选）"
              />
            </div>

            <p className="mc-plan-build">
              dep 变更会重算波次与关键路径，保存后自动校验。
            </p>
          </div>
        </Sheet>
      ) : null}
    </Shell>
  );
}
