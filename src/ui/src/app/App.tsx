import { useCallback, useState } from "react";
import { alignTimeline, buildTree, displayStatus, isRunStatus } from "../domain";
import { ApiProvider, useRunData, useSelection } from "../state";
import { RunBanner } from "../features/run-overview";
import { GraphView } from "../features/graph";
import { RunTree } from "../features/tree";
import { Timeline } from "../features/timeline";
import { TicketLogs } from "../features/logs";
import { ReadonlyPanels } from "../features/panels";
import { EvaluationPanel } from "../features/evaluation";
import { InterventionsPanel } from "../features/interventions";
import { HumanNodesPanel } from "../features/human";

export interface AppProps {
  apiBase?: string;
  pollIntervalMs?: number;
}

function RunView({ pollIntervalMs }: { pollIntervalMs?: number }) {
  const [refreshToken, setRefreshToken] = useState(0);
  const refresh = useCallback(() => setRefreshToken((value) => value + 1), []);
  const snapshot = useRunData(pollIntervalMs, refreshToken);
  const [selectedId, setSelectedId] = useSelection();
  const state = snapshot?.state ?? null;
  const loaded = snapshot?.stateStatus === "ok";
  const unavailable = snapshot?.stateStatus === "unavailable";
  const view = alignTimeline(snapshot?.stream ?? null, state, loaded);
  const statusRaw = state?.status;
  const knownStatus = isRunStatus(statusRaw);
  const bannerStatus = unavailable ? "unavailable" : loaded ? (knownStatus ? statusRaw : "unknown") : "loading";
  const statusDisplay = loaded ? displayStatus(statusRaw, isRunStatus) : null;
  const statusText = loaded
    ? `${statusDisplay?.text ?? "—"}${statusRaw === "waiting_human" ? " — waiting for human" : ""}`
    : unavailable ? "—" : "…";
  const runId = state && typeof state.run_id === "string" ? state.run_id : "—";
  const sealed = Boolean(snapshot?.manifestSealed || view.sealedEvent);
  const error = (loaded && statusRaw === "failed") || view.errorEvent;
  const phases = buildTree(snapshot?.graph ?? null, state);
  const graphState = snapshot === null ? "loading" : snapshot.graphLoaded ? "ok" : "unavailable";
  return (
    <div data-testid="app" className="se-app">
      <RunBanner
        status={bannerStatus}
        runId={runId}
        statusText={statusText}
        warning={loaded ? (statusDisplay?.warning ?? null) : null}
        unavailable={unavailable}
        loaded={loaded}
        sealed={sealed}
        reconciled={view.reconciled}
        error={error}
        errorText={view.errorText}
      />
      <main className="se-main">
        <RunTree phases={phases} selectedId={selectedId} onSelect={setSelectedId} />
        <section data-testid="graph-panel" className="se-graph-panel" data-state={graphState}>
          {snapshot !== null && !snapshot.graphLoaded ? (
            <div data-testid="graph-unavailable">graph unavailable</div>
          ) : null}
          {snapshot?.graphLoaded && snapshot.graph ? (
            <GraphView
              graph={snapshot.graph}
              state={state}
              selectedId={selectedId}
              onSelect={setSelectedId}
            />
          ) : null}
        </section>
      </main>
      <Timeline view={view} />
      <TicketLogs ticketId={selectedId} />
      {snapshot ? <ReadonlyPanels snapshot={snapshot} /> : null}
      <EvaluationPanel state={state} manifest={snapshot?.manifest ?? null} />
      <HumanNodesPanel state={state} events={view.visible} onSubmitted={refresh} />
      <InterventionsPanel onSubmitted={refresh} />
    </div>
  );
}

export function App({ apiBase, pollIntervalMs }: AppProps) {
  return (
    <ApiProvider value={apiBase ?? ""}>
      <RunView pollIntervalMs={pollIntervalMs} />
    </ApiProvider>
  );
}
