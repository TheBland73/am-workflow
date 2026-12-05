/**
 * 画布的指针交互：平移 / 拖节点 / 拖线 / 框选。
 *
 * 红线：`mode`、`origin`、`movedRef`、`pressRef` 必须待在同一个 hook 里。
 * link（拖线）、node（拖卡）、marquee（框选）三种手势共享这四份状态，
 * 拆到不同 hook 会出现「预览线慢半帧」「双击被拆成两次单击」。
 *
 * 这个文件只做「手势 → 状态」的编排：不改数据、不调后端。落地（PATCH 坐标、
 * 建边、删节点）全部通过 props 里的回调交回 PlanCanvas / PlanPage。
 *
 * 分层（各自单一职责，纯函数与副作用都下沉）：
 *   - `interaction-geometry.ts`：端口 / 最近边 / 预览折线 / 穿越集合 / 连线归一化；
 *   - `use-link-preview.ts`：拖线时「指向谁 + 谁变半透明」的一次提交；
 *   - `use-canvas-frame.ts`：pointermove 的一帧一次合并；
 *   - `use-canvas-wheel.ts`：non-passive 滚轮缩放/平移。
 *
 * 性能约定（spec §5.2）：所有返回的 handler 都用 `useCallback` + 渲染期 `latest`
 * ref 保持**引用稳定**，这样 `PlanNodeCard` 的 `memo` 不会因为「回调每帧新建」而整卡重渲染。
 */

import { useCallback, useRef, useState } from "react";
import type { PointerEvent as ReactPointerEvent } from "react";
import { DOUBLE_PRESS_MS, nodePosition, sizeOf, snapNodePoint } from "./layout";
import {
  MOVE_EPS,
  NO_CROSS,
  buildPreview,
  linkReasonOf,
  nearestSideOf,
  portPointOf,
  round,
} from "./interaction-geometry";
import type { BoxOf, CanvasInteractionArgs } from "./interaction-geometry";
import { useCanvasFrame } from "./use-canvas-frame";
import { useCanvasWheel } from "./use-canvas-wheel";
import { useLinkPreview } from "./use-link-preview";
import type { PortSide } from "./route/types";
import type {
  CanvasInteractions,
  CanvasLinkDraft,
  CanvasLinkResult,
  DragDraft,
  InteractionMode,
  MarqueeRect,
  NodeSize,
  Point,
} from "./types";

/** `duplicate` / `reverse` 需要边表：契约外挂在几何层的 `CanvasInteractionArgs` 上 */
export type { CanvasInteractionArgs } from "./interaction-geometry";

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

