// Compatibility export for archived component tests only. Production entries import
// ErrorBoundary directly and must not reach the legacy stacked App or data hooks.
export { App } from "./App";
export type { AppProps } from "./App";
export { ErrorBoundary } from "./ErrorBoundary";
export { safeErrorText } from "./ErrorBoundary";
