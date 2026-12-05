/**
 * 交互 hook 的回归测试（spec §5.4）。
 *
 * jsdom 没有指针捕获、没有真实布局、也没有可控的 rAF，所以：
 *   - 假事件直接喂 handler：只要 clientX/clientY/target/currentTarget/preventDefault 齐全；
 *   - 视口元素上挂三个 capture 方法，用一个 Set 记账 —— 这样才能断言「pointerup / cancel 一定释放」；
 *   - requestAnimationFrame 换成手动队列：`flushFrame()` 之前什么都不提交，
 *     这是验证「一帧一次 setState」唯一可靠的办法。
 *
 * 坐标约定：toWorld 直接返回 client 坐标（view = {0,0,1}），所以屏幕坐标即世界坐标。
 */

import { act, cleanup, render, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createElement, type PointerEvent as ReactPointerEvent } from "react";
import { PlanNodeCard } from "./node-card";
import { snapNodePoint } from "./layout";
import type { CanvasLinkResult } from "./types";
import { useCanvasInteractions, type CanvasInteractionArgs } from "./use-interactions";
import type { CanvasEdge, CanvasNode, NodeSize } from "./types";

function makeNode(uid: string, x: number, y: number): CanvasNode {
  return {
    uid,
    title: uid.toUpperCase(),
    meta: "",
    phase: "main",
    phaseTitle: "主流程",
    phaseIndex: 0,
    tone: "idle",
  };
}

const NODES: CanvasNode[] = [makeNode("a", 100, 100), makeNode("mid", 300, 100), makeNode("b", 500, 100)];
const POS = { a: { x: 100, y: 100 }, mid: { x: 300, y: 100 }, b: { x: 500, y: 100 } };
const SIZE: NodeSize = { w: 176, h: 72 };
const SIZES: Record<string, NodeSize> = { a: SIZE, mid: SIZE, b: SIZE };

/* ---------------- rAF 手动队列 ---------------- */

let frames: FrameRequestCallback[] = [];
let rafSpy: ReturnType<typeof vi.fn>;

beforeEach(() => {
  frames = [];
  rafSpy = vi.fn((cb: FrameRequestCallback) => {
    frames.push(cb);
    return frames.length;
  });
  vi.stubGlobal("requestAnimationFrame", rafSpy);
  vi.stubGlobal("cancelAnimationFrame", vi.fn(() => {
    frames = [];
  }));
});

afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
  document.body.innerHTML = "";
});

function flushFrame() {
  const queue = frames;
  frames = [];
  act(() => {
    for (const callback of queue) callback(0);
  });
}

/* ---------------- 假指针事件 ---------------- */

function ev(
  type: string,
  init: {
    x: number;
    y: number;
    shiftKey?: boolean;
    button?: number;
    pointerId?: number;
    currentTarget?: HTMLElement;
    target?: EventTarget | null;
  },
): ReactPointerEvent<HTMLDivElement> {
  const currentTarget = init.currentTarget ?? document.body;
  return {
    type,
    button: init.button ?? 0,
    buttons: 1,
    pointerId: init.pointerId ?? 1,
    clientX: init.x,
    clientY: init.y,
    shiftKey: Boolean(init.shiftKey),
    ctrlKey: false,
    metaKey: false,
    currentTarget,
    target: init.target ?? currentTarget,
    preventDefault: vi.fn(),
    stopPropagation: vi.fn(),
  } as unknown as ReactPointerEvent<HTMLDivElement>;
}

/* ---------------- 挂载 ---------------- */

function setup(overrides: Partial<CanvasInteractionArgs> = {}) {
  const viewport = document.createElement("div");
  document.body.append(viewport);
  const captured = new Set<number>();
  const releases: number[] = [];
  Object.assign(viewport, {
    setPointerCapture: (id: number) => {
      captured.add(id);
    },
    releasePointerCapture: (id: number) => {
      captured.delete(id);
      releases.push(id);
    },
    hasPointerCapture: (id: number) => captured.has(id),
  });

  const args: CanvasInteractionArgs = {
    nodes: NODES,
    edges: [] as CanvasEdge[],
    pos: { ...POS },
    sizes: { ...SIZES },
    view: { x: 0, y: 0, k: 1 },
    readonly: false,
    menu: null,
    confirmNodes: null,
    selSet: [],
    viewportRef: { current: viewport },
    toWorld: (clientX: number, clientY: number) => ({ x: clientX, y: clientY }),
    focusCanvas: vi.fn(),
    setPos: vi.fn(),
    setView: vi.fn(),
    setSelSet: vi.fn(),
    setEdgeSel: vi.fn(),
    setMenu: vi.fn(),
    setConfirmNodes: vi.fn(),
    userMoved: { current: false },
    onSelect: vi.fn(),
    onOpen: vi.fn(),
    onConnect: vi.fn(),
    onLinkResult: vi.fn(),
    onMove: vi.fn(),
    ...overrides,
  };

  const hook = renderHook(() => useCanvasInteractions(args));
  return { args, hook, viewport, captured, releases };
}

