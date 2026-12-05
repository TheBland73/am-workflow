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
import { GRID, MAX_K, MIN_K, clamp, nodePosition } from "./canvas/layout";
import { overlaySignature } from "./canvas/metrics";
import type {
  CanvasEdge,
  CanvasLinkDraft,
  CanvasPerfSnapshot,
  EdgeRef,
  MenuState,
  NodeSize,
  PlanCanvasProps,
  Point,
  View,
} from "./canvas/types";

export type {
  CanvasEdge,
  CanvasLinkDraft,
  CanvasLinkReason,
  CanvasLinkResult,
  CanvasNode,
  CanvasPerfSnapshot,
  EdgeRef,
  LinkSide,
  MenuState,
  NodeTone,
  NodeSize,
  PlanCanvasProps,
  Point,
  RunNodeBadge,
  View,
} from "./canvas/types";
export { EDGE_KINDS, EDGE_LOOK } from "./canvas/edges";

/** 空集合常量：拖拽结束 / 没有穿越时复用同一个引用，`memo` 才不会被新 Set 打穿 */
const NO_NODES: ReadonlySet<string> = Object.freeze(new Set<string>()) as ReadonlySet<string>;

/**
 * 计划图谱画布：编排图和运行图是同一张图。
 * 纯 React + SVG：平移、缩放、拖节点、拖拽连线、选中连线删除、阶段分列。
 * 不依赖 @xyflow/react（已从依赖里移除）。
 *
 * 三条渲染规则：
 *   1) 节点按「家族」上色（node-visual.ts），状态只留在小圆点 + 左侧细条上；
 *   2) 边按 kind 区分线型，走线由 route/ 的正交路由引擎算（有价穿越会把被穿节点标出来）；
 *   3) 卡片只读——节点代表一种节点类型，类型在新增时选，不在这里改；
 *      卡片下方列的是它挂载的任务，点一下跳到左侧任务栏。
 *
 * 性能约定（spec §5 / §7.2）：
 *   - `EdgeLayer` 自己把位置/尺寸/边集压成签名做增量，PlanCanvas 只传稳定的 positionOf；
 *   - 节点半透明在这一层**汇总**：静态并集来自 EdgeLayer，拖拽并集来自交互 hook，
 *     按节点算成排序后的字符串签名传给 memo 化的卡片，不传 Set。
 *
 * 编辑约定：
 *   - 连线：左右手柄 / 左右两条边 / Shift+节点体三条起线路（上下不可起线、也没有圆点）；
 *     中点 × 按钮、右键菜单、Delete/Backspace 三条路都能删；
 *   - 节点：右键菜单能删、能断开连线；拖动只改坐标（位置不算编排语义）；
 *   - 选择：Shift 拖框选，Delete 批量删；Ctrl+Z 的撤销栈在 PlanPage。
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
  onLinkResult,
  showLinkHints = true,
  perfDebug = false,
  routing,
  linkHitSlop,
  onEdgeDelete,
  onNodesDelete,
  onAddNode,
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
    sizes,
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
  /** 多选：`selected` 是主选中（右侧面板认它），其余成员只在画布内参与批量删。 */
  const [selSet, setSelSet] = useState<string[]>(selected ? [selected] : []);
  const [confirmNodes, setConfirmNodes] = useState<string[] | null>(null);
  /** EdgeLayer 交回的静态穿越并集；拖拽并集由交互 hook 给，两者在这里汇总 */
  const [crossedStatic, setCrossedStatic] = useState<ReadonlySet<string>>(NO_NODES);

  const focusCanvas = useCallback(() => {
    viewportRef.current?.focus({ preventScroll: true });
  }, [viewportRef]);

  const localPoint = useCallback((clientX: number, clientY: number): Point => {
    const box = viewportRef.current?.getBoundingClientRect();
    return { x: clientX - (box?.left ?? 0), y: clientY - (box?.top ?? 0) };
  }, [viewportRef]);

  const {
    mode,
    drag,
    link,
    marquee,
    panning,
    linkCrossed,
    onPanePointerDown,
    onNodePointerDown: onNodeDown,
    onHandlePointerDown: onHandleDown,
    onPointerMove,
    onPointerUp,
    onPointerCancel,
    onPointerLeave,
    cancelLink,
  } = useCanvasInteractions({
    nodes,
    edges,
    pos,
    sizes,
    view,
    readonly,
    menu,
    confirmNodes,
    selSet,
    viewportRef,
    toWorld,
    focusCanvas,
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
    onLinkResult,
    onMove,
    showLinkHints,
    linkHitSlop,
  });

  /* pointermove 次数：perfDebug 时随快照写进 window.__pcPerf（spec §5.3） */
  const pointerMoves = useRef(0);
  const handlePointerMove = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      pointerMoves.current += 1;
      onPointerMove(event);
    },
    [onPointerMove],
  );

  /* ---------- 选择 / 连线 / 删除 ---------- */

  const deleteEdgeRef = useCallback(
    (edge: EdgeRef) => {
      if (!onEdgeDelete) return;
      onEdgeDelete(edge.from, edge.to, edge.kind);
      setEdgeSel(null);
      setHoverEdge(null);
      setMenu(null);
    },
    [onEdgeDelete],
  );

  const requestNodesDelete = useCallback(
    (uids: string[]) => {
      if (readonly || !onNodesDelete || uids.length === 0) return;
      setMenu(null);
      setConfirmNodes(uids);
    },
    [onNodesDelete, readonly],
  );

  function onKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") {
      /* 拖线中按 Esc：先把预览线收掉，别让 Page 的「退出沉浸模式」把两层一起关 */
      if (link) {
        event.stopPropagation();
        cancelLink();
        return;
      }
      /* 画布自己消化掉 Esc 时才 stopPropagation：
         PlanPage 在 window 上监听 Esc 退出沉浸模式，不然一次 Esc 会把两层一起关掉。 */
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
    if (event.key === "Enter" && selSet.length === 1) {
      event.preventDefault();
      onOpen?.(selSet[0]);
    }
  }

  function onCanvasContextMenu(event: ReactMouseEvent<HTMLDivElement>) {
    /* 拖线时右键 = 放弃这次连线（spec §6.5），不再叠一个菜单上来 */
    if (link) {
      event.preventDefault();
      cancelLink();
      return;
    }
    const target = event.target as HTMLElement;
    if (target.closest("[data-ui]")) return;
    if (target.closest(".pc-edge-hit") || target.closest(".pc-edge-kill")) return;
    event.preventDefault();
    const point = localPoint(event.clientX, event.clientY);
    if (target.closest("[data-node]")) return;
    setMenu({ kind: "canvas", x: point.x, y: point.y });
  }

  const onNodeContextMenu = useCallback(
    (event: ReactMouseEvent<HTMLDivElement>, uid: string) => {
      event.preventDefault();
      event.stopPropagation();
      cancelLink();
      const point = localPoint(event.clientX, event.clientY);
      setEdgeSel(null);
      setSelSet((current) => (current.includes(uid) ? current : [uid]));
      onSelect(uid);
      setMenu({ kind: "node", x: point.x, y: point.y, uid });
    },
    [cancelLink, localPoint, onSelect],
  );

  /** 点中一条连线：焦点回画布，选中它，右侧面板跟到下游节点 */
  const onEdgePick = useCallback(
    (ref: EdgeRef, to: string) => {
      focusCanvas();
      setEdgeSel(ref);
      onSelect(to);
    },
    [focusCanvas, onSelect],
  );

  const onEdgeContextMenu = useCallback(
    (event: ReactMouseEvent<SVGPathElement>, edge: CanvasEdge) => {
      event.preventDefault();
      event.stopPropagation();
      const point = localPoint(event.clientX, event.clientY);
      const ref: EdgeRef = { from: edge.from, to: edge.to, kind: edge.kind ?? "flow" };
      setEdgeSel(ref);
      onSelect(edge.to);
      setMenu({ kind: "edge", x: point.x, y: point.y, edge: ref });
    },
    [localPoint, onSelect],
  );

  /* 唯一位置入口：拖拽中的卡读 drag.point，其余读布局坐标 */
  const positionOf = useCallback((uid: string) => nodePosition(pos, drag, uid), [pos, drag]);

  /* 拖拽并集 = 预览线扫过的节点 + 候选落点（spec §7.2 的唯一汇总点） */
  const crossedDrag = useMemo(() => {
    if (!link) return NO_NODES;
    if (!link.over && linkCrossed.size === 0) return NO_NODES;
    const out = new Set(linkCrossed);
    if (link.over) out.add(link.over);
    return out;
  }, [link, linkCrossed]);

  /* 全局并集只给开发联调看（`.is-crossing` 由 EdgeLayer 自己按 crossed 判），
     不塞给每张卡 —— 否则一个节点被穿就会让 60 张卡全重渲染 */
  const crossedAll = useMemo(() => {
    if (crossedDrag.size === 0) return crossedStatic;
    const out = new Set(crossedStatic);
    for (const uid of crossedDrag) out.add(uid);
    return out;
  }, [crossedDrag, crossedStatic]);

  useEffect(() => {
    if (!perfDebug) return;
    const current = window.__pcPerf as CanvasPerfSnapshot | undefined;
    if (current) window.__pcPerf = { ...current, pointerMoves: pointerMoves.current };
  }, [perfDebug, crossedAll]);

  /** 阶段列头不再画（用户要干净的画布）：保留列间距计算，见 buildLayout 的 HEAD_H */

  return (
    <div
      className={`pc-canvas${panning ? " is-panning" : ""}${link ? " is-linking" : ""}${marquee ? " is-marquee" : ""}`}
      ref={viewportRef}
      onPointerDown={onPanePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerCancel}
      onPointerLeave={onPointerLeave}
      onLostPointerCapture={() => {
        if (mode.current === "link") cancelLink();
      }}
      onKeyDown={onKeyDown}
      onContextMenu={onCanvasContextMenu}
      onDragStart={(event) => event.preventDefault()}
      onDrop={(event) => event.preventDefault()}
      tabIndex={0}
      role="application"
      aria-label={`计划图谱画布：${nodes.length} 个节点，${edges.length} 条依赖`}
      data-crossed={crossedAll.size > 0 ? crossedAll.size : undefined}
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
        <EdgeLayer
          uidSeed={uidSeed}
          nodes={nodes}
          edges={edges}
          hiddenKinds={hiddenKinds}
          positionOf={positionOf}
          sizes={sizes}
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
          routing={routing}
          perfDebug={perfDebug}
          pointerMoves={pointerMoves}
          onCrossedChange={setCrossedStatic}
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

        {nodes.map((node) => {
          const point = positionOf(node.uid);
          return (
            <PlanNodeCard
              key={node.uid}
              node={node}
              x={point.x}
              y={point.y}
              selected={selSet.includes(node.uid)}
              primary={selected === node.uid}
              linkTarget={link?.over === node.uid}
              overlay={overlaySignature(crossedStatic.has(node.uid), crossedDrag.has(node.uid), link?.from === node.uid)}
              compact={compact}
              readonly={readonly}
              linking={Boolean(link)}
              showLinkHints={showLinkHints}
              runNodes={runNodes}
              onPointerDown={onNodeDown}
              onContextMenu={onNodeContextMenu}
              onSelect={onSelect}
              onOpen={onOpen}
              onHandleDown={onHandleDown}
              onTaskOpen={onTaskOpen}
              registerRef={registerNodeRef}
            />
          );
        })}
      </div>

      {menu ? (
        <CanvasMenu
          menu={menu}
          nodes={nodes}
          size={size}
          selSet={selSet}
          readonly={readonly}
          canDeleteEdges={Boolean(onEdgeDelete)}
          canDeleteNodes={Boolean(onNodesDelete)}
          canAddNode={Boolean(onAddNode)}
          onClose={() => setMenu(null)}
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
          <span>双击节点看详情</span>
          <span>Shift 拖框选</span>
          <span>Delete 删节点 / 删连线</span>
          <span>Ctrl+Z 撤销</span>
        </div>
      ) : null}

      {nodes.length === 0 ? <div className="pc-empty">{emptyHint}</div> : null}
    </div>
  );
}
