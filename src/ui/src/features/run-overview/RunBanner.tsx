import type { RunStatus } from "../../domain";

export interface RunBannerProps {
  status: RunStatus | "unknown" | "unavailable" | "loading";
  runId: string;
  statusText: string;
  warning: string | null;
  unavailable: boolean;
  loaded: boolean;
  sealed: boolean;
  reconciled: boolean;
  error: boolean;
  errorText: string;
}

export function RunBanner(props: RunBannerProps) {
  const { status, runId, statusText, warning, unavailable, loaded, sealed, reconciled, error, errorText } = props;
  return (
    <header data-testid="run-banner" data-status={status} className="se-banner">
      <span className="se-banner-title">SE run view</span>
      <span data-testid="run-id">run: {runId}</span>
      {unavailable ? (
        <span data-testid="state-unavailable">state unavailable</span>
      ) : (
        <span data-testid="run-status">status: {statusText}</span>
      )}
      {loaded && warning ? <span data-testid="status-warning">{warning}</span> : null}
      {sealed ? <span data-testid="banner-sealed">已封存</span> : null}
      {reconciled ? <span data-testid="banner-reconciled">已恢复</span> : null}
      {error ? <span data-testid="banner-error" role="alert">错误{errorText ? `: ${errorText}` : ""}</span> : null}
    </header>
  );
}
