/**
 * 单张节点卡的渲染体：纯展示，只读。
 *
 * 这里只认 props —— 坐标、选中态、拖线目标全部由 PlanCanvas 传进来；
 * 「谁被按下 / 拖到哪儿」这些开关仍留在画布（交互 hook）里。
 *
 * 性能（见 docs/refactor/canvas-routing-v2-spec.md §5.2 / §7.2）：
 *   - 整卡 `memo`；坐标拆成 `x` / `y` 两个数字，拖一张卡不会波及别的卡；
 *   - 半透明只传一个排序后的签名串 `overlay`（`s`=连线源 / `t`=静态被穿 / `x`=拖拽经过），
 *     不传 `Set`、不传每帧新建的对象 —— 签名相同就完全不重渲染；
 *   - 左右手柄与整边起线只认 `data-port` + `data-role`，具体位置写死在下面的
 *     inline 几何里（样式仍归 canvas-css，见 C 批；inline 只为 C 批未落地时不退化）。
 *
 * 卡片上不再有任何可编辑控件（曾经有标题输入框、类型下拉、角色下拉、描述框）：
 * 节点是编排图上的一种「节点类型」，改类型等于换掉这个位置在流程里的角色，
 * 所以只能在新增节点时从类型里挑，不能顺手在卡片上改。要看这个节点挂了哪些
 * 任务，点任务 chip 就跳到左侧任务栏；要改任务内容，也去左边点开那条任务。
 */

import { memo, useCallback } from "react";
import type {
  CSSProperties,
  KeyboardEvent as ReactKeyboardEvent,
  MouseEvent as ReactMouseEvent,
  PointerEvent as ReactPointerEvent,
} from "react";
import { Icon } from "../../icons";
import { displayName, nodeVisual } from "../node-visual";
import { MAX_NODE_TASKS, NODE_H, NODE_W } from "./layout";
import { RUN_LABEL, badgeOf, runTone, shortMs, shortTokens } from "./metrics";
import type { PortSide } from "./route/types";
import type { CanvasNode, LinkSide, RunNodeBadge } from "./types";

/* 节点汇总状态的人话：只有鼠标停在状态点上才看得见，卡面不占字 */
const NODE_STATE_LABEL: Record<string, string> = {
  idle: "未开始",
  run: "进行中",
  wait: "等待中",
  ok: "已完成",
  bad: "失败",
  stop: "已停止",
};

/* 只有左右两边能接线：12px 圆点钉在边的中点上。上/下既不画圆点，也不能起线、不能落线
   （2026-12 需求；`LINK_SIDES` 与这里必须保持一致）。 */
type DotSide = Extract<PortSide, "left" | "right">;

const HANDLE_STYLE: Record<DotSide, CSSProperties> = {
  left: { position: "absolute", top: "50%", left: -6, width: 12, height: 12, marginTop: -6, marginLeft: 0 },
  right: { position: "absolute", top: "50%", right: -6, width: 12, height: 12, marginTop: -6 },
};

/* 端口小圆点：3.5px，贴在同一条边的中点上，只做「这头能接线」的提示 */
const PORT_STYLE: Record<DotSide, CSSProperties> = {
  left: { position: "absolute", top: "50%", left: -1.75, width: 3.5, height: 3.5, marginTop: -1.75, marginLeft: 0 },
  right: { position: "absolute", top: "50%", right: -1.75, width: 3.5, height: 3.5, marginTop: -1.75 },
};

/* 整条边可起线：内缩 7px 的透明带，只铺左右两条 —— 用「整块 inset:0 的透明层」
   会把卡片内部的点击（任务行、滚动条）一起吃掉，所以只铺能接线的那两条边。 */
const FRAME_STYLE: Record<DotSide, CSSProperties> = {
  left: { position: "absolute", left: 0, top: 7, bottom: 7, width: 7, cursor: "crosshair" },
  right: { position: "absolute", right: 0, top: 7, bottom: 7, width: 7, cursor: "crosshair" },
};

const SIDES: DotSide[] = ["left", "right"];

/** 侧边 → 语义角色：左边是入口（in），右边是出口（out） */
const ROLE_OF: Record<DotSide, LinkSide> = { left: "in", right: "out" };

const HANDLE_TIP: Record<DotSide, string> = {
  left: "从左边拉出连线（落点节点 → 本节点）",
  right: "从右边拉出连线（本节点 → 落点节点）",
};