export function useCanvasInteractions(args: CanvasInteractionArgs): CanvasInteractions {
  const { viewportRef } = args;
  const [drag, setDrag] = useState<DragDraft | null>(null);
  const [link, setLink] = useState<CanvasLinkDraft | null>(null);
  const [marquee, setMarquee] = useState<MarqueeRect | null>(null);
  const [panning, setPanning] = useState(false);
  const [linkCrossed, setLinkCrossed] = useState<ReadonlySet<string>>(NO_CROSS);

  /* 指针抬起时读不到最新的 state（同一帧内的 setState 还没提交），全部走 ref 兜底 */
  const linkRef = useRef<CanvasLinkDraft | null>(null);
  const dragRef = useRef<DragDraft | null>(null);
  const marqueeRef = useRef<MarqueeRect | null>(null);
  const crossedRef = useRef<ReadonlySet<string>>(NO_CROSS);
  const pointerId = useRef<number | null>(null);
  /* 按下时的节点与是否真的移动过：pointerup 读 state 会拿到上一轮闭包里的旧值
     （down/up 在同一批次里，drag 还是 null），所以用 ref 记录。 */
  const pressRef = useRef<{ uid: string; x: number; y: number } | null>(null);
  const movedRef = useRef(false);
  const lastPress = useRef<{ uid: string; at: number } | null>(null);
  const mode = useRef<InteractionMode>("idle");
  const origin = useRef<Origin>({ x: 0, y: 0, panX: 0, panY: 0, point: { x: 0, y: 0 } });

  /* 渲染期把最新入参挂到 ref 上：handler 因此可以是空依赖的稳定函数，
     rAF 回调也能读到「这一帧」的 pos/sizes/view，而不是按下那一刻的旧闭包。 */
  const latest = useRef<CanvasInteractionArgs>(args);
  latest.current = args;

  /** 唯一矩形来源：`positionOf`（含拖拽中的点）+ 实测尺寸；命中与走线读同一份 */
  const rectOf = useCallback((uid: string): BoxOf => {
    const current = latest.current;
    const point = nodePosition(current.pos, dragRef.current, uid);
    const size: NodeSize = sizeOf(current.sizes, uid);
    return { uid, x: point.x, y: point.y, w: size.w, h: size.h };
  }, []);

  const { updateLink } = useLinkPreview({
    latest,
    rectOf,
    linkRef,
    crossedRef,
    setLink,
    setLinkCrossed,
  });

  const applyMove = useCallback(
    (clientX: number, clientY: number) => {
      const current = latest.current;
      const activeMode = mode.current;
      if (activeMode === "pan") {
        const x = round(origin.current.panX + clientX - origin.current.x);
        const y = round(origin.current.panY + clientY - origin.current.y);
        current.setView((value) => (value.x === x && value.y === y ? value : { ...value, x, y }));
        return;
      }
      if (activeMode === "node") {
        const draft = dragRef.current;
        if (!draft) return;
        const raw = Math.hypot(clientX - origin.current.x, clientY - origin.current.y);
        if (raw > MOVE_EPS) movedRef.current = true;
        const dx = (clientX - origin.current.x) / current.view.k;
        const dy = (clientY - origin.current.y) / current.view.k;
        /* 吸附到「列 + 行」而不是自由像素：拖完这张卡还是站在某一条列线上，
           连线就永远有一条笔直的竖缝可走，不会因为差 20px 而穿过卡片。 */
        const point = snapNodePoint({ x: origin.current.point.x + dx, y: origin.current.point.y + dy });
        if (point.x === draft.point.x && point.y === draft.point.y) return;
        const next: DragDraft = { uid: draft.uid, point };
        dragRef.current = next;
        setDrag(next);
        return;
      }
      if (activeMode === "marquee") {
        const draft = marqueeRef.current;
        if (!draft) return;
        const world = current.toWorld(clientX, clientY);
        const x2 = round(world.x);
        const y2 = round(world.y);
        if (draft.x2 === x2 && draft.y2 === y2) return;
        const next = { ...draft, x2, y2 };
        marqueeRef.current = next;
        setMarquee(next);
        return;
      }
      if (activeMode === "link") {
        const world = current.toWorld(clientX, clientY);
        updateLink({ x: round(world.x), y: round(world.y) });
      }
    },
    [updateLink],
  );

  /* 一帧一次：move 只丢原始坐标进队列，量化与落点判定在 rAF 里做 */
  const { schedule: scheduleMove, flush: flushMove, cancel: cancelFrame } = useCanvasFrame(applyMove);

  const releaseCapture = useCallback(() => {
    const element = latest.current.viewportRef.current;
    const id = pointerId.current;
    pointerId.current = null;
    if (!element || id == null) return;
    try {
      if (element.hasPointerCapture?.(id)) element.releasePointerCapture(id);
    } catch {
      /* pointer capture 在 jsdom / 老浏览器里不存在，忽略 */
    }
  }, []);

  const capture = useCallback((id: number) => {
    pointerId.current = id;
    const element = latest.current.viewportRef.current;
    if (!element) return;
    try {
      element.setPointerCapture?.(id);
    } catch {
      /* 同上 */
    }
  }, []);

  /** 清掉一切手势（不含「落线」回调）：pointercancel / 移出画布 / 手势结束共用 */
  const resetGesture = useCallback(() => {
    cancelFrame();
    mode.current = "idle";
    pressRef.current = null;
    movedRef.current = false;
    dragRef.current = null;
    setDrag(null);
    marqueeRef.current = null;
    setMarquee(null);
    setPanning(false);
    releaseCapture();
  }, [cancelFrame, releaseCapture]);

  /** `cancelLink` 幂等（§6.5）：mode / link / linkCrossed / pointer capture 一起清 */
  const cancelLink = useCallback(() => {
    cancelFrame();
    if (mode.current === "link") mode.current = "idle";
    linkRef.current = null;
    setLink(null);
    crossedRef.current = NO_CROSS;
    setLinkCrossed(NO_CROSS);
    releaseCapture();
  }, [cancelFrame, releaseCapture]);

  /* ⌘/Ctrl+滚轮 = 以光标为锚点缩放，否则平移；non-passive，react 的 onWheel 拦不住 */
  useCanvasWheel({
    viewportRef,
    mode,
    setView: args.setView,
    setMenu: args.setMenu,
    userMoved: args.userMoved,
  });

  /* Shift + 节点体 / 手柄 / 整条边框：起一条预览线 */
  const beginLink = useCallback(
    (event: ReactPointerEvent<HTMLElement>, uid: string, side: PortSide, role: "in" | "out") => {
      const current = latest.current;
      if (current.readonly) return;
      if (current.showLinkHints === false) return;
      event.preventDefault();
      event.stopPropagation();
      current.focusCanvas();
      current.setMenu(null);
      current.setEdgeSel(null);
      const cursor = current.toWorld(event.clientX, event.clientY);
      const rounded = { x: round(cursor.x), y: round(cursor.y) };
      const rect = rectOf(uid);
      const draft: CanvasLinkDraft = {
        from: uid,
        side: role,
        fromPort: side,
        cursor: rounded,
        over: null,
        overPort: null,
        preview: buildPreview(rect, side, portPointOf(rect, side)),
      };
      linkRef.current = draft;
      setLink(draft);
      crossedRef.current = NO_CROSS;
      setLinkCrossed(NO_CROSS);
      mode.current = "link";
      capture(event.pointerId ?? 0);
    },
    [capture, rectOf],
  );

  const onPanePointerDown = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      if (event.button !== 0 || mode.current !== "idle") return;
      const target = event.target as HTMLElement;
      if (target.closest("[data-node]") || target.closest("[data-ui]")) return;
      const current = latest.current;
      // 阻止浏览器原生 drag（否则把节点拖到标题栏会被浏览器当成“拖放打开新标签”）
      event.preventDefault();
      current.focusCanvas();
      if (current.menu) current.setMenu(null);
      if (current.confirmNodes) current.setConfirmNodes(null);
      capture(event.pointerId ?? 0);
      if (event.shiftKey && !current.readonly) {
        mode.current = "marquee";
        const world = current.toWorld(event.clientX, event.clientY);
        const rect = { x1: round(world.x), y1: round(world.y), x2: round(world.x), y2: round(world.y) };
        marqueeRef.current = rect;
        setMarquee(rect);
        return;
      }
      mode.current = "pan";
      setPanning(true);
      origin.current = {
        x: event.clientX,
        y: event.clientY,
        panX: current.view.x,
        panY: current.view.y,
        point: { x: 0, y: 0 },
      };
      current.onSelect(null);
      current.setEdgeSel(null);
      current.setSelSet([]);
    },
    [capture],
  );

  const onNodePointerDown = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>, uid: string) => {
      if (event.button !== 0) return;
      const target = event.target as HTMLElement;
      if (target.closest("[data-handle]")) return;
      if (target.closest("[data-ui]")) return;
      event.preventDefault();
      event.stopPropagation();
      (event.currentTarget as HTMLElement).focus({ preventScroll: true });
      const current = latest.current;
      current.userMoved.current = true;
      current.setEdgeSel(null);
      current.setMenu(null);
      /* Shift + 节点体 = 从最近的边起线（默认 right）；只读画布整条短路。
         按下时什么都不做：一按下就打开面板会让拖动变成「边拖边弹窗」，
         真正的打开动作放在 onPointerUp 的「没移动」分支里。 */
      if (event.shiftKey && !current.readonly) {
        const rect = rectOf(uid);
        const world = current.toWorld(event.clientX, event.clientY);
        beginLink(event, uid, nearestSideOf(rect, world.x, world.y), "out");
        return;
      }
      if (current.readonly) {
        current.setSelSet([uid]);
        current.onSelect(uid);
        return;
      }
      mode.current = "node";
      // 按下即选中：拖动后按 Delete 应该删掉手里这张卡，而不是上一次选中的那张。
      if (!current.selSet.includes(uid)) current.setSelSet([uid]);
      current.onSelect(uid);
      const point = nodePosition(current.pos, dragRef.current, uid);
      origin.current = {
        x: event.clientX,
        y: event.clientY,
        panX: current.view.x,
        panY: current.view.y,
        point,
      };
      pressRef.current = { uid, x: event.clientX, y: event.clientY };
      movedRef.current = false;
      const draft: DragDraft = { uid, point };
      dragRef.current = draft;
      setDrag(draft);
      capture(event.pointerId ?? 0);
    },
    [beginLink, capture, rectOf],
  );

  const onHandlePointerDown = useCallback(
    (event: ReactPointerEvent<HTMLElement>, uid: string, side: PortSide, role: "in" | "out") => {
      if (event.button !== 0) return;
      const current = latest.current;
      /* 只读画布：不进入 link 模式（不画预览、不抢 capture、不动 mode），但要把
         「为什么连不上」交回页面 —— 否则按住端口拖线完全静默，用户以为画布坏了。
         preventDefault 保持住：端口按下不能顺带触发原生拖拽/文本选择。 */
      if (current.readonly) {
        event.preventDefault();
        current.onLinkResult?.({ from: uid, to: uid, ok: false, reason: "readonly" });
        return;
      }
      beginLink(event, uid, side, role);
    },
    [beginLink],
  );

  const onPointerMove = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      if (mode.current === "idle") return;
      if (pointerId.current != null && event.pointerId != null && event.pointerId !== pointerId.current) return;
      scheduleMove(event.clientX, event.clientY);
    },
    [scheduleMove],
  );

  const onPointerUp = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      if (mode.current === "idle") return;
      if (pointerId.current != null && event.pointerId != null && event.pointerId !== pointerId.current) return;
      /* 抬起这一帧可能还有没被 rAF 消费的 move：先用抬起坐标补齐，
         否则「快速拖到目标立刻松手」会落在线还没到的地方。 */
      flushMove(event.clientX, event.clientY);
      const current = latest.current;
      const activeMode = mode.current;

      if (activeMode === "marquee") {
        const rect = marqueeRef.current;
        resetGesture();
        if (!rect) return;
        const left = Math.min(rect.x1, rect.x2);
        const right = Math.max(rect.x1, rect.x2);
        const top = Math.min(rect.y1, rect.y2);
        const bottom = Math.max(rect.y1, rect.y2);
        const picked = current.nodes
          .filter((node) => {
            const box = rectOf(node.uid);
            return box.x + box.w >= left && box.x <= right && box.y + box.h >= top && box.y <= bottom;
          })
          .map((node) => node.uid);
        current.setSelSet(picked);
        if (picked.length > 0) current.onSelect(picked[0]);
        return;
      }

      if (activeMode === "node") {
        const draft = dragRef.current;
        const pressed = pressRef.current;
        const moved = movedRef.current;
        const pointChanged =
          Boolean(draft) &&
          (draft!.point.x !== origin.current.point.x || draft!.point.y !== origin.current.point.y);
        resetGesture();
        if (!draft) return;
        if (pointChanged && moved) {
          // 只是点了一下（没真正移动）就不要写布局，避免每次点击都 PATCH 一次坐标；
          // 也不能拿「吸附后的点」跟原坐标直接比：100 吸附到 96，纯点击会凭空挪 4px
          current.setPos((value) => ({ ...value, [draft.uid]: draft.point }));
          current.onMove?.(draft.uid, draft.point);
          return;
        }
        if (moved || current.readonly) return;
        if (!pressed) return;
        const now = Date.now();
        const last = lastPress.current;
        if (last && last.uid === pressed.uid && now - last.at < DOUBLE_PRESS_MS) {
          lastPress.current = null;
          /* 双击 = 打开节点详情；单击只选中（卡片只读，没有就地编辑这条路） */
          current.onOpen?.(pressed.uid);
          return;
        }
        lastPress.current = { uid: pressed.uid, at: now };
        return;
      }

      if (activeMode === "link") {
        const active = linkRef.current;
        cancelLink();
        if (!active?.over) return;
        const from = active.side === "out" ? active.from : active.over;
        const to = active.side === "out" ? active.over : active.from;
        const reason = linkReasonOf(from, to, current.edges ?? [], current.readonly);
        const result: CanvasLinkResult = { from, to, ok: reason === "ok", reason };
        if (current.onLinkResult) current.onLinkResult(result);
        else if (result.ok) current.onConnect?.(from, to);
        return;
      }

      resetGesture();
    },
    [cancelLink, flushMove, rectOf, resetGesture],
  );

  /** pointercancel 绝不落线：只清状态 */
  const onPointerCancel = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      if (mode.current === "link") {
        cancelLink();
        return;
      }
      if (pointerId.current != null && event.pointerId != null && event.pointerId !== pointerId.current) return;
      resetGesture();
    },
    [cancelLink, resetGesture],
  );

  /** 指针离开画布：没有 capture 兜底时清掉手势，避免预览线卡在屏幕上 */
  const onPointerLeave = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      if (mode.current === "link") {
        cancelLink();
        return;
      }
      if (mode.current === "idle") return;
      const element = event.currentTarget as HTMLElement;
      const id = pointerId.current;
      let captured = false;
      try {
        captured = id != null && Boolean(element.hasPointerCapture?.(id));
      } catch {
        captured = false;
      }
      if (!captured) resetGesture();
    },
    [cancelLink, resetGesture],
  );

  return {
    mode,
    drag,
    link,
    marquee,
    panning,
    linkCrossed,
    onPanePointerDown,
    onNodePointerDown,
    onHandlePointerDown,
    onPointerMove,
    onPointerUp,
    onPointerCancel,
    onPointerLeave,
    cancelLink,
  };
}
