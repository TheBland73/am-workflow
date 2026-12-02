import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { PlanNodeCard } from "./canvas/node-card";
import { CanvasMenu } from "./canvas/canvas-menu";
import { EdgeLayer } from "./canvas/edge-layer";
import { Minimap } from "./canvas/minimap";
import { useCanvasInteractions } from "./canvas/use-interactions";
import { useCanvasViewport } from "./canvas/use-viewport";
/** ------------------------------------------------------------------
 * 画布依赖：类型、度量、几何、着色都在 ./canvas/ 下。
 * 这里保留同名再导出，外部从 "plan-canvas" 导入的符号面不变。
 * ------------------------------------------------------------------ */
import { GRID, MAX_K, MIN_K, clamp } from "./canvas/layout";
import type {
  CanvasEdge,
  EditDraft,
  EdgeRef,
  MenuState,
  PlanCanvasProps,
  Point,
  View,
} from "./canvas/types";

export type {
  CanvasEdge,
  CanvasNode,
  EditDraft,
  EdgeRef,
  LinkSide,
  MenuState,
  NodeEditPatch,
  NodeTone,
  PlanCanvasProps,
  Point,
  RunNodeBadge,
  View,
} from "./canvas/types";
export { EDGE_KINDS, EDGE_LOOK } from "./canvas/edges";

/**
 * 可编辑的计划图谱画布。
 * 纯 React + SVG：平移、缩放、拖节点、拖拽连线、选中连线删除、阶段分列。
 * 不依赖 @xyflow/react（已从依赖里移除）。
 *
 * 两条渲染规则：
 *   1) 节点按「家族」上色（node-visual.ts），状态只留在小圆点 + 左侧细条上；
 *   2) 边按 kind 区分线型，rework / reject 从卡片下方绕回（back-edge），不穿卡片。
 *
 * 编辑约定（用户第 4 条诉求）：
 *   - 连线：悬停/选中后中点的 × 按钮、右键菜单、Delete/Backspace 三条路都能删；
 *   - 节点：双击或 Enter 就地编辑（标题 / 类型 / 角色 / 描述），Esc 取消、⌘/Ctrl+Enter 保存；
 *   - 选择：Shift 点选、Shift 拖框选，Delete 批量删；Ctrl+Z 的撤销栈在 PlanPage（图改动统一入口）。
 */