export interface PlanNodeCardProps {
  node: CanvasNode;
  /** 世界坐标（拆两个数字：只有被拖的那张卡会变） */
  x: number;
  y: number;
  /** 在多选集合里（框选 / Ctrl+A） */
  selected: boolean;
  /** 主选中（右侧面板认它） */
  primary: boolean;
  /** 拖线时指针压在本卡上 */
  linkTarget: boolean;
  /**
   * 半透明叠加位签名（见 metrics.overlaySignature）：`s`=连线源、`t`=静态被线穿过、
   * `x`=拖拽经过 / 候选落点。字符串相同就不重渲染。
   */
  overlay: string;
  compact: boolean;
  readonly: boolean;
  /** 连线手势进行中：手柄常亮（拖线时指针不在卡上，hover 规则不成立） */
  linking: boolean;
  /** false 时不画左右手柄与整边起线带（只读画布用） */
  showLinkHints: boolean;
  runNodes?: Record<string, RunNodeBadge>;
  onPointerDown: (event: ReactPointerEvent<HTMLDivElement>, uid: string) => void;
  onContextMenu: (event: ReactMouseEvent<HTMLDivElement>, uid: string) => void;
  onSelect: (uid: string) => void;
  /** 双击 / Enter：打开节点详情（只读面板） */
  onOpen?: (uid: string) => void;
  onHandleDown: (event: ReactPointerEvent<HTMLElement>, uid: string, side: PortSide, role: LinkSide) => void;
  /** 点卡片下方的任务：跳到左侧任务栏的那一条 */
  onTaskOpen?: (uid: string) => void;
  /** 卡片 DOM 登记：展开时「把它滚进视野」与实测尺寸都要用真实矩形（见 use-viewport） */
  registerRef: (uid: string, el: HTMLDivElement | null) => void;
}

