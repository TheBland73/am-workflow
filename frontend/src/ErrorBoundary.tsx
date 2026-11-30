import { Component, type ErrorInfo, type ReactNode } from "react";

interface Props {
  children: ReactNode;
}

interface State {
  error: Error | null;
}

const shell: React.CSSProperties = {
  minHeight: "100vh",
  display: "grid",
  placeItems: "center",
  padding: 32,
  background: "#f5f5f7",
  fontFamily:
    '-apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI Variable Text", "PingFang SC", system-ui, sans-serif',
  color: "#1d1d1f",
};

const card: React.CSSProperties = {
  width: "min(640px, 100%)",
  padding: "24px 26px 22px",
  borderRadius: 12,
  background: "#fff",
  boxShadow: "0 0 0 0.5px rgba(0,0,0,.06), 0 12px 40px rgba(0,0,0,.12)",
};

/**
 * 页面级兜底：单个面板的数据形状异常不应该让整个应用白屏。
 * 这里只捕获渲染期错误，网络错误仍由 react-query / 组件自己处理。
 */
export default class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("[render-error]", error, info.componentStack);
  }

  render() {
    const { error } = this.state;
    if (!error) return <>{this.props.children}</>;
    return (
      <div style={shell}>
        <div style={card}>
          <div
            style={{
              fontFamily: '"SF Mono", ui-monospace, Menlo, Consolas, monospace',
              fontSize: 10,
              letterSpacing: "0.12em",
              color: "#ff3b30",
            }}
          >
            RENDER ERROR
          </div>
          <h1 style={{ margin: "6px 0 4px", fontSize: 20, fontWeight: 600 }}>页面渲染出错</h1>
          <p style={{ margin: 0, color: "#6e6e73", fontSize: 12.5 }}>
            {error.message || "未知错误"}
          </p>
          <pre
            style={{
              marginTop: 14,
              maxHeight: 220,
              overflow: "auto",
              padding: "10px 12px",
              borderRadius: 8,
              background: "#f5f5f7",
              fontFamily: '"SF Mono", ui-monospace, Menlo, Consolas, monospace',
              fontSize: 11,
              lineHeight: 1.5,
              color: "#6e6e73",
            }}
          >
            {error.stack}
          </pre>
          <div style={{ display: "flex", gap: 8, marginTop: 16 }}>
            <button type="button" onClick={() => this.setState({ error: null })} style={primary}>
              重试
            </button>
            <button type="button" onClick={() => window.location.reload()} style={secondary}>
              重新加载
            </button>
          </div>
        </div>
      </div>
    );
  }
}

const primary: React.CSSProperties = {
  height: 28,
  padding: "0 14px",
  borderRadius: 6,
  border: 0,
  background: "#0071e3",
  color: "#fff",
  fontSize: 12.5,
  fontWeight: 500,
  cursor: "pointer",
};

const secondary: React.CSSProperties = {
  ...primary,
  background: "#fff",
  color: "#1d1d1f",
  boxShadow: "inset 0 0 0 0.5px rgba(0,0,0,.16)",
};
