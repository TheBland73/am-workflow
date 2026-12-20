import React from "react";
import { createRoot } from "react-dom/client";
import { App, ErrorBoundary } from "./app";
import "./styles/tokens.css";

createRoot(document.getElementById("root")!).render(
  <ErrorBoundary>
    <App />
  </ErrorBoundary>,
);