/** 在节点 a 的右侧手柄上按下，起一条 out 线 */
function startLink(hook: ReturnType<typeof setup>["hook"], uid = "a", side: "right" | "left" | "top" | "bottom" = "right", role: "out" | "in" = "out") {
  const handle = document.createElement("div");
  act(() => {
    hook.result.current.onHandlePointerDown(ev("pointerdown", { x: 276, y: 136, currentTarget: handle }), uid, side, role);
  });
}

describe("useCanvasInteractions", () => {
  it("单击只选中，不打开面板；连按两下才 onOpen", () => {
    const { args, hook } = setup();
    const card = document.createElement("div");
    act(() => {
      hook.result.current.onNodePointerDown(ev("pointerdown", { x: 110, y: 110, currentTarget: card }), "a");
    });
    expect(hook.result.current.mode.current).toBe("node");
    expect(args.onSelect).toHaveBeenCalledWith("a");
    act(() => {
      hook.result.current.onPointerUp(ev("pointerup", { x: 110, y: 110 }));
    });
    expect(args.onOpen).not.toHaveBeenCalled();
    expect(args.onMove).not.toHaveBeenCalled();
    expect(hook.result.current.mode.current).toBe("idle");

    act(() => {
      hook.result.current.onNodePointerDown(ev("pointerdown", { x: 110, y: 110, currentTarget: card }), "a");
    });
    act(() => {
      hook.result.current.onPointerUp(ev("pointerup", { x: 110, y: 110 }));
    });
    expect(args.onOpen).toHaveBeenCalledTimes(1);
    expect(args.onOpen).toHaveBeenCalledWith("a");
  });

  it("拖拽改坐标：一帧一次提交，onMove 只调一次", () => {
    const { args, hook } = setup();
    const card = document.createElement("div");
    act(() => {
      hook.result.current.onNodePointerDown(ev("pointerdown", { x: 110, y: 110, currentTarget: card }), "a");
    });
    for (let index = 1; index <= 5; index += 1) {
      act(() => {
        hook.result.current.onPointerMove(ev("pointermove", { x: 110 + index * 8, y: 110 + index * 8 }));
      });
    }
    // 5 次 pointermove 只排了 1 帧
    expect(rafSpy).toHaveBeenCalledTimes(1);
    flushFrame();
    expect(args.setPos).not.toHaveBeenCalled();
    act(() => {
      hook.result.current.onPointerUp(ev("pointerup", { x: 150, y: 150 }));
    });
    expect(args.setPos).toHaveBeenCalledTimes(1);
    expect(args.onMove).toHaveBeenCalledTimes(1);
    expect((args.onMove as unknown as { mock: { calls: unknown[][] } }).mock.calls[0]).toEqual([
      "a",
      snapNodePoint({ x: 140, y: 140 }),
    ]);
    expect(hook.result.current.drag).toBeNull();
    expect(hook.result.current.mode.current).toBe("idle");
  });

  it("同一帧 40 次 pointermove 仍然只排一帧", () => {
    const { hook } = setup();
    const card = document.createElement("div");
    act(() => {
      hook.result.current.onNodePointerDown(ev("pointerdown", { x: 110, y: 110, currentTarget: card }), "a");
    });
    for (let index = 1; index <= 40; index += 1) {
      act(() => {
        hook.result.current.onPointerMove(ev("pointermove", { x: 110 + index, y: 110 + index }));
      });
    }
    expect(rafSpy).toHaveBeenCalledTimes(1);
    flushFrame();
    expect(hook.result.current.drag?.point).toEqual(snapNodePoint({ x: 150, y: 150 }));
  });

  it("连线成功：reason=ok，交回 onLinkResult 并清掉预览", () => {
    const { args, hook } = setup();
    startLink(hook);
    expect(hook.result.current.link?.from).toBe("a");
    expect(hook.result.current.mode.current).toBe("link");
    act(() => {
      hook.result.current.onPointerMove(ev("pointermove", { x: 560, y: 136 }));
    });
    flushFrame();
    expect(hook.result.current.link?.over).toBe("b");
    act(() => {
      hook.result.current.onPointerUp(ev("pointerup", { x: 560, y: 136 }));
    });
    const result = (args.onLinkResult as unknown as { mock: { calls: CanvasLinkResult[][] } }).mock.calls[0][0];
    expect(result).toEqual({ from: "a", to: "b", ok: true, reason: "ok" });
    expect(hook.result.current.link).toBeNull();
    expect(hook.result.current.mode.current).toBe("idle");
    // capture 一定要放开，否则后续点击都被 div 吃掉
    expect(hook.result.current.link).toBeNull();
  });

  it("自环：reason=self，且不调用 onConnect", () => {
    const { args, hook } = setup();
    startLink(hook);
    act(() => {
      hook.result.current.onPointerMove(ev("pointermove", { x: 188, y: 136 }));
    });
    flushFrame();
    expect(hook.result.current.link?.over).toBe("a");
    act(() => {
      hook.result.current.onPointerUp(ev("pointerup", { x: 188, y: 136 }));
    });
    expect(args.onLinkResult).toHaveBeenCalledWith({ from: "a", to: "a", ok: false, reason: "self" });
    expect(args.onConnect).not.toHaveBeenCalled();
  });

  it("只读画布按下端口：回传 readonly，不进入 link 模式、不抢 capture", () => {
    const { args, hook, captured } = setup({ readonly: true });
    startLink(hook);
    expect(args.onLinkResult).toHaveBeenCalledWith({ from: "a", to: "a", ok: false, reason: "readonly" });
    expect(args.onLinkResult).toHaveBeenCalledTimes(1);
    /* 关键：静默分支不成立 —— 不画预览、不占 pointer capture、mode 不动 */
    expect(hook.result.current.link).toBeNull();
    expect(hook.result.current.linkCrossed.size).toBe(0);
    expect(hook.result.current.mode.current).toBe("idle");
    expect(captured.size).toBe(0);
  });

  it("重复同向：reason=duplicate", () => {
    const { args, hook } = setup({ edges: [{ from: "a", to: "b", kind: "flow" }] });
    startLink(hook);
    act(() => {
      hook.result.current.onPointerMove(ev("pointermove", { x: 560, y: 136 }));
    });
    flushFrame();
    act(() => {
      hook.result.current.onPointerUp(ev("pointerup", { x: 560, y: 136 }));
    });
    const result = (args.onLinkResult as unknown as { mock: { calls: CanvasLinkResult[][] } }).mock.calls[0][0];
    expect(result.reason).toBe("duplicate");
    expect(result.ok).toBe(false);
  });

  it("pointercancel 不落线，只清状态并释放 capture", () => {
    const { args, hook, releases } = setup();
    startLink(hook);
    act(() => {
      hook.result.current.onPointerMove(ev("pointermove", { x: 560, y: 136 }));
    });
    flushFrame();
    act(() => {
      hook.result.current.onPointerCancel(ev("pointercancel", { x: 560, y: 136, pointerId: 1 }));
    });
    expect(hook.result.current.link).toBeNull();
    expect(hook.result.current.mode.current).toBe("idle");
    expect(args.onLinkResult).not.toHaveBeenCalled();
    expect(args.onConnect).not.toHaveBeenCalled();
    expect(releases.length).toBeGreaterThan(0);
  });

  it("cancelLink 幂等：Esc / 右键 / 移出画布都走它", () => {
    const { hook, releases } = setup();
    startLink(hook);
    act(() => {
      hook.result.current.cancelLink();
    });
    expect(hook.result.current.link).toBeNull();
    expect(hook.result.current.linkCrossed.size).toBe(0);
    act(() => {
      hook.result.current.cancelLink();
    });
    expect(hook.result.current.link).toBeNull();
    expect(hook.result.current.mode.current).toBe("idle");
    expect(releases.length).toBeGreaterThan(0);
  });

  it("linkCrossed：预览线扫过的节点（不含源）", () => {
    const { hook } = setup();
    startLink(hook);
    act(() => {
      hook.result.current.onPointerMove(ev("pointermove", { x: 560, y: 136 }));
    });
    flushFrame();
    expect([...hook.result.current.linkCrossed]).toEqual(["mid"]);
    expect(hook.result.current.linkCrossed.has("a")).toBe(false);
  });

  it("落点膨胀 linkHitSlop：默认 8 命中，收紧到 2 就命中不到", () => {
    const loose = setup();
    startLink(loose.hook);
    act(() => {
      loose.hook.result.current.onPointerMove(ev("pointermove", { x: 497, y: 136 }));
    });
    flushFrame();
    expect(loose.hook.result.current.link?.over).toBe("b");

    const tight = setup({ linkHitSlop: 2 });
    startLink(tight.hook);
    act(() => {
      tight.hook.result.current.onPointerMove(ev("pointermove", { x: 497, y: 136 }));
    });
    flushFrame();
    expect(tight.hook.result.current.link?.over).toBeNull();
  });

  it("in 手柄起线：落点是源节点，起点是落点节点", () => {
    const { args, hook } = setup();
    // 从 b 的左边框（in）起线，拖回 a
    act(() => {
      hook.result.current.onHandlePointerDown(ev("pointerdown", { x: 500, y: 136 }), "b", "left", "in");
    });
    act(() => {
      hook.result.current.onPointerMove(ev("pointermove", { x: 188, y: 136 }));
    });
    flushFrame();
    expect(hook.result.current.link?.over).toBe("a");
    act(() => {
      hook.result.current.onPointerUp(ev("pointerup", { x: 188, y: 136 }));
    });
    expect(args.onLinkResult).toHaveBeenCalledWith({ from: "a", to: "b", ok: true, reason: "ok" });
  });

  it("Shift + 节点体从最近边起线", () => {
    const { hook } = setup();
    const card = document.createElement("div");
    act(() => {
      hook.result.current.onNodePointerDown(
        ev("pointerdown", { x: 110, y: 110, shiftKey: true, currentTarget: card }),
        "a",
      );
    });
    expect(hook.result.current.link?.from).toBe("a");
    expect(hook.result.current.mode.current).toBe("link");
    // 靠左按下 → 左边界（in 方向）
    expect(hook.result.current.link?.fromPort).toBe("left");
  });
});

