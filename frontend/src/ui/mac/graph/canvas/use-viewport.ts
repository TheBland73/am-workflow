/**
 * 画布视口：坐标、缩放/平移、自动适配、展开卡带进视野、小地图视窗换算。
 *
 * 这里只管「世界 ↔ 屏幕」的换算与视口状态，不认任何手势（手势见 use-interactions）。
 * 自动适配有两条触发线：视口尺寸首次就绪，以及 fitKey 变化（进出全屏 / 换数据源）；
 * 用户一旦自己平移或缩放过，前者就不再打扰。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Dispatch, MutableRefObject, PointerEvent as ReactPointerEvent, SetStateAction } from "react";
import { FIT_MIN_K, NODE_H, NODE_W, PAD_X, PAD_Y, autoLayout, clamp } from "./layout";
import type { CanvasNode, NodeSize, Point, View } from "./types";

/** 小地图固定宽度（高度按包围盒比例，clamp 到 68..150） */
export const MINI_W = 196;

export interface UseCanvasViewportArgs {
  nodes: CanvasNode[];
  positions?: Record<string, Point>;
  wrap?: number;
  fitKey?: string | number;
  minimap?: boolean;
}

export interface MiniPanel {
  w: number;
  h: number;
  k: number;
  /** 当前视口在世界坐标里的矩形 */
  view: { x: number; y: number; w: number; h: number };
}

export interface CanvasViewport {
  viewportRef: MutableRefObject<HTMLDivElement | null>;
  pos: Record<string, Point>;
  setPos: Dispatch<SetStateAction<Record<string, Point>>>;
  view: View;
  setView: Dispatch<SetStateAction<View>>;
  bounds: { minX: number; minY: number; maxX: number; maxY: number; w: number; h: number };
  /** 画布可视尺寸（屏幕外裁剪用） */
  size: { w: number; h: number };
  /** 每张卡的真实尺寸（ResizeObserver 实测，缺项时调用方回退 NODE_W/NODE_H） */
  sizes: Record<string, NodeSize>;
  toWorld: (clientX: number, clientY: number) => Point;
  fit: () => void;
  centerOn: (point: Point) => void;
  /** 用户手动平移/缩放过：自动 fit 不再打扰 */
  userMoved: MutableRefObject<boolean>;
  /** 节点卡 DOM 登记（展开时按真实矩形带进视野） */
  registerNodeRef: (uid: string, el: HTMLDivElement | null) => void;
  mini: boolean;
  setMini: Dispatch<SetStateAction<boolean>>;
  miniRef: MutableRefObject<SVGSVGElement | null>;
  miniPressing: MutableRefObject<boolean>;
  miniJump: (event: ReactPointerEvent<SVGSVGElement>) => void;
  miniPanel: MiniPanel;
}

