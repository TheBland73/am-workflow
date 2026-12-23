import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { capabilityReason, type CapabilityContext, type ModuleContext } from "../../core/registry";
import {
  HttpRunDataPort,
  HttpRunLayoutPort,
  RunStore,
  isValidRunId,
  useRunStore,
  type RunLayoutDocument,
  type RunLayoutError,
} from "../../core/run/index.ts";
import { runIdFromPath } from "../../workbench/run-route";
import { FlowHeader, FlowWorkspace } from "./FlowWorkspace.tsx";
import type { GraphNodePoint, GraphViewport } from "./GraphCanvas.tsx";
import {
  autoLayoutNodes,
  buildFlowModel,
  buildInspector,
  evidenceIntentUrl,
  parseFlowLocation,
  resolveSelection,
  type EvidenceIntent,
  type FlowViewName,
} from "./model.ts";
import "./flow.css";

type SaveStatus = "idle" | "pending" | "saving" | "saved" | "error";

interface SaveState {
  readonly status: SaveStatus;
  readonly message: string;
  readonly kind?: RunLayoutError["kind"];
}

const DEFAULT_VIEWPORT: GraphViewport = { x: 0, y: 0, zoom: 1 };

function saveErrorText(error: RunLayoutError): string {
  switch (error.kind) {
    case "sealed": return "该运行已封存，布局保存未写入。";
    case "forbidden": return "没有保存布局的权限，布局未保存。";
    case "invalid": return `布局被服务器拒绝：${error.message}`;
    case "not-found": return "运行不存在，布局未保存。";
    case "timeout": return "保存布局超时，布局未确认保存。";
    case "network": return `保存布局时网络异常：${error.message}`;
    case "aborted": return "布局保存已取消。";
    default: return `布局保存失败：${error.message}`;
  }
}

function saveStatusText(state: SaveState): string {
  switch (state.status) {
    case "pending": return "布局：有更改，等待保存…";
    case "saving": return "布局：正在保存…";
    case "saved": return "布局：已保存";
    case "error": return `布局未保存：${state.message}`;
    default: return "布局：默认位置（尚未修改）";
  }
}

function fallbackPoint(model: ReturnType<typeof buildFlowModel>, id: string): GraphNodePoint {
  const index = Math.max(0, model.nodes.findIndex((node) => node.id === id));
  return { x: 48 + (index % 4) * 212, y: 42 + Math.floor(index / 4) * 112 };
}

function layoutDocumentFor(
  model: ReturnType<typeof buildFlowModel>,
  positions: Readonly<Record<string, GraphNodePoint>>,
  viewport: GraphViewport,
): RunLayoutDocument {
  const nodes: Record<string, GraphNodePoint> = {};
  for (const node of model.nodes) {
    const saved = positions[node.id];
    nodes[node.id] = saved !== undefined ? { x: saved.x, y: saved.y } : fallbackPoint(model, node.id);
  }
  return { viewport: { ...viewport }, nodes };
}

