/**
 * 单张节点卡的渲染体：纯展示。
 *
 * 这里只认 props —— 坐标、选中态、编辑草稿、拖线目标全部由 PlanCanvas 传进来；
 * 「谁被按下 / 是否进入编辑 / 拖到哪儿」这些开关仍留在画布（交互 hook）里，
 * 卡片自己只负责把 node 画成 DOM，以及在编辑态里把草稿改动回抛。
 */

import type {
  CSSProperties,
  KeyboardEvent as ReactKeyboardEvent,
  MouseEvent as ReactMouseEvent,
  PointerEvent as ReactPointerEvent,
} from "react";
import { Icon } from "../../icons";
import { nodeVisual } from "../node-visual";
import { MAX_NODE_TASKS, NODE_H, NODE_W } from "./layout";
import { RUN_LABEL, badgeOf, runTone, shortMs, shortTokens } from "./metrics";
import type { CanvasNode, EditDraft, LinkSide, Point, RunNodeBadge } from "./types";

export interface PlanNodeCardProps {
  node: CanvasNode;
  point: Point;
  /** 在多选集合里（Shift 点选 / 框选） */
  selected: boolean;
  /** 主选中（右侧面板认它） */
  primary: boolean;
  /** 编辑中的草稿；uid 与 node.uid 相同才渲染编辑表单 */
  editing: { uid: string; draft: EditDraft } | null;
  /** 拖线时指针压在本卡上 */
  linkTarget: boolean;
  compact: boolean;
  readonly: boolean;
  editBusy: boolean;
  runNodes?: Record<string, RunNodeBadge>;
  nodeTypes?: { type_key: string; name: string }[];
  roles?: { role_key: string; name: string }[];
  onPointerDown: (event: ReactPointerEvent<HTMLDivElement>, uid: string) => void;
  onContextMenu: (event: ReactMouseEvent<HTMLDivElement>, uid: string) => void;
  onEnterEdit: (uid: string) => void;
  onSelect: (uid: string) => void;
  onHandleDown: (event: ReactPointerEvent<HTMLElement>, uid: string, side: LinkSide) => void;
  onTaskOpen?: (uid: string) => void;
  /** 编辑草稿的局部更新（标题 / 类型 / 角色 / 描述） */
  onDraftChange: (patch: Partial<EditDraft>) => void;
  onCommit: () => void;
  onCancel: () => void;
  /** 卡片 DOM 登记：展开时「把它滚进视野」要用真实矩形（见 use-viewport 的 revealOpenNode） */
  registerRef: (uid: string, el: HTMLDivElement | null) => void;
}

