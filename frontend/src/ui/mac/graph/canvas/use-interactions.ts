/**
 * 画布的指针交互：平移 / 拖节点 / 拖线 / 框选 / 滚轮缩放。
 *
 * 红线：`mode`、`origin`、`movedRef`、`pressRef` 必须待在同一个 hook 里。
 * link（拖线）、node（拖卡）、marquee（框选）三种手势共享这四份状态，
 * 拆到不同 hook 会出现「预览线慢半帧」「双击被拆成两次单击」。
 *
 * 这里只做「手势 → 状态」：不改数据、不调后端。落地（PATCH 坐标、建边、
 * 删节点）全部通过 props 里的回调交回 PlanCanvas / PlanPage。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import type {
  Dispatch,
  MutableRefObject,
  PointerEvent as ReactPointerEvent,
  RefObject,
  SetStateAction,
} from "react";
import { DOUBLE_PRESS_MS, GRID, MAX_K, MIN_K, NODE_H, NODE_W, clamp } from "./layout";
import type { CanvasNode, EdgeRef, LinkSide, MenuState, Point, View } from "./types";

type Mode = "idle" | "pan" | "node" | "link" | "marquee";

interface Origin {
  /** 按下时的屏幕坐标 */
  x: number;
  y: number;
  /** 按下时的视口平移量（pan 用） */
  panX: number;
  panY: number;
  /** 按下时节点所在的世界坐标（node 用） */
  point: Point;
}

export interface LinkDraft {
  from: string;
  side: LinkSide;
  cursor: Point;
  over: string | null;
}

export interface MarqueeRect {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

export interface DragDraft {
  uid: string;
  point: Point;
}

export interface UseCanvasInteractionsArgs {
  nodes: CanvasNode[];
  pos: Record<string, Point>;
  view: View;
  readonly: boolean;
  /** 只用到 uid：判断「这张卡正在编辑，别再起拖拽」 */
  editing: { uid: string } | null;
  menu: unknown;
  confirmNodes: string[] | null;
  selSet: string[];
  viewportRef: RefObject<HTMLDivElement | null>;
  toWorld: (clientX: number, clientY: number) => Point;
  focusCanvas: () => void;
  cancelEdit: () => void;
  beginEdit: (uid: string) => void;
  setPos: Dispatch<SetStateAction<Record<string, Point>>>;
  setView: Dispatch<SetStateAction<View>>;
  setSelSet: Dispatch<SetStateAction<string[]>>;
  setEdgeSel: Dispatch<SetStateAction<EdgeRef | null>>;
  setMenu: Dispatch<SetStateAction<MenuState>>;
  setConfirmNodes: Dispatch<SetStateAction<string[] | null>>;
  /** 用户手动平移/缩放过：自动 fit 不再打扰 */
  userMoved: MutableRefObject<boolean>;
  onSelect: (uid: string | null) => void;
  onOpen?: (uid: string) => void;
  onConnect?: (from: string, to: string) => void;
  onMove?: (uid: string, point: Point) => void;
}

export interface CanvasInteractions {
  /** 当前手势（ref：pointermove 里读，不进渲染） */
  mode: MutableRefObject<Mode>;
  drag: DragDraft | null;
  link: LinkDraft | null;
  marquee: MarqueeRect | null;
  panning: boolean;
  onPanePointerDown: (event: ReactPointerEvent<HTMLDivElement>) => void;
  onNodePointerDown: (event: ReactPointerEvent<HTMLDivElement>, uid: string) => void;
  onHandlePointerDown: (event: ReactPointerEvent<HTMLElement>, uid: string, side: LinkSide) => void;
  onPointerMove: (event: ReactPointerEvent<HTMLDivElement>) => void;
  onPointerUp: (event: ReactPointerEvent<HTMLDivElement>) => void;
}

export function useCanvasInteractions({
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
}: UseCanvasInteractionsArgs): CanvasInteractions {
  const [drag, setDrag] = useState<DragDraft | null>(null);
  const [link, setLink] = useState<LinkDraft | null>(null);
  // 指针抬起时读不到最新的 link 状态（同一帧内的 setState 还没提交），用 ref 兜底
  const linkRef = useRef<LinkDraft | null>(null);
  const [marquee, setMarquee] = useState<MarqueeRect | null>(null);
  const [panning, setPanning] = useState(false);
  /* 按下时的节点与是否真的移动过：pointerup 读 state 会拿到上一轮闭包里的旧值
     （down/up 在同一批次里，drag 还是 null），所以用 ref 记录。 */
  const pressRef = useRef<{ uid: string; x: number; y: number } | null>(null);
  const movedRef = useRef(false);
  const lastPress = useRef<{ uid: string; at: number } | null>(null);
  const mode = useRef<Mode>("idle");
  const origin = useRef<Origin>({ x: 0, y: 0, panX: 0, panY: 0, point: { x: 0, y: 0 } });

  const setLinkNow = useCallback((next: LinkDraft | null) => {
    linkRef.current = next;
    setLink(next);
  }, []);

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
  }, [mode, setMenu, setView, userMoved, viewportRef]);

  function toggleNodeSelection(uid: string) {
    setSelSet((current) => {
      const next = current.includes(uid) ? current.filter((item) => item !== uid) : [...current, uid];
      return next.length > 0 ? next : [uid];
    });
    onSelect(uid);
  }

  function onPanePointerDown(event: ReactPointerEvent<HTMLDivElement>) {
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

  function onNodePointerDown(event: ReactPointerEvent<HTMLDivElement>, uid: string) {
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

  function onHandlePointerDown(event: ReactPointerEvent<HTMLElement>, uid: string, side: LinkSide) {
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

  return {
    mode,
    drag,
    link,
    marquee,
    panning,
    onPanePointerDown,
    onNodePointerDown,
    onHandlePointerDown,
    onPointerMove,
    onPointerUp,
  };
}