function PlanNodeCardView({
  node,
  x,
  y,
  selected,
  primary,
  linkTarget,
  overlay,
  compact,
  readonly,
  linking,
  showLinkHints,
  runNodes,
  onPointerDown,
  onContextMenu,
  onSelect,
  onOpen,
  onHandleDown,
  onTaskOpen,
  registerRef,
}: PlanNodeCardProps) {
  const visual = nodeVisual(node.typeKey, node.roleKey);
  /* 运行结果：没有 badge 时这里是 null，下面整行不渲染（高度不变的关键） */
  const run = badgeOf(node, runNodes);
  const runToneClass = run ? runTone(run.status) : "idle";
  const runTitle = run
    ? [
        RUN_LABEL[run.status] ?? run.status,
        run.tokens != null ? `${shortTokens(run.tokens)} tokens` : "",
        run.ms != null ? shortMs(run.ms) : "",
        run.artifact ?? "",
        run.note ?? "",
      ]
        .filter(Boolean)
        .join(" · ")
    : "";
  /* 卡面只留「类型 · 名字 · 状态」三件事。
     角色 / 任务数 / 版本 / uid / 描述原本在卡上排成两行小字，同一张卡说了四遍
     同一条信息（图标、标签、badge、meta），现在全部收进悬停提示 —— 要看细项，
     右侧详情面板一直在。 */
  const stateTone = run ? runToneClass : node.tone;
  const stateTitle = run ? runTitle : NODE_STATE_LABEL[node.tone] ?? "";
  const showState = Boolean(run) || node.tone !== "idle";
  /* 卡面标题用英文（默认名换成 Start / Verify / Approval…），悬停提示里把中文原名也带上 */
  const shownTitle = displayName(node.title);
  const tip = [
    shownTitle,
    shownTitle === node.title ? null : node.title,
    node.badge ?? node.uid,
    node.meta,
    node.description,
  ]
    .filter(Boolean)
    .join(" · ");

  /* 半透明：源节点始终不透明（它正在拉线，得看清从哪儿出来） */
  const source = overlay.includes("s");
  const crossed = !source && overlay.includes("x");
  const traversed = !source && overlay.includes("t");
  const hints = showLinkHints && !readonly;

  const setRef = useCallback(
    (element: HTMLDivElement | null) => registerRef(node.uid, element),
    [node.uid, registerRef],
  );

  return (
    <div
      data-node
      ref={setRef}
      draggable={false}
      className={`pc-node is-${node.tone}${node.open ? " is-open" : ""}${selected ? " is-on" : ""}${primary ? " is-primary" : ""}${linkTarget ? " is-target" : ""}${compact ? " is-compact" : ""}${crossed ? " is-crossed" : ""}${traversed ? " is-traversed" : ""}${source ? " is-link-source" : ""}`}
      title={tip || undefined}
      style={
        {
          left: x,
          top: y,
          width: NODE_W,
          minHeight: NODE_H,
          "--pc-accent": visual.accent,
          "--pc-fill": visual.fill,
          "--pc-ink": visual.ink,
          "--pc-chip": visual.chip,
          "--pc-ring": visual.ring,
        } as CSSProperties
      }
      onPointerDown={(event) => onPointerDown(event, node.uid)}
      onContextMenu={(event) => onContextMenu(event, node.uid)}
      role="button"
      tabIndex={0}
      aria-pressed={selected}
      onKeyDown={(event: ReactKeyboardEvent<HTMLDivElement>) => {
        if (event.key === "Enter") {
          event.preventDefault();
          event.stopPropagation();
          onOpen?.(node.uid);
        } else if (event.key === " ") {
          event.preventDefault();
          onSelect(node.uid);
        }
      }}
    >
      <span className="pc-node-top">
        <span className="pc-node-chip" aria-hidden="true">
          <Icon name={visual.icon} size={11} />
        </span>
        <span className="pc-node-tag" title={node.typeKey ?? node.title}>
          {visual.tag}
        </span>
        {node.effort && !compact ? <span className="pc-node-eff">{node.effort}</span> : null}
      </span>
      {/* 状态点钉在右上角：只在「有状态可说」时出现，草稿图上一颗都不画 */}
      {showState ? <i className={`pc-node-state is-${stateTone}`} title={stateTitle} /> : null}
      <span className="pc-node-title" title={node.title}>
        {shownTitle}
      </span>
      {/* 运行结果行：单行、可省略；run 为 null 时整段不渲染，卡片高度与从前一致 */}
      {run ? (
        <span className="pc-node-run" title={runTitle}>
          {run.tokens != null ? <span className="pc-run-tok">{shortTokens(run.tokens)}</span> : null}
          {run.ms != null ? <span className="pc-run-ms">{shortMs(run.ms)}</span> : null}
          {run.artifact ? (
            <span className="pc-run-art">
              <Icon name="file" size={10} />
              <span className="pc-run-art-text" title={run.artifact}>
                {run.artifact}
              </span>
            </span>
          ) : null}
          {run.note ? (
            <span className="pc-run-note" title={run.note}>
              {run.note}
            </span>
          ) : null}
        </span>
      ) : null}
      {/* 左右端口：只表示「这一边能接线」，不挡指针（上下不画圆点） */}
      {SIDES.map((side) => (
        <span key={side} className={`pc-port is-${side}`} data-port={side} style={PORT_STYLE[side]} aria-hidden="true" />
      ))}
      {node.open && !compact && node.tasks?.length ? (
        <span className="pc-node-tasks" onPointerDown={(event) => event.stopPropagation()}>
          {node.tasks.slice(0, MAX_NODE_TASKS).map((task) => (
            <button
              key={task.uid}
              type="button"
              className="pc-node-task"
              title={`${task.title} · 点一下到左侧任务栏`}
              onClick={() => onTaskOpen?.(task.uid)}
            >
              <span className="pc-node-task-id">
                <i className="pc-node-task-dot" />
                {task.uid}
              </span>
              <span className="pc-node-task-sub">{task.version ? `v${task.version}` : "未建档"}</span>
            </button>
          ))}
          {/* 超过 8 条只报个总数：只读、不进 Tab 顺序、点不动 */}
          {node.tasks.length > MAX_NODE_TASKS ? (
            <span
              className="pc-node-task-more"
              aria-hidden="true"
              title={`还有 ${node.tasks.length - MAX_NODE_TASKS} 条任务`}
            >
              +{node.tasks.length - MAX_NODE_TASKS}
            </span>
          ) : null}
        </span>
      ) : null}
      {hints ? (
        <>
          {/* 整条边可起线：左右两条 7px 透明带，避开任务行 */}
          {SIDES.map((side) => (
            <span
              key={side}
              className={`pc-node-frame is-${side}`}
              data-handle={side}
              data-port={side}
              data-role={ROLE_OF[side]}
              data-frame="1"
              style={FRAME_STYLE[side]}
              aria-hidden="true"
              onPointerDown={(event) => onHandleDown(event, node.uid, side, ROLE_OF[side])}
            />
          ))}
          {/* 左右手柄：从这一边起线，落点端口由引擎重算 */}
          {SIDES.map((side) => (
            <span
              key={side}
              className={`pc-handle is-${side}`}
              data-handle={side}
              data-port={side}
              data-role={ROLE_OF[side]}
              style={linking ? { ...HANDLE_STYLE[side], opacity: 0.85 } : HANDLE_STYLE[side]}
              onPointerDown={(event) => onHandleDown(event, node.uid, side, ROLE_OF[side])}
              title={HANDLE_TIP[side]}
            />
          ))}
        </>
      ) : null}
    </div>
  );
}

/* 整卡 memo：拖一张卡时 PlanCanvas 每帧重渲染，只有 x/y 变了的卡会真的进渲染 */
export const PlanNodeCard = memo(PlanNodeCardView);
PlanNodeCard.displayName = "PlanNodeCard";