export function PlanCanvas({
  nodes,
  edges,
  positions,
  selected,
  onSelect,
  onOpen,
  onTaskOpen,
  onMove,
  onConnect,
  onEdgeDelete,
  onNodeEdit,
  onNodesDelete,
  onAddNode,
  nodeTypes,
  roles,
  readonly = false,
  compact = false,
  wrap,
  toolbarExtra,
  emptyHint = "还没有节点",
  fitKey,
  minimap = false,
  hiddenKinds,
  runNodes,
}: PlanCanvasProps) {
  const uidSeed = useId().replace(/:/g, "");
  const {
    viewportRef,
    pos,
    setPos,
    view,
    setView,
    bounds,
    size,
    toWorld,
    fit,
    userMoved,
    registerNodeRef,
    mini,
    setMini,
    miniRef,
    miniPressing,
    miniJump,
    miniPanel,
  } = useCanvasViewport({ nodes, positions, wrap, fitKey, minimap });
  const [edgeSel, setEdgeSel] = useState<EdgeRef | null>(null);
  const [hoverEdge, setHoverEdge] = useState<string | null>(null);
  const [menu, setMenu] = useState<MenuState>(null);
  const [editing, setEditing] = useState<{ uid: string; draft: EditDraft } | null>(null);
  const [editBusy, setEditBusy] = useState(false);
  /** 多选：`selected` 是主选中（右侧面板认它），其余成员只在画布内参与批量删。 */
  const [selSet, setSelSet] = useState<string[]>(selected ? [selected] : []);
  const [confirmNodes, setConfirmNodes] = useState<string[] | null>(null);

  function focusCanvas() {
    viewportRef.current?.focus({ preventScroll: true });
  }

  function localPoint(clientX: number, clientY: number): Point {
    const box = viewportRef.current?.getBoundingClientRect();
    return { x: clientX - (box?.left ?? 0), y: clientY - (box?.top ?? 0) };
  }

  const {
    drag,
    link,
    marquee,
    panning,
    onPanePointerDown,
    onNodePointerDown: onNodeDown,
    onHandlePointerDown: onHandleDown,
    onPointerMove,
    onPointerUp,
  } = useCanvasInteractions({
    nodes,
    pos,
    view,
    readonly,
    editing,
    menu,
    confirmNodes,
    selSet,
    viewportRef,
    toWorld,
    focusCanvas,
    cancelEdit,
    beginEdit,
    setPos,
    setView,
    setSelSet,
    setEdgeSel,
    setMenu,
    setConfirmNodes,
    userMoved,
    onSelect,
    onOpen,
    onConnect,
    onMove,
  });

  /* ---------- 选择 / 编辑 ---------- */

  function beginEdit(uid: string) {
    if (readonly || !onNodeEdit) return;
    const node = nodes.find((item) => item.uid === uid);
    if (!node) return;
    setMenu(null);
    setSelSet([uid]);
    setEditing({
      uid,
      draft: {
        title: node.title,
        typeKey: node.typeKey ?? "",
        roleKey: node.roleKey ?? "",
        description: node.description ?? "",
      },
    });
    onSelect(uid);
  }

  function cancelEdit() {
    if (editBusy) return;
    setEditing(null);
  }

  async function commitEdit() {
    if (!editing || !onNodeEdit || editBusy) return;
    const draft = editing.draft;
    const title = draft.title.trim();
    if (!title) return;
    setEditBusy(true);
    try {
      await onNodeEdit(editing.uid, {
        title,
        typeKey: draft.typeKey || undefined,
        roleKey: draft.roleKey,
        description: draft.description,
      });
      setEditing(null);
    } catch {
      /* 失败时保持编辑器打开：parent 已经 toast 了原因，用户改一下就能重试 */
    } finally {
      setEditBusy(false);
    }
  }

  /** 编辑表单把改动回抛：只合并被改的字段，其余保持原样 */
  function patchDraft(patch: Partial<EditDraft>) {
    setEditing((current) => (current ? { ...current, draft: { ...current.draft, ...patch } } : current));
  }

  /** 节点卡 DOM 登记：展开卡「滚进视野」要拿它算真实矩形 */
  function deleteEdgeRef(edge: EdgeRef) {
    if (!onEdgeDelete) return;
    onEdgeDelete(edge.from, edge.to, edge.kind);
    setEdgeSel(null);
    setHoverEdge(null);
    setMenu(null);
  }

  function requestNodesDelete(uids: string[]) {
    if (readonly || !onNodesDelete || uids.length === 0) return;
    setMenu(null);
    setConfirmNodes(uids);
  }

  function onKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") {
      /* 画布自己消化掉 Esc 时才 stopPropagation：
         PlanPage 在 window 上监听 Esc 退出沉浸模式，不然一次 Esc 会把两层一起关掉。 */
      if (editing) {
        event.preventDefault();
        event.stopPropagation();
        cancelEdit();
        return;
      }
      if (menu) {
        event.stopPropagation();
        setMenu(null);
        return;
      }
      if (confirmNodes) {
        event.stopPropagation();
        setConfirmNodes(null);
        return;
      }
      if (edgeSel) {
        event.stopPropagation();
        setEdgeSel(null);
        return;
      }
      if (selSet.length > 1) {
        event.stopPropagation();
        setSelSet(selected ? [selected] : []);
        return;
      }
      if (selected) {
        event.stopPropagation();
        onSelect(null);
      }
      // 没有可取消的东西：把 Esc 留给页面（退出沉浸模式）
      return;
    }
    if (editing) return; // 编辑器自己处理键盘，画布不要抢 Delete / Enter
    const ctrl = event.ctrlKey || event.metaKey;
    if (ctrl && event.key.toLowerCase() === "a" && !readonly) {
      event.preventDefault();
      setSelSet(nodes.map((node) => node.uid));
      return;
    }
    if (event.key === "Delete" || event.key === "Backspace") {
      if (edgeSel && onEdgeDelete) {
        event.preventDefault();
        deleteEdgeRef(edgeSel);
        return;
      }
      if (!readonly && selSet.length > 0 && onNodesDelete) {
        event.preventDefault();
        requestNodesDelete(selSet);
        return;
      }
    }
    if (event.key === "Enter" && !readonly && selSet.length === 1) {
      event.preventDefault();
      beginEdit(selSet[0]);
    }
  }

  function onCanvasContextMenu(event: ReactMouseEvent<HTMLDivElement>) {
    const target = event.target as HTMLElement;
    if (target.closest("[data-ui]")) return;
    if (target.closest(".pc-edge-hit") || target.closest(".pc-edge-kill")) return;
    event.preventDefault();
    const point = localPoint(event.clientX, event.clientY);
    if (target.closest("[data-node]")) return;
    setMenu({ kind: "canvas", x: point.x, y: point.y });
  }

  function onNodeContextMenu(event: ReactMouseEvent<HTMLDivElement>, uid: string) {
    event.preventDefault();
    event.stopPropagation();
    const point = localPoint(event.clientX, event.clientY);
    setEdgeSel(null);
    setSelSet((current) => (current.includes(uid) ? current : [uid]));
    onSelect(uid);
    setMenu({ kind: "node", x: point.x, y: point.y, uid });
  }

  /** 点中一条连线：焦点回画布，选中它，右侧面板跟到下游节点 */
  function onEdgePick(ref: EdgeRef, to: string) {
    focusCanvas();
    setEdgeSel(ref);
    onSelect(to);
  }

  function onEdgeContextMenu(event: ReactMouseEvent<SVGPathElement>, edge: CanvasEdge) {
    event.preventDefault();
    event.stopPropagation();
    const point = localPoint(event.clientX, event.clientY);
    const ref: EdgeRef = { from: edge.from, to: edge.to, kind: edge.kind ?? "flow" };
    setEdgeSel(ref);
    onSelect(edge.to);
    setMenu({ kind: "edge", x: point.x, y: point.y, edge: ref });
  }

  const positionOf = (uid: string) => (drag?.uid === uid ? drag.point : pos[uid] ?? { x: 0, y: 0 });

  /** 阶段列头不再画（用户要干净的画布）：保留列间距计算，见 buildLayout 的 HEAD_H */


  return (
    <div
      className={`pc-canvas${panning ? " is-panning" : ""}${link ? " is-linking" : ""}${marquee ? " is-marquee" : ""}`}
      ref={viewportRef}
      onPointerDown={onPanePointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onKeyDown={onKeyDown}
      onContextMenu={onCanvasContextMenu}
      onDragStart={(event) => event.preventDefault()}
      onDrop={(event) => event.preventDefault()}
      tabIndex={0}
      role="application"
      aria-label={`计划图谱画布：${nodes.length} 个节点，${edges.length} 条依赖`}
      style={{
        backgroundSize: `${GRID * view.k}px ${GRID * view.k}px`,
        backgroundPosition: `${view.x}px ${view.y}px`,
      }}
    >
      <div className="pc-toolbar" data-ui>
        <div className="pc-zoom">
          <button type="button" onClick={() => { userMoved.current = true; setView((v) => ({ ...v, k: clamp(v.k - 0.12, MIN_K, MAX_K) })); }} aria-label="缩小">
            −
          </button>
          <span className="pc-zoom-val">{Math.round(view.k * 100)}%</span>
          <button type="button" onClick={() => { userMoved.current = true; setView((v) => ({ ...v, k: clamp(v.k + 0.12, MIN_K, MAX_K) })); }} aria-label="放大">
            +
          </button>
          <button type="button" onClick={() => { userMoved.current = false; fit(); }} aria-label="适配窗口">适配</button>
          <button
            type="button"
            className={mini ? "is-on" : undefined}
            aria-pressed={mini}
            aria-label="小地图"
            title="小地图：看整体编排，点一下跳到那儿"
            onClick={() => setMini((value) => !value)}
          >
            小地图
          </button>
        </div>
        {selSet.length > 1 ? <span className="pc-selcount">已选 {selSet.length}</span> : null}
        {toolbarExtra}
      </div>

      <div className="pc-world" style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.k})` }}>
        {null}

        <EdgeLayer
          uidSeed={uidSeed}
          edges={edges}
          hiddenKinds={hiddenKinds}
          positionOf={positionOf}
          pos={pos}
          view={view}
          size={size}
          edgeSel={edgeSel}
          hoverEdge={hoverEdge}
          setHoverEdge={setHoverEdge}
          readonly={readonly}
          canDelete={Boolean(onEdgeDelete)}
          onPick={onEdgePick}
          onDelete={deleteEdgeRef}
          onContextMenu={onEdgeContextMenu}
          link={link}
        />

        {marquee ? (
          <div
            className="pc-marquee"
            style={{
              left: Math.min(marquee.x1, marquee.x2),
              top: Math.min(marquee.y1, marquee.y2),
              width: Math.abs(marquee.x2 - marquee.x1),
              height: Math.abs(marquee.y2 - marquee.y1),
            }}
          />
        ) : null}

        {nodes.map((node) => (
          <PlanNodeCard
            key={node.uid}
            node={node}
            point={positionOf(node.uid)}
            selected={selSet.includes(node.uid)}
            primary={selected === node.uid}
            editing={editing}
            linkTarget={link?.over === node.uid}
            compact={compact}
            readonly={readonly}
            editBusy={editBusy}
            runNodes={runNodes}
            nodeTypes={nodeTypes}
            roles={roles}
            onPointerDown={onNodeDown}
            onContextMenu={onNodeContextMenu}
            onEnterEdit={beginEdit}
            onSelect={onSelect}
            onHandleDown={onHandleDown}
            onTaskOpen={onTaskOpen}
            onDraftChange={patchDraft}
            onCommit={commitEdit}
            onCancel={cancelEdit}
            registerRef={registerNodeRef}
          />
        ))}
      </div>

      {menu ? (
        <CanvasMenu
          menu={menu}
          nodes={nodes}
          size={size}
          selSet={selSet}
          readonly={readonly}
          canEdit={Boolean(onNodeEdit)}
          canDeleteEdges={Boolean(onEdgeDelete)}
          canDeleteNodes={Boolean(onNodesDelete)}
          canAddNode={Boolean(onAddNode)}
          onClose={() => setMenu(null)}
          onEdit={beginEdit}
          onOpen={(uid) => onOpen?.(uid)}
          onDisconnect={(uid) => {
            edges
              .filter((edge) => edge.from === uid || edge.to === uid)
              .forEach((edge) => onEdgeDelete?.(edge.from, edge.to, edge.kind ?? "flow"));
          }}
          onDeleteNode={requestNodesDelete}
          onDeleteEdge={deleteEdgeRef}
          onAddNode={() => onAddNode?.()}
          onFit={() => {
            userMoved.current = false;
            fit();
          }}
          onSelectAll={() => setSelSet(nodes.map((node) => node.uid))}
          onSelect={onSelect}
        />
      ) : null}

      {confirmNodes ? (
        <div className="pc-confirm" data-ui role="alertdialog" aria-label="确认删除节点">
          <span className="pc-confirm-text">
            删除 {confirmNodes.length} 个节点？
            <i>节点下还有任务时后端会拒绝删除。</i>
          </span>
          <button type="button" className="pc-confirm-btn" onClick={() => setConfirmNodes(null)}>
            取消
          </button>
          <button
            type="button"
            className="pc-confirm-btn is-danger"
            onClick={() => {
              const uids = confirmNodes;
              setConfirmNodes(null);
              onNodesDelete?.(uids);
            }}
          >
            删除
          </button>
        </div>
      ) : null}

      {mini ? (
        <Minimap
          nodes={nodes}
          pos={pos}
          bounds={bounds}
          panel={miniPanel}
          svgRef={miniRef}
          pressing={miniPressing}
          onJump={miniJump}
          onClose={() => setMini(false)}
        />
      ) : null}

      <div className="pc-legend" data-ui>
        <span><i className="pc-dot is-ok" />完成</span>
        <span><i className="pc-dot is-run" />进行中</span>
        <span><i className="pc-dot is-wait" />等待中</span>
        <span><i className="pc-dot is-idle" />未开始</span>
        <span><i className="pc-dot is-bad" />失败</span>
      </div>

      {!readonly && nodes.length > 0 ? (
        <div className="pc-help" data-ui>
          <span>双击节点编辑</span>
          <span>Shift 拖框选</span>
          <span>Delete 删节点 / 删连线</span>
          <span>Ctrl+Z 撤销</span>
        </div>
      ) : null}

      {nodes.length === 0 ? <div className="pc-empty">{emptyHint}</div> : null}
    </div>
  );
}