export default function FlowView({ context }: { context: ModuleContext }) {
  const runId = context.location.runId ?? (typeof window === "undefined" ? null : runIdFromPath(window.location.pathname));
  const validRunId = runId !== null && isValidRunId(runId);
  const port = useMemo(() => new HttpRunDataPort({ baseUrl: "" }), []);
  const store = useMemo(() => new RunStore(port), [port]);
  const writer = useMemo(() => new HttpRunLayoutPort({ baseUrl: "" }), []);
  const snapshot = useRunStore(store);
  const [search, setSearch] = useState<string>(() => (typeof window === "undefined" ? "" : window.location.search));
  const flowLocation = useMemo(() => parseFlowLocation(search), [search]);
  const model = useMemo(() => buildFlowModel(snapshot.graph.data, snapshot.state.data), [snapshot.graph.data, snapshot.state.data]);
  const resolution = useMemo(() => resolveSelection(model, flowLocation.node), [model, flowLocation.node]);
  const inspector = useMemo(
    () => buildInspector(model, snapshot.state.data, flowLocation.node, runId ?? ""),
    [model, snapshot.state.data, flowLocation.node, runId],
  );
  const [positions, setPositions] = useState<Record<string, GraphNodePoint>>({});
  const positionsRef = useRef<Record<string, GraphNodePoint>>({});
  const [viewport, setViewport] = useState<GraphViewport>(DEFAULT_VIEWPORT);
  const viewportRef = useRef<GraphViewport>(DEFAULT_VIEWPORT);
  const [hasViewport, setHasViewport] = useState(false);
  const [layoutReady, setLayoutReady] = useState(false);
  const seededRunRef = useRef<string | null>(null);
  const handledIntentRef = useRef<string | null>(null);
  const inspectorRef = useRef<HTMLElement>(null);
  const [revealTick, setRevealTick] = useState(0);
  const modelRef = useRef(model);
  modelRef.current = model;
  const [changeTick, setChangeTick] = useState(0);
  const [saveState, setSaveState] = useState<SaveState>({ status: "idle", message: "" });
  const [jumpMessage, setJumpMessage] = useState<string | null>(null);
  const aliveRef = useRef(true);
  const activeRunRef = useRef<string | null>(runId);
  activeRunRef.current = runId;
  const sequenceRef = useRef(0);
  const queueRef = useRef<Promise<void>>(Promise.resolve());
  const layoutCapabilities: CapabilityContext | null =
    typeof context?.capabilities?.has === "function" ? context.capabilities : null;
  const layoutAllowed = layoutCapabilities?.has("run:layout:write") === true;
  const layoutDeniedReason = layoutAllowed ? null : layoutCapabilities === null
    ? "宿主没有提供能力上下文，布局写入能力未知；节点拖动与布局保存已停用。"
    : `布局写入未开启（${capabilityReason(layoutCapabilities, "run:layout:write")}）；节点拖动与布局保存已停用。`;
  const sealedReadOnly = snapshot.summary.data?.sealed === true || saveState.kind === "sealed";
  const storeRunMatches = snapshot.runId === runId;
  const graphBusy = !storeRunMatches || ((snapshot.graph.status === "idle" || snapshot.graph.status === "loading") && snapshot.graph.data === null);
  const stateBusy = !storeRunMatches || ((snapshot.state.status === "idle" || snapshot.state.status === "loading") && snapshot.state.data === null);
  const summaryBusy = !storeRunMatches || ((snapshot.summary.status === "idle" || snapshot.summary.status === "loading") && snapshot.summary.data === null);
  const summaryKnown = storeRunMatches && snapshot.summary.data !== null;
  const readOnly = sealedReadOnly || !summaryKnown || !layoutAllowed;
  const loading = graphBusy || stateBusy || summaryBusy || !layoutReady;

  useEffect(() => {
    if (!validRunId || runId === null) return undefined;
    store.openRun(runId);
    return () => { store.closeRun(); };
  }, [port, runId, store, validRunId]);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      sequenceRef.current += 1;
    };
  }, []);

  useEffect(() => {
    if (typeof window === "undefined") return undefined;
    const onPopState = (): void => {
      handledIntentRef.current = null;
      setSearch(window.location.search);
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  useEffect(() => {
    seededRunRef.current = null;
    sequenceRef.current += 1;
    positionsRef.current = {};
    viewportRef.current = DEFAULT_VIEWPORT;
    setPositions({});
    setViewport(DEFAULT_VIEWPORT);
    setHasViewport(false);
    setLayoutReady(false);
    setChangeTick(0);
    setSaveState({ status: "idle", message: "" });
    setJumpMessage(null);
    handledIntentRef.current = null;
    setRevealTick(0);
    if (typeof window !== "undefined") setSearch(window.location.search);
  }, [runId]);

  useEffect(() => {
    if (runId === null || !validRunId || seededRunRef.current === runId) return;
    const slice = snapshot.layout;
    if (slice.status === "idle" || slice.status === "loading") return;
    seededRunRef.current = runId;
    if (slice.data?.valid) {
      const nextPositions: Record<string, GraphNodePoint> = {};
      for (const [id, point] of Object.entries(slice.data.nodes)) nextPositions[id] = { x: point.x, y: point.y };
      positionsRef.current = nextPositions;
      setPositions(nextPositions);
      if (slice.data.viewport !== null) {
        const restored = { x: slice.data.viewport.x, y: slice.data.viewport.y, zoom: slice.data.viewport.zoom };
        viewportRef.current = restored;
        setViewport(restored);
        setHasViewport(true);
      }
    }
    setLayoutReady(true);
  }, [runId, snapshot.layout, validRunId]);

  const persistLayout = useCallback((currentRun: string, document: RunLayoutDocument): void => {
    const sequence = ++sequenceRef.current;
    setSaveState({ status: "saving", message: "" });
    const task = queueRef.current.then(async () => {
      const result = await writer.saveLayout(currentRun, document);
      if (!aliveRef.current || sequence !== sequenceRef.current || activeRunRef.current !== currentRun) return;
      if (result.ok) {
        setSaveState({ status: "saved", message: "" });
      } else if (result.error.kind !== "aborted") {
        setSaveState({ status: "error", message: saveErrorText(result.error), kind: result.error.kind });
      }
    });
    queueRef.current = task.then(() => undefined, () => undefined);
  }, [writer]);

  useEffect(() => {
    if (changeTick === 0 || !validRunId || runId === null || readOnly) return undefined;
    const currentRun = runId;
    setSaveState({ status: "pending", message: "" });
    const timer = globalThis.setTimeout(() => {
      persistLayout(currentRun, layoutDocumentFor(modelRef.current, positionsRef.current, viewportRef.current));
    }, 320);
    return () => globalThis.clearTimeout(timer);
  }, [changeTick, persistLayout, readOnly, runId, validRunId]);

  const updateUrl = useCallback((mutate: (params: URLSearchParams) => void, push: boolean): void => {
    if (typeof window === "undefined") return;
    const url = new URL(window.location.href);
    mutate(url.searchParams);
    const next = `${url.pathname}${url.search}${url.hash}`;
    if (push) window.history.pushState(window.history.state, "", next);
    else window.history.replaceState(window.history.state, "", next);
    setSearch(url.search);
  }, []);

  const select = useCallback((id: string): void => {
    if (runId !== null) handledIntentRef.current = `${runId}\u0000${id}`;
    setJumpMessage(null);
    updateUrl((params) => { params.set("node", id); }, true);
  }, [runId, updateUrl]);

  const changeView = useCallback((view: FlowViewName): void => {
    updateUrl((params) => {
      if (view === "tree") params.set("view", "tree");
      else params.delete("view");
    }, false);
  }, [updateUrl]);

  useEffect(() => {
    if (loading || runId === null || flowLocation.node === null || !storeRunMatches) return;
    const key = `${runId}\u0000${flowLocation.node}`;
    if (handledIntentRef.current === key) return;
    handledIntentRef.current = key;
    if (resolution.status === "found") {
      // An explicit tree view survives a refresh even when the selected item is
      // a graph node; only non-node selections opened from graph switch to tree.
      const targetView: FlowViewName = flowLocation.view === "tree" || resolution.kind !== "node" ? "tree" : "graph";
      if (flowLocation.view !== targetView) changeView(targetView);
      if (targetView === "graph") setRevealTick((tick) => tick + 1);
    }
    const target = inspectorRef.current;
    if (target !== null) {
      target.focus({ preventScroll: true });
      if (typeof target.scrollIntoView === "function") target.scrollIntoView({ block: "nearest" });
    }
  }, [changeView, flowLocation.node, flowLocation.view, loading, resolution, runId, storeRunMatches]);

  const handleMoveNode = useCallback((id: string, point: GraphNodePoint): void => {
    if (readOnly) return;
    setPositions((previous) => {
      const next = { ...previous, [id]: point };
      positionsRef.current = next;
      return next;
    });
    setChangeTick((tick) => tick + 1);
  }, [readOnly]);

  const handleViewportChange = useCallback((next: GraphViewport): void => {
    viewportRef.current = next;
    setViewport(next);
    setHasViewport(true);
    if (!readOnly) setChangeTick((tick) => tick + 1);
  }, [readOnly]);

  const retryLayout = useCallback((): void => {
    if (runId === null || !validRunId || readOnly) return;
    persistLayout(runId, layoutDocumentFor(modelRef.current, positionsRef.current, viewportRef.current));
  }, [persistLayout, readOnly, runId, validRunId]);

  const jumpEvidence = useCallback((intent: EvidenceIntent): void => {
    const url = evidenceIntentUrl(intent);
    setJumpMessage(`已生成时间线定位意图：${url}。时间线模块尚未接入，本页保持当前流程视图，未执行页面跳转。`);
  }, []);

  if (runId === null || !validRunId) {
    return (
      <div className="flow-page">
        <div className="flow-invalid" role="alert">
          <strong>未找到有效的运行地址</strong>
          <p>请从运行列表进入，或检查地址中的 runId。</p>
        </div>
      </div>
    );
  }

  let sliceMessage: string | null = null;
  if (!loading && model.source === "state-only") {
    const status = snapshot.graph.status;
    const detail = snapshot.graph.error?.message ?? "";
    sliceMessage = status === "ready"
      ? "运行图为空，当前仅展示 state 中的任务项与票；未合成节点或边。"
      : `未加载到运行图（${status}${detail.length > 0 ? `：${detail}` : ""}），当前仅展示 state 中的任务项与票；未合成节点或边。`;
  } else if (!loading && model.source !== "graph" && model.nodes.length === 0 && snapshot.graph.data === null && snapshot.graph.status !== "ready") {
    sliceMessage = `运行图切片不可用（${snapshot.graph.status}${snapshot.graph.error?.message ? `：${snapshot.graph.error.message}` : ""}）；当前没有可展示的流程结构。`;
  }
  const selectedCanonical = resolution.status === "found" ? resolution.canonical : null;
  const layoutCanRetry = saveState.status === "error" && saveState.kind !== "sealed" && !sealedReadOnly && layoutAllowed;
  const loadCanRetry = !loading && [snapshot.graph.status, snapshot.state.status].some((status) =>
    status === "request-error" || status === "parse-error" || status === "forbidden" || status === "stale");

  return (
    <article className="flow-page" aria-labelledby="flow-title">
      <div className="flow-shell">
        <FlowHeader
          model={model}
          view={flowLocation.view}
          selectedRequested={flowLocation.node}
          onViewChange={changeView}
        />
        <div className="flow-save-line">
          <span className="flow-save-status" data-save-status={saveState.status} data-read-only={readOnly} role="status">
            <i aria-hidden="true" />{saveStatusText(saveState)}
          </span>
          {sealedReadOnly ? <span className="flow-readonly-note">封存只读：节点拖动与布局保存已停用。</span> : null}
          {layoutDeniedReason !== null ? <span className="flow-readonly-note" data-layout-denied="true">{layoutDeniedReason}</span> : null}
          {snapshot.layout.status === "parse-error" || snapshot.layout.status === "request-error" || snapshot.layout.status === "forbidden" ? (
            <span className="flow-readonly-note">布局切片未采用（{snapshot.layout.status}），已使用默认位置。</span>
          ) : null}
          {layoutCanRetry ? (
            <button type="button" className="flow-retry-button flow-retry-layout" onClick={retryLayout}>重试保存布局</button>
          ) : null}
          {loadCanRetry ? (
            <button type="button" className="flow-retry-button flow-retry-load" onClick={() => { seededRunRef.current = null; void store.refresh(); }}>重试读取运行数据</button>
          ) : null}
        </div>
        <FlowWorkspace
          model={model}
          view={flowLocation.view}
          selectedRequested={flowLocation.node}
          selectedCanonical={selectedCanonical}
          inspector={inspector}
          positions={positions}
          initialViewport={hasViewport ? viewport : null}
          revealTick={revealTick}
          inspectorRef={inspectorRef}
          readOnly={readOnly}
          jumpMessage={jumpMessage}
          loading={loading}
          sliceMessage={sliceMessage}
          onSelect={select}
          onMoveNode={handleMoveNode}
          onViewportChange={handleViewportChange}
          onJumpEvidence={jumpEvidence}
        />
      </div>
    </article>
  );
}

export { autoLayoutNodes };
