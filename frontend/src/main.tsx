import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { App as AntApp, ConfigProvider } from "antd";
import zhCN from "antd/locale/zh_CN";
import App from "./App";
import ErrorBoundary from "./ErrorBoundary";

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
});

/* antd 只承担 message / 少量表单控件；视觉取值跟 macOS 外壳对齐。 */
const FONT =
  '-apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI Variable Text", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", system-ui, sans-serif';

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ConfigProvider
      locale={zhCN}
      theme={{
        token: {
          colorPrimary: "#0071e3",
          colorInfo: "#0071e3",
          colorLink: "#0066cc",
          colorText: "#1d1d1f",
          colorTextSecondary: "#6e6e73",
          colorBorder: "#d2d2d7",
          colorBgContainer: "#ffffff",
          borderRadius: 6,
          controlHeight: 32,
          fontSize: 14,
          fontFamily: FONT,
        },
        components: {
          Button: { fontWeight: 500, primaryShadow: "none", defaultShadow: "none" },
          Table: { headerBg: "transparent", rowHoverBg: "#f5f5f7" },
          Modal: { contentBg: "#ffffff", headerBg: "#ffffff" },
          Drawer: { colorBgElevated: "#ffffff" },
        },
      }}
    >
      <AntApp>
        <QueryClientProvider client={queryClient}>
          <BrowserRouter>
            <ErrorBoundary>
              <App />
            </ErrorBoundary>
          </BrowserRouter>
        </QueryClientProvider>
      </AntApp>
    </ConfigProvider>
  </React.StrictMode>,
);