export function useCanvasViewport({
  nodes,
  positions,
  wrap,
  fitKey,
  minimap,
}: UseCanvasViewportArgs): CanvasViewport {
  const viewportRef = useRef<HTMLDivElement | null>(null);
  /* 展开卡的 DOM：卡片是 transform 平移画出来的，没有原生滚动区，
     「把它滚进视野」只能拿真实矩形自己算（见 revealOpenNode） */
  const nodeRefs = useRef(new Map<string, HTMLDivElement>());
  const nodeResize = useRef(new Map<string, ResizeObserver>());
  const [pos, setPos] = useState<Record<string, Point>>({});
  const [view, setView] = useState<View>({ x: 24, y: 16, k: 1 });
  const [mini, setMini] = useState(Boolean(minimap));
  const miniRef = useRef<SVGSVGElement | null>(null);
  const miniPressing = useRef(false);

  const laidOut = useMemo(
    () => ({ ...autoLayout(nodes, wrap), ...(positions ?? {}) }),
    [nodes, positions, wrap],
  );

  useEffect(() => {
    setPos(laidOut);
  }, [laidOut]);

  const [sizes, setSizes] = useState<Record<string, NodeSize>>({});
  const sizesRef = useRef<Record<string, NodeSize>>({});

  /** 世界坐标包围盒：fit 与小地图共用同一份计算，避免两处各算一遍对不上。
      循环求极值（不是 Math.min(...spread)）：节点上百张时展开参数会把栈打满，
      而且每帧都要分配两个临时数组。尺寸用实测值，量不到就回退常量。 */
  const bounds = useMemo(() => {
    if (nodes.length === 0) return { minX: 0, minY: 0, maxX: 0, maxY: 0, w: 1, h: 1 };
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    for (const node of nodes) {
      const point = pos[node.uid];
      const x = point ? point.x : 0;
      const y = point ? point.y : 0;
      const measured = sizes[node.uid];
      const w = measured ? measured.w : NODE_W;
      const h = measured ? measured.h : NODE_H;
      if (x < minX) minX = x;
      if (y < minY) minY = y;
      if (x + w > maxX) maxX = x + w;
      if (y + h > maxY) maxY = y + h;
    }
    minX -= PAD_X;
    minY -= PAD_Y;
    maxX += PAD_X;
    maxY += PAD_Y;
    return { minX, minY, maxX, maxY, w: Math.max(maxX - minX, 1), h: Math.max(maxY - minY, 1) };
  }, [nodes, pos, sizes]);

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
  const centerOn = useCallback((point: Point) => {
    const box = viewportRef.current?.getBoundingClientRect();
    if (!box) return;
    setView((current) => ({
      ...current,
      x: box.width / 2 - point.x * current.k,
      y: box.height / 2 - point.y * current.k,
    }));
  }, []);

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

  /** 尺寸落库：只在像素级真的变了才 setState（ResizeObserver 抖动很频繁） */
  const writeSize = useCallback((uid: string, w: number, h: number) => {
    const nextW = Math.round(w);
    const nextH = Math.round(h);
    if (nextW <= 0 || nextH <= 0) return;
    const prev = sizesRef.current[uid];
    if (prev && prev.w === nextW && prev.h === nextH) return;
    const next = { ...sizesRef.current, [uid]: { w: nextW, h: nextH } };
    sizesRef.current = next;
    setSizes(next);
  }, []);

  /** 节点卡 DOM 登记：展开卡「滚进视野」要拿它算真实矩形；
      同时挂 ResizeObserver 量 offsetWidth/offsetHeight，供路由引擎按真实尺寸绕障碍
      （spec §7.2：缺实测时引擎回退 NODE_W/NODE_H）。 */
  const registerNodeRef = useCallback(
    (uid: string, el: HTMLDivElement | null) => {
      if (!el) {
        nodeRefs.current.delete(uid);
        const observer = nodeResize.current.get(uid);
        if (observer) {
          observer.disconnect();
          nodeResize.current.delete(uid);
        }
        if (sizesRef.current[uid]) {
          const next = { ...sizesRef.current };
          delete next[uid];
          sizesRef.current = next;
          setSizes(next);
        }
        return;
      }
      nodeRefs.current.set(uid, el);
      writeSize(uid, el.offsetWidth, el.offsetHeight);
      if (nodeResize.current.has(uid)) return;
      const observer = new ResizeObserver(() => {
        const target = nodeRefs.current.get(uid);
        if (target) writeSize(uid, target.offsetWidth, target.offsetHeight);
      });
      observer.observe(el);
      nodeResize.current.set(uid, observer);
    },
    [writeSize],
  );

  /* 卸载时把每张卡的尺子一起拆掉：卡片的 ref 回调不一定按顺序解绑 */
  useEffect(() => {
    const observers = nodeResize.current;
    return () => {
      for (const observer of observers.values()) observer.disconnect();
      observers.clear();
    };
  }, []);

  /* ---------- 小地图：只读节点矩形 + 当前视口框，点一下把那儿挪到中央 ---------- */
  const miniH = Math.round(clamp((MINI_W * bounds.h) / bounds.w, 68, 150));
  const miniK = Math.min(MINI_W / bounds.w, miniH / bounds.h);
  const miniPanel: MiniPanel = {
    w: MINI_W,
    h: miniH,
    k: miniK,
    view: {
      x: -view.x / view.k,
      y: -view.y / view.k,
      w: size.w / view.k,
      h: size.h / view.k,
    },
  };

  const miniJump = useCallback(
    (event: ReactPointerEvent<SVGSVGElement>) => {
      const box = miniRef.current?.getBoundingClientRect();
      if (!box) return;
      const px = ((event.clientX - box.left) / box.width) * MINI_W;
      const py = ((event.clientY - box.top) / box.height) * miniH;
      centerOn({ x: bounds.minX + px / miniK, y: bounds.minY + py / miniK });
    },
    [bounds.minX, bounds.minY, centerOn, miniH, miniK],
  );

  return {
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
    centerOn,
    userMoved,
    registerNodeRef,
    mini,
    setMini,
    miniRef,
    miniPressing,
    miniJump,
    miniPanel,
  };
}