export function PlanNodeCard({
  node,
  point,
  selected,
  primary,
  editing,
  linkTarget,
  compact,
  readonly,
  editBusy,
  runNodes,
  nodeTypes,
  roles,
  onPointerDown,
  onContextMenu,
  onEnterEdit,
  onSelect,
  onHandleDown,
  onTaskOpen,
  onDraftChange,
  onCommit,
  onCancel,
  registerRef,
}: PlanNodeCardProps) {
  const visual = nodeVisual(node.typeKey, node.roleKey);
  const isEditing = editing?.uid === node.uid;
  /* 运行结果：没有 badge 时这里是 null，下面整行不渲染（高度不变的关键） */
  const run = isEditing ? null : badgeOf(node, runNodes);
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

  return (
    <div
      data-node
      ref={(el) => registerRef(node.uid, el)}
      draggable={false}
      className={`pc-node is-${node.tone}${node.open ? " is-open" : ""}${selected ? " is-on" : ""}${primary ? " is-primary" : ""}${isEditing ? " is-editing" : ""}${linkTarget ? " is-target" : ""}${compact ? " is-compact" : ""}`}
      style={
        {
          left: point.x,
          top: point.y,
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
          onEnterEdit(node.uid);
        } else if (event.key === " ") {
          event.preventDefault();
          onSelect(node.uid);
        }
      }}
    >
      <span className="pc-node-top">
        <span className="pc-node-chip" aria-hidden="true">
          <Icon name={visual.icon} size={10} />
        </span>
        <span className="pc-node-tag" title={node.typeKey ?? node.title}>
          {visual.tag}
        </span>
        <span className="pc-node-badge">{node.badge ?? node.uid}</span>
        {node.effort && !compact ? <span className="pc-node-eff">{node.effort}</span> : null}
      </span>
      {isEditing && editing ? (
        <div
          className="pc-node-edit"
          data-ui
          onPointerDown={(event) => event.stopPropagation()}
          onKeyDown={(event) => {
            event.stopPropagation();
            if (event.key === "Escape") {
              event.preventDefault();
              onCancel();
            } else if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
              event.preventDefault();
              void onCommit();
            } else if (event.key === "Enter" && !(event.target instanceof HTMLTextAreaElement)) {
              event.preventDefault();
              void onCommit();
            }
          }}
        >
          <input
            className="pc-edit-input"
            value={editing.draft.title}
            autoFocus
            placeholder="节点名称"
            onChange={(event) => onDraftChange({ title: event.target.value })}
          />
          <div className="pc-edit-row">
            {nodeTypes && nodeTypes.length > 0 ? (
              <select
                className="pc-edit-select"
                value={editing.draft.typeKey}
                title="节点类型"
                onChange={(event) => onDraftChange({ typeKey: event.target.value })}
              >
                {nodeTypes.map((type) => (
                  <option key={type.type_key} value={type.type_key}>
                    {type.name || type.type_key}
                  </option>
                ))}
              </select>
            ) : (
              <span className="pc-edit-static">{node.typeKey ?? "agent.task"}</span>
            )}
            {roles && roles.length > 0 ? (
              <select
                className="pc-edit-select"
                value={editing.draft.roleKey}
                title="节点角色（空 = 跟随类型默认）"
                onChange={(event) => onDraftChange({ roleKey: event.target.value })}
              >
                <option value="">跟随类型</option>
                {roles.map((role) => (
                  <option key={role.role_key} value={role.role_key}>
                    {role.name || role.role_key}
                  </option>
                ))}
              </select>
            ) : null}
          </div>
          <textarea
            className="pc-edit-area"
            rows={2}
            value={editing.draft.description}
            placeholder="这个位置要做什么（可选）"
            onChange={(event) => onDraftChange({ description: event.target.value })}
          />
          <div className="pc-edit-actions">
            <button type="button" className="pc-edit-btn" onClick={onCancel} disabled={editBusy}>
              取消
            </button>
            <button
              type="button"
              className="pc-edit-btn is-primary"
              onClick={() => void onCommit()}
              disabled={editBusy || !editing.draft.title.trim()}
            >
              {editBusy ? "保存中…" : "保存"}
            </button>
          </div>
          <span className="pc-edit-hint">⌘/Ctrl+Enter 保存 · Esc 取消</span>
        </div>
      ) : (
        <>
          <span className="pc-node-title" title={node.title}>
            {node.title}
          </span>
          {compact ? null : (
            <span className="pc-node-meta">
              <i className="pc-node-dot" />
              <span className="pc-node-meta-text">{node.meta}</span>
            </span>
          )}
          {node.description && !compact ? (
            <span className="pc-node-desc" title={node.description}>
              {node.description}
            </span>
          ) : null}
        </>
      )}
      {/* 运行结果行：单行、可省略；run 为 null 时整段不渲染，卡片高度与从前一致 */}
      {run ? (
        <span className="pc-node-run" title={runTitle}>
          <i className={`pc-run-dot is-${runToneClass}`} aria-hidden="true" />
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
      <span className="pc-port is-in" aria-hidden="true" />
      <span className="pc-port is-out" aria-hidden="true" />
      {node.open && !compact && node.tasks?.length && !isEditing ? (
        <span className="pc-node-tasks" onPointerDown={(event) => event.stopPropagation()}>
          {node.tasks.slice(0, MAX_NODE_TASKS).map((task) => (
            <button
              key={task.uid}
              type="button"
              className="pc-node-task"
              title={task.title}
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
      {readonly || isEditing ? null : (
        <>
          <span
            data-handle="out"
            className="pc-handle is-out"
            onPointerDown={(event) => onHandleDown(event, node.uid, "out")}
            title="从右侧拉出新连线（拖到目标节点）"
          />
          <span
            data-handle="in"
            className="pc-handle is-in"
            onPointerDown={(event) => onHandleDown(event, node.uid, "in")}
            title="从左侧接入：拖到上游节点，建立 上游 → 本节点"
          />
        </>
      )}
    </div>
  );
}
