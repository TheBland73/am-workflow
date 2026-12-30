import React from "react";

interface ErrorBoundaryState {
  error: Error | null;
}

const FALLBACK = "页面遇到未预期的问题。请重新加载后继续；已保存的记录不受影响。";

/** Keep short, deliberate UI messages while withholding paths, URLs, and stacks. */
export function safeErrorText(error: unknown): string {
  if (!(error instanceof Error)) return FALLBACK;
  const message = error.message.replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();
  if (message === "" || message.length > 160) return FALLBACK;
  if (/(?:[A-Za-z]:[\\/]|\\\\|file:\/\/|https?:\/\/|(?:^|\s)\/[A-Za-z0-9._-]+\/[A-Za-z0-9._/-]+|\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b|\bat\s+[^\s]+\s+\(|\.js:\d+|\.tsx?:\d+|\b(?:token|secret|password|authorization|cookie)\s*[=:])/i.test(message)) {
    return FALLBACK;
  }
  return message;
}

export class ErrorBoundary extends React.Component<{ children: React.ReactNode }, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error };
  }

  render(): React.ReactNode {
    if (this.state.error) {
      return (
        <div data-testid="app-error" role="alert">
          <strong>页面遇到了一点问题</strong>
          <p>{safeErrorText(this.state.error)}</p>
          <button type="button" onClick={() => { window.location.reload(); }}>重新加载页面</button>
        </div>
      );
    }
    return this.props.children;
  }
}