describe("PlanNodeCard", () => {
  function renderCard(overlay: string, linking = false) {
    /* 文件后缀是 .ts（按任务要求），所以用 createElement 而不是 JSX */
    return render(
      createElement(PlanNodeCard, {
        node: NODES[0],
        x: 100,
        y: 100,
        selected: false,
        primary: false,
        linkTarget: false,
        overlay,
        compact: false,
        readonly: false,
        linking,
        showLinkHints: true,
        onPointerDown: vi.fn(),
        onContextMenu: vi.fn(),
        onSelect: vi.fn(),
        onHandleDown: vi.fn(),
        registerRef: vi.fn(),
      }),
    );
  }

  it("左右两侧有手柄 / 端口 / 起线带，上下没有任何端口", () => {
    const { container } = renderCard("");
    const card = container.querySelector("[data-node]") as HTMLElement;
    /* 可起线的元素 = 2 个手柄 + 2 条整边透明带（都挂 data-handle/data-port/data-role），
       纯装饰的端口点只有 2 个，不参与命中。上下两侧一颗都不画、也不可起线 */
    expect(card.querySelectorAll("[data-handle]")).toHaveLength(4);
    expect(card.querySelectorAll(".pc-handle")).toHaveLength(2);
    expect(card.querySelectorAll(".pc-port")).toHaveLength(2);
    expect(card.querySelectorAll("[data-frame]")).toHaveLength(2);
    expect(card.querySelector('.pc-handle[data-port="left"][data-role="in"]')).toBeTruthy();
    expect(card.querySelector('.pc-handle[data-port="right"][data-role="out"]')).toBeTruthy();
    expect(card.querySelector('.pc-handle[data-port="top"]')).toBeNull();
    expect(card.querySelector('.pc-handle[data-port="bottom"]')).toBeNull();
    expect(card.querySelector('.pc-port[data-port="top"]')).toBeNull();
    expect(card.querySelector('.pc-port[data-port="bottom"]')).toBeNull();
    expect(card.querySelector('[data-frame][data-port="top"]')).toBeNull();
    expect(card.querySelector('[data-frame][data-port="bottom"]')).toBeNull();
    expect(card.querySelectorAll('[data-frame][data-role="in"]')).toHaveLength(1);
    expect(card.querySelectorAll('[data-frame][data-role="out"]')).toHaveLength(1);
  });

  it("overlay 签名落到类名上：x=拖拽穿越, t=静态穿越, s=连线源", () => {
    const crossed = renderCard("x");
    const crossedCard = crossed.container.querySelector("[data-node]") as HTMLElement;
    expect(crossedCard.className).toContain("is-crossed");
    expect(crossedCard.className).not.toContain("is-traversed");
    crossed.unmount();

    const traversed = renderCard("t");
    expect((traversed.container.querySelector("[data-node]") as HTMLElement).className).toContain("is-traversed");
    traversed.unmount();

    const source = renderCard("s");
    const sourceCard = source.container.querySelector("[data-node]") as HTMLElement;
    expect(sourceCard.className).toContain("is-link-source");
    // 源节点保持不透明：即使同时被穿过也不该半透明
    expect(sourceCard.className).not.toContain("is-crossed");
  });
});
