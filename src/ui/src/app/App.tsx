import { useEffect, useState } from "react";
import { getJson } from "../api";
import { displayStatus, isPlainObject, isRunStatus, type RunState } from "../domain";

export interface AppProps {
  apiBase?: string;
  pollIntervalMs?: number;
}

type Loaded<T> = { status: "loading" } | { status: "ok"; value: T } | { status: "unavailable" };

export function App({ apiBase }: AppProps) {
  const [state, setState] = useState<Loaded<RunState>>({ status: "loading" });
  const [graphAvailable, setGraphAvailable] = useState<boolean | null>(null);

  useEffect(() => {
    let active = true;
    const options = { baseUrl: apiBase };
    (async () => {
      const [stateResult, graphResult] = await Promise.allSettled([
        getJson<unknown>("state.json", options),
        getJson<unknown>("graph.json", options),
      ]);
      if (!active) return;
      const stateValue = stateResult.status === "fulfilled" ? stateResult.value : null;
      setState(isPlainObject(stateValue) ? { status: "ok", value: stateValue as RunState } : { status: "unavailable" });
      const graphValue = graphResult.status === "fulfilled" ? graphResult.value : null;
      setGraphAvailable(isPlainObject(graphValue) && isPlainObject(graphValue.workflow));
    })();
    return () => {
      active = false;
    };
  }, [apiBase]);

  const unavailable = state.status === "unavailable";
  const loaded = state.status === "ok";
  const statusDisplay = loaded
    ? displayStatus(state.value.status, isRunStatus)
    : { text: unavailable ? "—" : "…", known: false, warning: null };
  const bannerStatus = unavailable
    ? "unavailable"
    : loaded
      ? statusDisplay.known && typeof state.value.status === "string"
        ? state.value.status
        : "unknown"
      : "loading";
  const runId = loaded && typeof state.value.run_id === "string" ? state.value.run_id : "—";

  return (
    <div data-testid="app" className="se-app">
      <header data-testid="run-banner" data-status={bannerStatus} className="se-banner">
        <span className="se-banner-title">SE run view</span>
        <span data-testid="run-id">run: {runId}</span>
        {unavailable ? (
          <span data-testid="state-unavailable">state unavailable</span>
        ) : (
          <span data-testid="run-status">status: {statusDisplay.text}</span>
        )}
        {loaded && statusDisplay.warning ? <span data-testid="status-warning">{statusDisplay.warning}</span> : null}
      </header>
      <main className="se-main">
        <section data-testid="graph-panel" className="se-graph-panel" data-state={graphAvailable === null ? "loading" : graphAvailable ? "ok" : "unavailable"}>
          {graphAvailable === false ? <div data-testid="graph-unavailable">graph unavailable</div> : null}
        </section>
      </main>
    </div>
  );
}
