import { useCallback, useEffect, useMemo, useState } from "react";
import { type ModuleContext } from "../../core/registry";
import {
  HttpRunDataPort,
  RunStore,
  isValidRunId,
  useRunStore,
} from "../../core/run/index.ts";
import { runIdFromPath } from "../../workbench/run-route";
import { FlowHeader, FlowWorkspace } from "./FlowWorkspace.tsx";
import { buildFlowDiagram, diagramNodeIdFor } from "./diagram.ts";
import {
  autoLayoutNodes,
  buildFlowModel,
  parseFlowLocation,
  resolveSelection,
} from "./model.ts";
import "./flow.css";

export default function FlowView({ context }: { context: ModuleContext }) {
  const runId = context.location.runId ?? (typeof window === "undefined" ? null : runIdFromPath(window.location.pathname));
  const validRunId = runId !== null && isValidRunId(runId);
  const port = useMemo(() => new HttpRunDataPort({ baseUrl: "" }), []);
  const store = useMemo(() => new RunStore(port), [port]);
  const snapshot = useRunStore(store);
  const [search, setSearch] = useState<string>(() => (typeof window === "undefined" ? "" : window.location.search));
  const flowLocation = useMemo(() => parseFlowLocation(search), [search]);
  const model = useMemo(() => buildFlowModel(snapshot.graph.data, snapshot.state.data), [snapshot.graph.data, snapshot.state.data]);
  const diagram = useMemo(() => buildFlowDiagram(model), [model]);
  // Cards may stand for a folded raw node, a collapsed decision, or a whole group.
  const resolution = useMemo(() => {
    const raw = resolveSelection(model, flowLocation.node);
    if (raw.status !== "missing") return raw;
    const mapped = diagramNodeIdFor(diagram, flowLocation.node);
    if (mapped === null) return raw;
    return { status: "found" as const, requested: flowLocation.node, canonical: mapped, kind: "node" as const };
  }, [diagram, model, flowLocation.node]);

  useEffect(() => {
    if (!validRunId || runId === null) return undefined;
    store.openRun(runId);
    return () => { store.closeRun(); };
  }, [port, runId, store, validRunId]);

  useEffect(() => {
    if (typeof window === "undefined") return undefined;
    const onPopState = (): void => setSearch(window.location.search);
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  useEffect(() => {
    if (typeof window !== "undefined") setSearch(window.location.search);
  }, [runId]);

  const updateUrl = useCallback((mutate: (params: URLSearchParams) => void): void => {
    if (typeof window === "undefined") return;
    const url = new URL(window.location.href);
    mutate(url.searchParams);
    const next = `${url.pathname}${url.search}${url.hash}`;
    window.history.pushState(window.history.state, "", next);
    setSearch(url.search);
  }, []);

  const select = useCallback((id: string): void => {
    updateUrl((params) => {
      params.set("node", id);
      params.delete("ticket");
    });
  }, [updateUrl]);

  const retryLoad = useCallback((): void => {
    void store.refresh();
  }, [store]);

  const loadFile = useCallback(async (path: string): Promise<{ ok: true; content: string } | { ok: false; message: string }> => {
    if (runId === null || !validRunId) return { ok: false, message: "缺少有效的运行地址" };
    const result = await port.readText(runId, path);
    return result.ok ? { ok: true, content: result.data } : { ok: false, message: result.error.message };
  }, [port, runId, validRunId]);

  useEffect(() => {
    if (flowLocation.view !== "graph") {
      updateUrl((params) => {
        params.delete("view");
        if (flowLocation.node !== null) params.set("node", flowLocation.node);
        params.delete("ticket");
      });
    }
  }, [flowLocation.node, flowLocation.view, updateUrl]);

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

  const storeRunMatches = snapshot.runId === runId;
  const graphBusy = !storeRunMatches || ((snapshot.graph.status === "idle" || snapshot.graph.status === "loading") && snapshot.graph.data === null);
  const stateBusy = !storeRunMatches || ((snapshot.state.status === "idle" || snapshot.state.status === "loading") && snapshot.state.data === null);
  const loading = graphBusy || stateBusy;

  let sliceMessage: string | null = null;
  if (!loading && model.source === "state-only") {
    sliceMessage = "运行图暂不可用，当前仅展示 state 中的任务；节点图暂不可用。";
  } else if (!loading && model.source === "empty") {
    const detail = snapshot.graph.error?.message ?? "";
    sliceMessage = `没有可展示的流程结构（${snapshot.graph.status}${detail.length > 0 ? `：${detail}` : ""}）。`;
  }
  const selectedCanonical = resolution.status === "found" ? resolution.canonical : null;
  const selectedKind = resolution.status === "found" ? resolution.kind : null;
  const loadCanRetry = !loading && [snapshot.graph.status, snapshot.state.status].some((status) =>
    status === "request-error" || status === "parse-error" || status === "forbidden" || status === "stale");

  return (
    <article className="flow-page" aria-labelledby="flow-title">
      <div className="flow-shell">
        <FlowHeader
          model={model}
          diagram={diagram}
          loading={loading}
          canRetry={loadCanRetry}
          onRetry={retryLoad}
        />
        <FlowWorkspace
          model={model}
          diagram={diagram}
          selectedRequested={flowLocation.node}
          selectedCanonical={selectedCanonical}
          selectedKind={selectedKind}
          loading={loading}
          sliceMessage={sliceMessage}
          onSelect={select}
          loadFile={loadFile}
        />
      </div>
    </article>
  );
}

export { autoLayoutNodes };
