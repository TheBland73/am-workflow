import { useCallback, useEffect, useRef, useState } from "react";
import type {
  CSSProperties,
  KeyboardEvent as ReactKeyboardEvent,
  PointerEvent as ReactPointerEvent,
  RefObject,
} from "react";

const SIDEBAR_WIDTH_PROPERTY = "--se-shell-sidebar-width";
const DEFAULT_WIDTH_REM = 17;
const MIN_WIDTH_REM = 12;
const MAX_WIDTH_REM = 30;
const COLLAPSED_WIDTH_REM = 4.75;
const EXPAND_WIDTH_REM = 8;
const WORKSPACE_MIN_REM = 18;
const KEYBOARD_STEP_REM = 1;
const KEYBOARD_LARGE_STEP_REM = 4;

interface SidebarDrag {
  readonly pointerId: number;
  readonly startX: number;
  readonly startWidth: number;
  readonly wasOpen: boolean;
  readonly preferredWidth: number | null;
  readonly unit: number;
  readonly minWidth: number;
  readonly root: HTMLDivElement;
  latestWidth: number;
  detach: () => void;
}

export interface SidebarResizeController {
  readonly shellRef: RefObject<HTMLDivElement>;
  readonly resizerRef: RefObject<HTMLDivElement>;
  readonly sidebarOpen: boolean;
  readonly shellStyle: CSSProperties | undefined;
  readonly resizerProps: {
    readonly role: "separator";
    readonly tabIndex: 0;
    readonly "aria-label": string;
    readonly "aria-orientation": "vertical";
    readonly "aria-controls": string;
    readonly "aria-valuemin": number;
    readonly "aria-valuemax": number;
    readonly "aria-valuenow": number;
    readonly "aria-valuetext": string;
    readonly title: string;
    readonly onPointerDown: (event: ReactPointerEvent<HTMLDivElement>) => void;
    readonly onKeyDown: (event: ReactKeyboardEvent<HTMLDivElement>) => void;
  };
  readonly toggleSidebar: () => void;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function rootFontSize(): number {
  const value = Number.parseFloat(window.getComputedStyle(document.documentElement).fontSize);
  return Number.isFinite(value) && value > 0 ? value : 16;
}

function maxSidebarWidth(viewportWidth: number, inspectorOpen: boolean, unit: number): number {
  const inspectorWidth = inspectorOpen && viewportWidth > 68 * unit
    ? Math.min(21.5 * unit, Math.max(18 * unit, viewportWidth * 0.23))
    : 0;
  const available = viewportWidth - COLLAPSED_WIDTH_REM * unit - WORKSPACE_MIN_REM * unit - inspectorWidth;
  return Math.max(MIN_WIDTH_REM * unit, Math.min(MAX_WIDTH_REM * unit, available));
}

function updateResizerValue(resizer: HTMLDivElement | null, width: number): void {
  if (resizer === null) return;
  const pixels = Math.round(width);
  resizer.setAttribute("aria-valuenow", String(pixels));
  resizer.setAttribute("aria-valuetext", `侧栏宽度 ${pixels} 像素`);
}

/** Owns the sidebar's open state and direct-manipulation width controls. */
export function useSidebarResize(): SidebarResizeController {
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [preferredWidth, setPreferredWidth] = useState<number | null>(null);
  const [viewportWidth, setViewportWidth] = useState(() => window.innerWidth);
  const shellRef = useRef<HTMLDivElement>(null);
  const resizerRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<SidebarDrag | null>(null);
  const sidebarOpenRef = useRef(sidebarOpen);
  const preferredWidthRef = useRef(preferredWidth);
  sidebarOpenRef.current = sidebarOpen;
  preferredWidthRef.current = preferredWidth;

  const unit = rootFontSize();
  const minWidth = MIN_WIDTH_REM * unit;
  const collapsedWidth = COLLAPSED_WIDTH_REM * unit;
  const defaultWidth = DEFAULT_WIDTH_REM * unit;
  const maxWidth = maxSidebarWidth(viewportWidth, shellRef.current?.dataset.inspectorOpen === "true", unit);
  const displayedWidth = sidebarOpen
    ? clamp(preferredWidth ?? defaultWidth, minWidth, maxWidth)
    : collapsedWidth;
  const shellStyle = sidebarOpen && preferredWidth !== null
    ? ({ [SIDEBAR_WIDTH_PROPERTY]: `${displayedWidth}px` } as CSSProperties)
    : undefined;

  useEffect(() => {
    const onResize = (): void => setViewportWidth(window.innerWidth);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  useEffect(() => () => {
    const active = dragRef.current;
    if (active === null) return;
    dragRef.current = null;
    active.detach();
    delete active.root.dataset.sidebarDragging;
  }, []);

  const applyOpenWidth = useCallback((requestedWidth: number): void => {
    const root = shellRef.current;
    const nextUnit = rootFontSize();
    const nextMax = maxSidebarWidth(
      window.innerWidth,
      root?.dataset.inspectorOpen === "true",
      nextUnit,
    );
    const nextWidth = clamp(requestedWidth, MIN_WIDTH_REM * nextUnit, nextMax);
    if (root !== null) {
      root.style.setProperty(SIDEBAR_WIDTH_PROPERTY, `${nextWidth}px`);
      root.dataset.sidebarCompact = "false";
    }
    setPreferredWidth(nextWidth);
    setSidebarOpen(true);
  }, []);

  const collapseSidebar = useCallback((): void => {
    const root = shellRef.current;
    if (root !== null) {
      root.style.removeProperty(SIDEBAR_WIDTH_PROPERTY);
      root.dataset.sidebarCompact = "true";
    }
    setSidebarOpen(false);
  }, []);

  const toggleSidebar = useCallback((): void => {
    if (sidebarOpenRef.current) {
      collapseSidebar();
      return;
    }
    const nextUnit = rootFontSize();
    applyOpenWidth(preferredWidthRef.current ?? DEFAULT_WIDTH_REM * nextUnit);
  }, [applyOpenWidth, collapseSidebar]);

  const onPointerDown = useCallback((event: ReactPointerEvent<HTMLDivElement>): void => {
    if (dragRef.current !== null) return;
    if (event.pointerType === "mouse" && event.button !== 0) return;
    const root = shellRef.current;
    if (root === null) return;
    event.preventDefault();
    const handle = event.currentTarget;
    handle.focus({ preventScroll: true });

    const dragUnit = rootFontSize();
    const dragMinWidth = MIN_WIDTH_REM * dragUnit;
    const dragMaxWidth = maxSidebarWidth(
      window.innerWidth,
      root.dataset.inspectorOpen === "true",
      dragUnit,
    );
    const startWidth = sidebarOpenRef.current
      ? clamp(preferredWidthRef.current ?? DEFAULT_WIDTH_REM * dragUnit, dragMinWidth, dragMaxWidth)
      : COLLAPSED_WIDTH_REM * dragUnit;
    const pointerId = event.pointerId;
    const active: SidebarDrag = {
      pointerId,
      startX: event.clientX,
      startWidth,
      wasOpen: sidebarOpenRef.current,
      preferredWidth: preferredWidthRef.current,
      unit: dragUnit,
      minWidth: dragMinWidth,
      root,
      latestWidth: startWidth,
      detach: () => undefined,
    };

    root.style.setProperty(SIDEBAR_WIDTH_PROPERTY, `${startWidth}px`);
    root.dataset.sidebarDragging = "true";
    root.dataset.sidebarCompact = String(startWidth < dragMinWidth);
    updateResizerValue(resizerRef.current, startWidth);

    const onMove = (moveEvent: PointerEvent): void => {
      if (dragRef.current !== active) return;
      if (moveEvent.pointerId !== active.pointerId) return;
      const maxNow = maxSidebarWidth(
        window.innerWidth,
        root.dataset.inspectorOpen === "true",
        active.unit,
      );
      const width = clamp(
        active.startWidth + moveEvent.clientX - active.startX,
        COLLAPSED_WIDTH_REM * active.unit,
        maxNow,
      );
      active.latestWidth = width;
      root.style.setProperty(SIDEBAR_WIDTH_PROPERTY, `${width}px`);
      root.dataset.sidebarCompact = String(width < active.minWidth);
      updateResizerValue(resizerRef.current, width);
      if (moveEvent.cancelable) moveEvent.preventDefault();
    };

    let detached = false;
    const detach = (): void => {
      if (detached) return;
      detached = true;
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onCancel);
      handle.removeEventListener("lostpointercapture", onLost);
      if (typeof handle.hasPointerCapture === "function" && handle.hasPointerCapture(pointerId)) {
        handle.releasePointerCapture(pointerId);
      }
    };
    active.detach = detach;

    const finish = (cancelled: boolean): void => {
      if (dragRef.current !== active) return;
      dragRef.current = null;
      detach();
      delete root.dataset.sidebarDragging;
      const maxNow = maxSidebarWidth(
        window.innerWidth,
        root.dataset.inspectorOpen === "true",
        active.unit,
      );

      if (cancelled) {
        if (active.wasOpen) {
          if (active.preferredWidth === null) {
            root.style.removeProperty(SIDEBAR_WIDTH_PROPERTY);
          } else {
            const restored = clamp(active.preferredWidth, active.minWidth, maxNow);
            root.style.setProperty(SIDEBAR_WIDTH_PROPERTY, `${restored}px`);
          }
          root.dataset.sidebarCompact = "false";
          updateResizerValue(resizerRef.current, displayedWidth);
        } else {
          root.style.removeProperty(SIDEBAR_WIDTH_PROPERTY);
          root.dataset.sidebarCompact = "true";
          updateResizerValue(resizerRef.current, COLLAPSED_WIDTH_REM * active.unit);
        }
        return;
      }

      if (active.latestWidth < EXPAND_WIDTH_REM * active.unit) {
        root.style.removeProperty(SIDEBAR_WIDTH_PROPERTY);
        root.dataset.sidebarCompact = "true";
        updateResizerValue(resizerRef.current, COLLAPSED_WIDTH_REM * active.unit);
        setSidebarOpen(false);
        return;
      }

      const finalWidth = clamp(active.latestWidth, active.minWidth, maxNow);
      root.style.setProperty(SIDEBAR_WIDTH_PROPERTY, `${finalWidth}px`);
      root.dataset.sidebarCompact = "false";
      updateResizerValue(resizerRef.current, finalWidth);
      setPreferredWidth(finalWidth);
      setSidebarOpen(true);
    };

    function onUp(upEvent: PointerEvent): void {
      if (upEvent.pointerId !== active.pointerId) return;
      finish(false);
    }

    function onCancel(cancelEvent: PointerEvent): void {
      if (cancelEvent.pointerId !== active.pointerId) return;
      finish(true);
    }

    function onLost(lostEvent: PointerEvent): void {
      if (lostEvent.pointerId !== active.pointerId) return;
      finish(true);
    }

    window.addEventListener("pointermove", onMove, { passive: false });
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onCancel);
    handle.addEventListener("lostpointercapture", onLost);
    dragRef.current = active;
    if (typeof handle.setPointerCapture === "function") {
      try {
        handle.setPointerCapture(pointerId);
      } catch {
        // Window listeners still keep the drag alive when capture is unavailable.
      }
    }
  }, [displayedWidth]);

  const onKeyDown = useCallback((event: ReactKeyboardEvent<HTMLDivElement>): void => {
    if (dragRef.current !== null || event.altKey || event.ctrlKey || event.metaKey) return;
    const key = event.key;
    if (key === "Enter" || key === " ") {
      event.preventDefault();
      toggleSidebar();
      return;
    }
    if (key === "Home") {
      event.preventDefault();
      collapseSidebar();
      return;
    }
    if (key === "End") {
      event.preventDefault();
      const endUnit = rootFontSize();
      applyOpenWidth(maxSidebarWidth(
        window.innerWidth,
        shellRef.current?.dataset.inspectorOpen === "true",
        endUnit,
      ));
      return;
    }
    if (key !== "ArrowLeft" && key !== "ArrowRight") return;
    event.preventDefault();
    if (!sidebarOpenRef.current) {
      if (key === "ArrowRight") applyOpenWidth(preferredWidthRef.current ?? DEFAULT_WIDTH_REM * rootFontSize());
      return;
    }
    const stepUnit = rootFontSize();
    const current = clamp(
      preferredWidthRef.current ?? DEFAULT_WIDTH_REM * stepUnit,
      MIN_WIDTH_REM * stepUnit,
      maxSidebarWidth(window.innerWidth, shellRef.current?.dataset.inspectorOpen === "true", stepUnit),
    );
    const step = (event.shiftKey ? KEYBOARD_LARGE_STEP_REM : KEYBOARD_STEP_REM) * stepUnit;
    const nextWidth = clamp(
      current + (key === "ArrowRight" ? step : -step),
      MIN_WIDTH_REM * stepUnit,
      maxSidebarWidth(window.innerWidth, shellRef.current?.dataset.inspectorOpen === "true", stepUnit),
    );
    if (nextWidth !== current) applyOpenWidth(nextWidth);
  }, [applyOpenWidth, collapseSidebar, toggleSidebar]);

  return {
    shellRef,
    resizerRef,
    sidebarOpen,
    shellStyle,
    toggleSidebar,
    resizerProps: {
      role: "separator",
      tabIndex: 0,
      "aria-label": "调整侧栏宽度",
      "aria-orientation": "vertical",
      "aria-controls": "se-shell-sidebar",
      "aria-valuemin": Math.round(collapsedWidth),
      "aria-valuemax": Math.round(maxWidth),
      "aria-valuenow": Math.round(displayedWidth),
      "aria-valuetext": `侧栏宽度 ${Math.round(displayedWidth)} 像素`,
      title: "拖动调整侧栏宽度",
      onPointerDown,
      onKeyDown,
    },
  };
}
