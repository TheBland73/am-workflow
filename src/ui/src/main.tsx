import React from "react";
import { createRoot } from "react-dom/client";
import { App, ErrorBoundary } from "./app";
import "./styles/tokens.css";

const container = document.getElementById("root")!;

void import("./workbench/mount").then(({ mountRunRoute }) => {
  if (mountRunRoute(container)) return;
  createRoot(container).render(
    <ErrorBoundary>
      <App />
    </ErrorBoundary>,
  );
});
