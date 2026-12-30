import { Component } from "react";
import type { ErrorInfo, ReactNode } from "react";

interface BoundaryProps {
  readonly resetKey: string;
  readonly className: string;
  readonly children: ReactNode;
  readonly renderFallback: (error: Error, retry: () => void) => ReactNode;
}

interface BoundaryState {
  readonly error: Error | null;
  readonly attempt: number;
}

/** Local recovery boundary. A failed contribution cannot unmount the surrounding shell. */
export class ErrorBoundary extends Component<BoundaryProps, BoundaryState> {
  state: BoundaryState = { error: null, attempt: 0 };

  static getDerivedStateFromError(error: unknown): Partial<BoundaryState> {
    return { error: error instanceof Error ? error : new Error(String(error)) };
  }

  componentDidCatch(_error: Error, _info: ErrorInfo): void {
    // React reports the caught error to its dev console. The shell's fallback owns recovery.
  }

  componentDidUpdate(previous: BoundaryProps): void {
    if (previous.resetKey !== this.props.resetKey && this.state.error) {
      this.setState({ error: null });
    }
  }

  private retry = (): void => {
    this.setState((previous) => ({ error: null, attempt: previous.attempt + 1 }));
  };

  render(): ReactNode {
    if (this.state.error) return this.props.renderFallback(this.state.error, this.retry);
    return <div key={this.state.attempt} className={this.props.className}>{this.props.children}</div>;
  }
}
