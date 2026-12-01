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
import { Icon } from "../icons";
import type { PlanEdgeKind } from "../../../api/types";
import { nodeVisual } from "./node-visual";
/** ------------------------------------------------------------------
 * 画布依赖：类型、度量、几何、着色都在 ./canvas/ 下。
 * 这里保留同名再导出，外部从 "plan-canvas" 导入的符号面不变。
 * ------------------------------------------------------------------ */
import {
  EDGE_KINDS,
  EDGE_LOOK,
  MARKER_FILL,
  MARKERS,
  backPoints,
  edgeKeyOf,
  edgeLook,
  forwardPoints,
  ortho,
  pathMidpoint,
  roundPath,
} from "./canvas/edges";
import {
  BAND_GAP,
  COL_GAP,
  DOUBLE_PRESS_MS,
  FIT_MIN_K,
  GRID,
  HEAD_H,
  MAX_K,
  MAX_NODE_TASKS,
  MAX_ROWS,
  MIN_K,
  NODE_H,
  NODE_W,
  PAD_X,
  PAD_Y,
  ROW_GAP,
  autoLayout,
  clamp,
} from "./canvas/layout";
import { RUN_LABEL, badgeOf, runTone, shortMs, shortTokens } from "./canvas/metrics";
import type {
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
  const viewportRef = useRef<HTMLDivElement | null>(null);
  /* 展开卡的 DOM：卡片是 transform 平移画出来的，没有原生滚动区，
     「把它滚进视野」只能拿真实矩形自己算（见 revealOpenNode） */
  const nodeRefs = useRef(new Map<string, HTMLDivElement>());
  const [pos, setPos] = useState<Record<string, Point>>({});
  const [view, setView] = useState<View>({ x: 24, y: 16, k: 1 });
  /* 按下时的节点与是否真的移动过：pointerup 读 state 会拿到上一轮闭包里的旧值
     （down/up 在同一批次里，drag 还是 null），所以用 ref 记录。 */
  const pressRef = useRef<{ uid: string; x: number; y: number } | null>(null);
  const movedRef = useRef(false);
  const [drag, setDrag] = useState<{ uid: string; point: Point } | null>(null);
  const [link, setLink] = useState<{ from: string; side: LinkSide; cursor: Point; over: string | null } | null>(null);
  // 指针抬起时读不到最新的 link 状态（同一帧内的 setState 还没提交），用 ref 兜底
  const linkRef = useRef<{ from: string; side: LinkSide; cursor: Point; over: string | null } | null>(null);
  const setLinkNow = (next: { from: string; side: LinkSide; cursor: Point; over: string | null } | null) => {
    linkRef.current = next;
    setLink(next);
  };
  const [edgeSel, setEdgeSel] = useState<EdgeRef | null>(null);
  const [hoverEdge, setHoverEdge] = useState<string | null>(null);
  const [menu, setMenu] = useState<MenuState>(null);
  const [editing, setEditing] = useState<{ uid: string; draft: EditDraft } | null>(null);
  const [editBusy, setEditBusy] = useState(false);
  /** 多选：`selected` 是主选中（右侧面板认它），其余成员只在画布内参与批量删。 */
  const [selSet, setSelSet] = useState<string[]>(selected ? [selected] : []);
  const [marquee, setMarquee] = useState<{ x1: number; y1: number; x2: number; y2: number } | null>(null);
  const [confirmNodes, setConfirmNodes] = useState<string[] | null>(null);
  const editTitleRef = useRef<HTMLInputElement | null>(null);
  const lastPress = useRef<{ uid: string; at: number } | null>(null);
  const [panning, setPanning] = useState(false);
  const [mini, setMini] = useState(minimap);
  const miniRef = useRef<SVGSVGElement | null>(null);
  const miniPressing = useRef(false);
  const mode = useRef<"idle" | "pan" | "node" | "link" | "marquee">("idle");
  const origin = useRef({ x: 0, y: 0, panX: 0, panY: 0, point: { x: 0, y: 0 } });

  const laidOut = useMemo(
    () => ({ ...autoLayout(nodes, wrap), ...(positions ?? {}) }),
    [nodes, positions, wrap],
  );

  useEffect(() => {
    setPos(laidOut);
  }, [laidOut]);

  /* 外部选中变化：同一条已被多选包含就保留整组，否则收敛成单张。
     （Shift 点选会先写 selSet 再 onSelect，不能反手把它清掉。） */
  useEffect(() => {
    if (!selected) {
      setSelSet([]);
      return;
    }
    setSelSet((current) => (current.includes(selected) ? current : [selected]));
  }, [selected]);

  /** 世界坐标包围盒：fit 与小地图共用同一份计算，避免两处各算一遍对不上 */
  const bounds = useMemo(() => {
    if (nodes.length === 0) return { minX: 0, minY: 0, maxX: 0, maxY: 0, w: 1, h: 1 };
    const points = nodes.map((node) => pos[node.uid] ?? { x: 0, y: 0 });
    const minX = Math.min(...points.map((p) => p.x)) - PAD_X;
    const minY = Math.min(...points.map((p) => p.y)) - PAD_Y;
    const maxX = Math.max(...points.map((p) => p.x)) + NODE_W + PAD_X;
    const maxY = Math.max(...points.map((point) => point.y)) + NODE_H + PAD_Y;
    return { minX, minY, maxX, maxY, w: Math.max(maxX - minX, 1), h: Math.max(maxY - minY, 1) };
  }, [nodes, pos]);

  const toWorld = useCallback(
    (clientX: number, clientY: number): Point => {
      const box = viewportRef.current?.getBoundingClientRect();
      if (!box) return { x: 0, y: 0 };
      return { x: (clientX - box.left - view.x) / view.k, y: (clientY - box.top - view.y) / view.k };
    },
    [view.x, view.y, view.k],
  );

  const fit = useCallback(() => {
    const box = viewportRef.current?.getBoundingClientRect();
    if (!box || nodes.length === 0) return;
    const { minX, minY, w, h } = bounds;
    // 缩得太小会看不清卡片文字，宁可让用户横向拖动
    const k = clamp(Math.min((box.width - 24) / w, (box.height - 24) / h), FIT_MIN_K, 1);
    setView({ k, x: (box.width - w * k) / 2 - minX * k, y: (box.height - h * k) / 2 - minY * k });
  }, [nodes.length, bounds]);

  /** 把某个世界坐标点摆到视口中央（小地图点击/拖动用） */
  const centerOn = useCallback(
    (point: Point) => {
      const box = viewportRef.current?.getBoundingClientRect();
      if (!box) return;
      setView((current) => ({
        ...current,
        x: box.width / 2 - point.x * current.k,
        y: box.height / 2 - point.y * current.k,
      }));
    },
    [],
  );

  /** 展开卡被视口切掉时，把整个世界挪一小段，让它整张露出来；不动缩放。
      transform 平移的画布没有可滚的滚动区，原生 scrollIntoView 会去滚外层页面
      （把整个工作台顶走），所以这里按真实矩形自己算一次「nearest」。 */
  const revealOpenNode = useCallback((uid: string) => {
    const card = nodeRefs.current.get(uid);
    const viewport = viewportRef.current;
    if (!card || !viewport) return;
    const rect = card.getBoundingClientRect();
    const box = viewport.getBoundingClientRect();
    const margin = 10;
    let dx = 0;
    let dy = 0;
    if (rect.height >= box.height - margin * 2) {
      // 卡比视口还高：只保证顶部露出来，剩下的交给用户拖
      if (rect.top < box.top + margin) dy = box.top + margin - rect.top;
    } else if (rect.bottom > box.bottom - margin) {
      dy = box.bottom - margin - rect.bottom;
    } else if (rect.top < box.top + margin) {
      dy = box.top + margin - rect.top;
    }
    if (rect.right > box.right - margin) dx = box.right - margin - rect.right;
    else if (rect.left < box.left + margin) dx = box.left + margin - rect.left;
    // 已经看得见就一点都不挪：不抢用户手动的平移
    if (dx === 0 && dy === 0) return;
    setView((current) => ({ ...current, x: current.x + dx, y: current.y + dy }));
  }, []);

  /* 只在「某张卡刚被点开」这一次把它带进视野；点开之前的展开集合作为基线。
     之后的状态刷新 / 数据换源都只更新基线，不会再把画面拽走。 */
  const openSeen = useRef<Set<string> | null>(null);
  useEffect(() => {
    const now = new Set(nodes.filter((node) => node.open).map((node) => node.uid));
    const seen = openSeen.current;
    openSeen.current = now;
    if (!seen) return; // 首帧只登记：一进页面就自己跳一下很吓人
    let latest: string | null = null;
    for (const uid of now) if (!seen.has(uid)) latest = uid;
    if (latest) revealOpenNode(latest);
  }, [nodes, revealOpenNode]);

  // 画布尺寸：用于「视口裁剪」（屏幕外的边不画，避免长斜线横穿可视区）
  const [size, setSize] = useState({ w: 0, h: 0 });
  useEffect(() => {
    const box = viewportRef.current;
    if (!box) return;
    const observer = new ResizeObserver(([entry]) => {
      setSize({ w: Math.round(entry.contentRect.width), h: Math.round(entry.contentRect.height) });
    });
    observer.observe(box);
    setSize({ w: box.clientWidth, h: box.clientHeight });
    return () => observer.disconnect();
  }, []);

  // 首次进入与视口尺寸变化时自动适配；用户一旦自己缩放/平移，就不再打扰
  const userMoved = useRef(false);
  useEffect(() => {
    if (!size.w || !size.h || nodes.length === 0) return;
    if (userMoved.current) return;
    if (!pos[nodes[0].uid]) return;
    fit();
  }, [size.w, size.h, nodes, pos, fit]);

  // fitKey 变化 = 明确要求重新适配（进出全屏、切换数据源），此时无视 userMoved
  const lastFitKey = useRef(fitKey);
  useEffect(() => {
    if (lastFitKey.current === fitKey) return;
    lastFitKey.current = fitKey;
    if (!size.w || !size.h || nodes.length === 0) return;
    userMoved.current = false;
    fit();
  }, [fitKey, fit, size.w, size.h, nodes.length]);

  function focusCanvas() {
    viewportRef.current?.focus({ preventScroll: true });
  }

  function localPoint(clientX: number, clientY: number): Point {
    const box = viewportRef.current?.getBoundingClientRect();
    return { x: clientX - (box?.left ?? 0), y: clientY - (box?.top ?? 0) };
  }

  function clearTransient() {
    setMenu(null);
    setConfirmNodes(null);
    setMarquee(null);
  }

  /* React 把 wheel 监听在 root 上且是 passive 的，onWheel 里的 preventDefault 拦不住
     浏览器缩放（⌘/Ctrl+滚轮会整页放大）。缩放是画布的核心手势，所以自己挂一个
     non-passive 的监听，顺便把「最小缩放 / 光标为锚点」都收在这一处。 */
  useEffect(() => {
    const el = viewportRef.current;
    if (!el) return;
    function onNativeWheel(event: WheelEvent) {
      if (mode.current === "link") return;
      userMoved.current = true;
      setMenu(null);
      const box = el!.getBoundingClientRect();
      if (event.ctrlKey || event.metaKey) {
        event.preventDefault();
        const cx = event.clientX - box.left;
        const cy = event.clientY - box.top;
        setView((current) => {
          const next = clamp(current.k * (1 - event.deltaY * 0.0016), MIN_K, MAX_K);
          return {
            k: next,
            x: cx - ((cx - current.x) / current.k) * next,
            y: cy - ((cy - current.y) / current.k) * next,
          };
        });
        return;
      }
      // 触控板横滑/竖滑都算平移：图表是双轴的，别只认 deltaY
      if (event.deltaX || event.deltaY) {
        event.preventDefault();
        setView((current) => ({
          ...current,
          x: current.x - event.deltaX,
          y: current.y - event.deltaY,
        }));
      }
    }
    el.addEventListener("wheel", onNativeWheel, { passive: false });
    return () => el.removeEventListener("wheel", onNativeWheel);
  }, []);

  function onBackgroundDown(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    const target = event.target as HTMLElement;
    if (target.closest("[data-node]") || target.closest("[data-ui]")) return;
    // 阻止浏览器原生 drag（否则把节点拖到标题栏会被浏览器当成“拖放打开新标签”）
    event.preventDefault();
    focusCanvas();
    if (menu) setMenu(null);
    if (confirmNodes) setConfirmNodes(null);
    if (editing) cancelEdit();
    if (event.shiftKey && !readonly) {
      mode.current = "marquee";
      const world = toWorld(event.clientX, event.clientY);
      setMarquee({ x1: world.x, y1: world.y, x2: world.x, y2: world.y });
      (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
      return;
    }
    mode.current = "pan";
    setPanning(true);
    origin.current = { x: event.clientX, y: event.clientY, panX: view.x, panY: view.y, point: { x: 0, y: 0 } };
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
    onSelect(null);
    setEdgeSel(null);
    setSelSet([]);
  }

  function onNodeDown(event: ReactPointerEvent<HTMLDivElement>, uid: string) {
    if (event.button !== 0) return;
    if (editing?.uid === uid) return;
    event.preventDefault();
    userMoved.current = true;
    const target = event.target as HTMLElement;
    if (target.closest("[data-handle]")) return;
    if (target.closest("[data-ui]")) return;
    (event.currentTarget as HTMLElement).focus({ preventScroll: true });
    event.stopPropagation();
    setEdgeSel(null);
    setMenu(null);
    /* 按下时什么都不做：一按下就打开面板会让拖动变成「边拖边弹窗」，
       真正的打开动作放在 onPointerUp 的「没移动」分支里。 */
    if (event.shiftKey && !readonly) {
      toggleNodeSelection(uid);
      return;
    }
    if (readonly) {
      setSelSet([uid]);
      return;
    }
    mode.current = "node";
    // 按下即选中：拖动后按 Delete 应该删掉手里这张卡，而不是上一次选中的那张。
    if (!selSet.includes(uid)) setSelSet([uid]);
    onSelect?.(uid);
    origin.current = {
      x: event.clientX,
      y: event.clientY,
      panX: view.x,
      panY: view.y,
      point: pos[uid] ?? { x: 0, y: 0 },
    };
    pressRef.current = { uid, x: event.clientX, y: event.clientY };
    movedRef.current = false;
    setDrag({ uid, point: origin.current.point });
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
  }

  function onHandleDown(event: ReactPointerEvent<HTMLElement>, uid: string, side: LinkSide) {
    if (readonly || !onConnect) return;
    event.stopPropagation();
    event.preventDefault();
    focusCanvas();
    mode.current = "link";
    const world = toWorld(event.clientX, event.clientY);
    setLinkNow({ from: uid, side, cursor: world, over: null });
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
  }

  function onPointerMove(event: ReactPointerEvent<HTMLDivElement>) {
    if (mode.current === "pan") {
      setView((current) => ({
        ...current,
        x: origin.current.panX + (event.clientX - origin.current.x),
        y: origin.current.panY + (event.clientY - origin.current.y),
      }));
      return;
    }
    if (mode.current === "marquee" && marquee) {
      const world = toWorld(event.clientX, event.clientY);
      setMarquee({ ...marquee, x2: world.x, y2: world.y });
      return;
    }
    if (mode.current === "node" && drag) {
      const raw = Math.hypot(event.clientX - origin.current.x, event.clientY - origin.current.y);
      if (raw > 2) movedRef.current = true;
      const dx = (event.clientX - origin.current.x) / view.k;
      const dy = (event.clientY - origin.current.y) / view.k;
      const snap = (value: number) => Math.round(value / GRID) * GRID;
      const point = { x: snap(origin.current.point.x + dx), y: snap(origin.current.point.y + dy) };
      setDrag({ uid: drag.uid, point });
      return;
    }
    if (mode.current === "link" && link) {
      const world = toWorld(event.clientX, event.clientY);
      const over = nodes.find((node) => {
        const p = pos[node.uid];
        return p && world.x >= p.x && world.x <= p.x + NODE_W && world.y >= p.y && world.y <= p.y + NODE_H;
      });
      setLinkNow({ ...link, cursor: world, over: over && over.uid !== link.from ? over.uid : null });
    }
  }

  function onPointerUp(event: ReactPointerEvent<HTMLDivElement>) {
    if (mode.current === "marquee" && marquee) {
      const left = Math.min(marquee.x1, marquee.x2);
      const right = Math.max(marquee.x1, marquee.x2);
      const top = Math.min(marquee.y1, marquee.y2);
      const bottom = Math.max(marquee.y1, marquee.y2);
      const picked = nodes
        .filter((node) => {
          const p = pos[node.uid];
          if (!p) return false;
          return p.x + NODE_W >= left && p.x <= right && p.y + NODE_H >= top && p.y <= bottom;
        })
        .map((node) => node.uid);
      setMarquee(null);
      setSelSet(picked);
      if (picked.length > 0) onSelect(picked[0]);
      mode.current = "idle";
      if ((event.currentTarget as HTMLElement).hasPointerCapture(event.pointerId)) {
        (event.currentTarget as HTMLElement).releasePointerCapture(event.pointerId);
      }
      return;
    }
    if (mode.current === "node" && !movedRef.current) {
      const pressed = pressRef.current;
      pressRef.current = null;
      setDrag(null);
      mode.current = "idle";
      if ((event.currentTarget as HTMLElement).hasPointerCapture(event.pointerId)) {
        (event.currentTarget as HTMLElement).releasePointerCapture(event.pointerId);
      }
      if (!pressed || readonly) return;
      const now = Date.now();
      const last = lastPress.current;
      if (last && last.uid === pressed.uid && now - last.at < DOUBLE_PRESS_MS) {
        lastPress.current = null;
        beginEdit(pressed.uid);
        return;
      }
      lastPress.current = { uid: pressed.uid, at: now };
      onOpen?.(pressed.uid);
      return;
    }
    pressRef.current = null;
    if (mode.current === "node" && drag) {
      // 只是点了一下（没真正移动）就不要写布局，避免每次点击都 PATCH 一次坐标
      const moved = drag.point.x !== origin.current.point.x || drag.point.y !== origin.current.point.y;
      setPos((current) => ({ ...current, [drag.uid]: drag.point }));
      if (moved) onMove?.(drag.uid, drag.point);
      else onOpen?.(drag.uid);
      setDrag(null);
    }
    if (mode.current === "link" && link) {
      const active = linkRef.current;
      if (active?.over) {
        if (active.side === "out") onConnect?.(active.from, active.over);
        else onConnect?.(active.over, active.from);
      }
      setLinkNow(null);
    }
    if (mode.current === "pan") setPanning(false);
    mode.current = "idle";
    if ((event.currentTarget as HTMLElement).hasPointerCapture(event.pointerId)) {
      (event.currentTarget as HTMLElement).releasePointerCapture(event.pointerId);
    }
  }

  /* ---------- 选择 / 编辑 ---------- */

  function toggleNodeSelection(uid: string) {
    setSelSet((current) => {
      const next = current.includes(uid)
        ? current.filter((item) => item !== uid)
        : [...current, uid];
      return next.length > 0 ? next : [uid];
    });
    onSelect(uid);
  }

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

  function onEdgeContextMenu(event: ReactMouseEvent<SVGPathElement>, edge: CanvasEdge) {
    event.preventDefault();
    event.stopPropagation();
    const point = localPoint(event.clientX, event.clientY);
    const ref: EdgeRef = { from: edge.from, to: edge.to, kind: edge.kind ?? "flow" };
    setEdgeSel(ref);
    onSelect(edge.to);
    setMenu({ kind: "edge", x: point.x, y: point.y, edge: ref });
  }

  /* ---------- 小地图：只读节点矩形 + 当前视口框，点一下把那儿挪到中央 ---------- */
  const MINI_W = 196;
  const miniH = Math.round(clamp((MINI_W * bounds.h) / bounds.w, 68, 150));
  const miniK = Math.min(MINI_W / bounds.w, miniH / bounds.h);
  const miniView = {
    x: -view.x / view.k,
    y: -view.y / view.k,
    w: size.w / view.k,
    h: size.h / view.k,
  };

  function miniJump(event: ReactPointerEvent<SVGSVGElement>) {
    const box = miniRef.current?.getBoundingClientRect();
    if (!box) return;
    const px = ((event.clientX - box.left) / box.width) * MINI_W;
    const py = ((event.clientY - box.top) / box.height) * miniH;
    centerOn({ x: bounds.minX + px / miniK, y: bounds.minY + py / miniK });
  }

  const positionOf = (uid: string) => (drag?.uid === uid ? drag.point : pos[uid] ?? { x: 0, y: 0 });

  /** 阶段列头不再画（用户要干净的画布）：保留列间距计算，见 buildLayout 的 HEAD_H */

  /** 回退边各自的走廊车道：多条回退边不会叠在同一条线上 */
  const backLanes = useMemo(() => {
    const lanes = new Map<number, number>();
    let next = 0;
    edges.forEach((edge, index) => {
      const kind = edge.kind ?? "flow";
      if (kind === "rework" || kind === "reject") {
        lanes.set(index, next);
        next += 1;
      }
    });
    return lanes;
  }, [edges]);

  const menuStyle = menu
    ? {
        left: Math.max(8, Math.min(menu.x, Math.max(8, size.w - 214))),
        top: Math.max(8, Math.min(menu.y, Math.max(8, size.h - 190))),
      }
    : undefined;
  const menuNode = menu?.kind === "node" ? nodes.find((node) => node.uid === menu.uid) : undefined;
  const menuEdge = menu?.kind === "edge" ? menu.edge : null;

  return (
    <div
      className={`pc-canvas${panning ? " is-panning" : ""}${link ? " is-linking" : ""}${marquee ? " is-marquee" : ""}`}
      ref={viewportRef}
      onPointerDown={onBackgroundDown}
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

        <svg className="pc-edges" width="1" height="1" aria-hidden="true">
          <defs>
            {/* 每种边一个箭头：颜色跟线走，粗细按 strokeWidth 缩放；
                markerUnits=userSpaceOnUse 时箭尖不随线宽变化，1.6 / 2.0 的线看起来一样利落 */}
            {MARKERS.map((marker) => (
              <marker
                key={marker}
                id={`pc-arrow-${uidSeed}-${marker}`}
                viewBox="0 0 10 10"
                refX="8.2"
                refY="5"
                markerWidth="7.5"
                markerHeight="7.5"
                orient="auto"
                markerUnits="userSpaceOnUse"
              >
                <path d="M 0 1 L 9 5 L 0 9 z" fill={MARKER_FILL[marker]} />
              </marker>
            ))}
          </defs>
          {edges.map((edge, edgeIndex) => {
            const kind = edge.kind ?? "flow";
            if (hiddenKinds?.includes(kind)) return null;
            const from = positionOf(edge.from);
            const to = positionOf(edge.to);
            if (!from || !to) return null;
            if (size.w > 0) {
              const margin = 48;
              const left = (-view.x - margin) / view.k;
              const top = (-view.y - margin) / view.k;
              const right = (size.w - view.x + margin) / view.k;
              const bottom = (size.h - view.y + margin) / view.k;
              const covers = (p: Point) =>
                p.x + NODE_W > left && p.x < right && p.y + NODE_H > top && p.y < bottom;
              if (!covers(from) || !covers(to)) return null;
            }
            const back = kind === "rework" || kind === "reject";
            const points = back
              ? backPoints(from, to, backLanes.get(edgeIndex) ?? 0)
              : forwardPoints(
                  { x: from.x + NODE_W, y: from.y + NODE_H / 2 },
                  { x: to.x, y: to.y + NODE_H / 2 },
                  edgeIndex,
                );
            /* 回退边给更大的圆角：绕回来的一圈读起来是「回头」，而不是又一条折线 */
            const path = roundPath(points, back ? 16 : undefined);
            const look = edgeLook(kind, edge.critical);
            /* flow 是默认线型，不挂 pill（满屏 FLOW 会把图糊掉）；只有 label 或
               非默认 kind（返工/驳回/逻辑）才在线上标一个字，对应参考图的「logic」 */
            const label = (edge.label ?? "").trim() || (kind === "flow" ? "" : kind.toUpperCase());
            const pillW = label ? Math.max(26, label.length * 5.6 + 12) : 0;
            const mid = pathMidpoint(points);
            const key = edgeKeyOf(edge);
            const active =
              edgeSel?.from === edge.from && edgeSel?.to === edge.to && edgeSel.kind === kind;
            const showKill = !readonly && Boolean(onEdgeDelete) && (active || hoverEdge === key);
            return (
              <g
                key={key}
                className={`pc-edge is-${kind}${edge.critical ? " is-critical" : ""}${active ? " is-on" : ""}${hoverEdge === key ? " is-hover" : ""}`}
                data-kind={kind}
                onPointerEnter={() => setHoverEdge(key)}
                onPointerLeave={() => setHoverEdge((current) => (current === key ? null : current))}
              >
                <title>{edge.condition ? `${kind.toUpperCase()} · ${edge.condition}` : label}</title>
                <path
                  className="pc-edge-hit"
                  d={path}
                  onPointerDown={(event) => {
                    event.stopPropagation();
                    focusCanvas();
                    setEdgeSel({ from: edge.from, to: edge.to, kind });
                    onSelect(edge.to);
                  }}
                  onContextMenu={(event) => onEdgeContextMenu(event, edge)}
                />
                <path
                  className="pc-edge-line"
                  d={path}
                  stroke={look.color}
                  strokeWidth={look.width}
                  strokeDasharray={look.dash}
                  markerEnd={`url(#pc-arrow-${uidSeed}-${look.marker})`}
                />
                <g transform={`translate(${mid.x}, ${mid.y})`} pointerEvents="none">
                  {label ? (
                    <>
                      <rect
                        className="pc-edge-chip-bg"
                        x={-pillW / 2}
                        y={-7}
                        width={pillW}
                        height={14}
                        rx={7}
                        stroke={look.color}
                      />
                      <text className="pc-edge-chip" textAnchor="middle" y={3} fill={look.color}>
                        {label}
                      </text>
                    </>
                  ) : null}
                </g>
                {showKill ? (
                  /* 边中点的删除按钮：悬停即出现，点一下即删（不用先选中再按 Delete） */
                  <g
                    className="pc-edge-kill"
                    transform={`translate(${mid.x + pillW / 2 + 12}, ${mid.y})`}
                    onPointerDown={(event) => {
                      event.stopPropagation();
                      event.preventDefault();
                    }}
                    onClick={(event) => {
                      event.stopPropagation();
                      deleteEdgeRef({ from: edge.from, to: edge.to, kind });
                    }}
                  >
                    <title>删除这条连线</title>
                    <circle r={7.5} stroke={look.color} />
                    <path d="M -2.6 -2.6 L 2.6 2.6 M 2.6 -2.6 L -2.6 2.6" stroke={look.color} />
                  </g>
                ) : null}
              </g>
            );
          })}
          {link ? (
            <path
              className="pc-edge-temp"
              d={ortho(
                link.side === "out"
                  ? { x: (pos[link.from]?.x ?? 0) + NODE_W, y: (pos[link.from]?.y ?? 0) + NODE_H / 2 }
                  : { x: pos[link.from]?.x ?? 0, y: (pos[link.from]?.y ?? 0) + NODE_H / 2 },
                link.over
                  ? {
                      x: link.side === "out"
                        ? pos[link.over]?.x ?? 0
                        : (pos[link.over]?.x ?? 0) + NODE_W,
                      y: (pos[link.over]?.y ?? 0) + NODE_H / 2,
                    }
                  : link.cursor,
              )}
            />
          ) : null}
        </svg>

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
          const isSel = selSet.includes(node.uid);
          const isPrimary = selected === node.uid;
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
              key={node.uid}
              data-node
              ref={(el) => {
                if (el) nodeRefs.current.set(node.uid, el);
                else nodeRefs.current.delete(node.uid);
              }}
              draggable={false}
              className={`pc-node is-${node.tone}${node.open ? " is-open" : ""}${isSel ? " is-on" : ""}${isPrimary ? " is-primary" : ""}${isEditing ? " is-editing" : ""}${link?.over === node.uid ? " is-target" : ""}${compact ? " is-compact" : ""}`}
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
                } as React.CSSProperties
              }
              onPointerDown={(event) => onNodeDown(event, node.uid)}
              onContextMenu={(event) => onNodeContextMenu(event, node.uid)}
              role="button"
              tabIndex={0}
              aria-pressed={isSel}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  event.stopPropagation();
                  beginEdit(node.uid);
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
                      cancelEdit();
                    } else if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
                      event.preventDefault();
                      void commitEdit();
                    } else if (event.key === "Enter" && !(event.target instanceof HTMLTextAreaElement)) {
                      event.preventDefault();
                      void commitEdit();
                    }
                  }}
                >
                  <input
                    ref={editTitleRef}
                    className="pc-edit-input"
                    value={editing.draft.title}
                    autoFocus
                    placeholder="节点名称"
                    onChange={(event) =>
                      setEditing((current) =>
                        current ? { ...current, draft: { ...current.draft, title: event.target.value } } : current,
                      )
                    }
                  />
                  <div className="pc-edit-row">
                    {nodeTypes && nodeTypes.length > 0 ? (
                      <select
                        className="pc-edit-select"
                        value={editing.draft.typeKey}
                        title="节点类型"
                        onChange={(event) =>
                          setEditing((current) =>
                            current
                              ? { ...current, draft: { ...current.draft, typeKey: event.target.value } }
                              : current,
                          )
                        }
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
                        onChange={(event) =>
                          setEditing((current) =>
                            current
                              ? { ...current, draft: { ...current.draft, roleKey: event.target.value } }
                              : current,
                          )
                        }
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
                    onChange={(event) =>
                      setEditing((current) =>
                        current ? { ...current, draft: { ...current.draft, description: event.target.value } } : current,
                      )
                    }
                  />
                  <div className="pc-edit-actions">
                    <button type="button" className="pc-edit-btn" onClick={cancelEdit} disabled={editBusy}>
                      取消
                    </button>
                    <button
                      type="button"
                      className="pc-edit-btn is-primary"
                      onClick={() => void commitEdit()}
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
                <span
                  className="pc-node-tasks"
                  onPointerDown={(event) => event.stopPropagation()}
                >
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
                      <span className="pc-node-task-sub">
                        {task.version ? `v${task.version}` : "未建档"}
                      </span>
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
        })}
      </div>

      {menu ? (
        <div className="pc-menu" data-ui style={menuStyle} role="menu">
          {menu.kind === "edge" && menuEdge ? (
            <>
              <div className="pc-menu-head">
                {menuEdge.from.replace(/^node:/, "")} → {menuEdge.to.replace(/^node:/, "")}
                <span className="pc-menu-kind">{menuEdge.kind.toUpperCase()}</span>
              </div>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item is-danger"
                onClick={() => deleteEdgeRef(menuEdge)}
              >
                删除这条连线
              </button>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item"
                onClick={() => {
                  setMenu(null);
                  onSelect(menuEdge.from);
                }}
              >
                选中上游节点
              </button>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item"
                onClick={() => {
                  setMenu(null);
                  onSelect(menuEdge.to);
                }}
              >
                选中下游节点
              </button>
            </>
          ) : null}
          {menu.kind === "node" && menuNode ? (
            <>
              <div className="pc-menu-head">
                {menuNode.badge ?? menuNode.uid}
                <span className="pc-menu-kind">{menuNode.typeKey ?? "NODE"}</span>
              </div>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item"
                disabled={readonly || !onNodeEdit}
                onClick={() => beginEdit(menuNode.uid)}
              >
                编辑节点
              </button>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item"
                onClick={() => {
                  setMenu(null);
                  onOpen?.(menuNode.uid);
                }}
              >
                {menuNode.open ? "收起任务" : "展开任务"}
              </button>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item"
                disabled={readonly || !onEdgeDelete}
                onClick={() => {
                  setMenu(null);
                  edges
                    .filter((edge) => edge.from === menuNode.uid || edge.to === menuNode.uid)
                    .forEach((edge) => onEdgeDelete?.(edge.from, edge.to, edge.kind ?? "flow"));
                }}
              >
                断开相关连线
              </button>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item is-danger"
                disabled={readonly || !onNodesDelete}
                onClick={() => requestNodesDelete(selSet.includes(menuNode.uid) ? selSet : [menuNode.uid])}
              >
                删除节点
              </button>
            </>
          ) : null}
          {menu.kind === "canvas" ? (
            <>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item"
                disabled={readonly || !onAddNode}
                onClick={() => {
                  setMenu(null);
                  onAddNode?.();
                }}
              >
                新建节点
              </button>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item"
                onClick={() => {
                  setMenu(null);
                  userMoved.current = false;
                  fit();
                }}
              >
                适配视图
              </button>
              <button
                type="button"
                role="menuitem"
                className="pc-menu-item"
                onClick={() => {
                  setMenu(null);
                  setSelSet(nodes.map((node) => node.uid));
                }}
              >
                全选节点
              </button>
            </>
          ) : null}
        </div>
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
        <div className="pc-mini" data-ui>
          <div className="pc-mini-head">
            <span>总览</span>
            <button type="button" className="pc-mini-close" aria-label="关闭小地图" onClick={() => setMini(false)}>
              ×
            </button>
          </div>
          <svg
            ref={miniRef}
            className="pc-mini-map"
            width={MINI_W}
            height={miniH}
            viewBox={`0 0 ${MINI_W} ${miniH}`}
            role="presentation"
            onPointerDown={(event) => {
              // 别让画布的平移/框选接住这串指针事件
              event.stopPropagation();
              event.preventDefault();
              miniPressing.current = true;
              event.currentTarget.setPointerCapture(event.pointerId);
              miniJump(event);
            }}
            onPointerMove={(event) => {
              if (!miniPressing.current) return;
              event.stopPropagation();
              miniJump(event);
            }}
            onPointerUp={(event) => {
              miniPressing.current = false;
              if (event.currentTarget.hasPointerCapture(event.pointerId)) {
                event.currentTarget.releasePointerCapture(event.pointerId);
              }
            }}
            onPointerCancel={() => {
              miniPressing.current = false;
            }}
          >
            <rect className="pc-mini-bg" x={0} y={0} width={MINI_W} height={miniH} rx={5} />
            {nodes.map((node) => {
              const point = pos[node.uid];
              if (!point) return null;
              return (
                <rect
                  key={node.uid}
                  className={`pc-mini-node is-${node.tone}`}
                  x={(point.x - bounds.minX) * miniK}
                  y={(point.y - bounds.minY) * miniK}
                  width={Math.max(NODE_W * miniK, 3)}
                  height={Math.max(NODE_H * miniK, 2)}
                  rx={1.5}
                />
              );
            })}
            <rect
              className="pc-mini-view"
              x={(miniView.x - bounds.minX) * miniK}
              y={(miniView.y - bounds.minY) * miniK}
              width={Math.max(miniView.w * miniK, 8)}
              height={Math.max(miniView.h * miniK, 8)}
              rx={3}
            />
          </svg>
        </div>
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
