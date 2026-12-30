import { useCallback, useEffect, useRef, useState } from "react";
import type { CapabilityFact } from "../core/registry";
import { apiRequest } from "./preferences";

/** Custom-event contract emitted by settings/environment surfaces after capability-changing actions. */
const CAPABILITIES_CHANGED_EVENT = "se:capabilities-changed";

export interface HostCapabilityState {
  readonly status: "loading" | "ready" | "error";
  readonly facts: readonly CapabilityFact[];
  readonly error: string | null;
  refresh(showLoading?: boolean): void;
}

interface CapabilityPayload {
  readonly items?: unknown;
}

function isCapabilityFacts(value: unknown): value is readonly CapabilityFact[] {
  return Array.isArray(value) && value.every((item) => {
    if (typeof item !== "object" || item === null) return false;
    const candidate = item as Record<string, unknown>;
    return typeof candidate.id === "string" && candidate.id.trim() !== ""
      && typeof candidate.active === "boolean"
      && (candidate.label === undefined || typeof candidate.label === "string")
      && (candidate.detail === undefined || typeof candidate.detail === "string");
  });
}

function errorMessage(cause: unknown): string {
  return cause instanceof Error && cause.message.trim() !== ""
    ? cause.message
    : "未能读取本机能力列表。";
}

/**
 * Live host capability facts for long-lived shell surfaces. A failed refresh
 * withdraws grants instead of presenting stale authority as still available.
 */
export function useHostCapabilities(pollMs = 15_000): HostCapabilityState {
  const [state, setState] = useState<Omit<HostCapabilityState, "refresh">>({ status: "loading", facts: [], error: null });
  const sequence = useRef(0);
  const mounted = useRef(false);

  const refresh = useCallback((showLoading = false): void => {
    const ticket = ++sequence.current;
    if (showLoading) setState({ status: "loading", facts: [], error: null });
    void apiRequest<CapabilityPayload>("/api/capabilities").then((payload) => {
      if (!mounted.current || ticket !== sequence.current) return;
      if (!isCapabilityFacts(payload.items)) throw new Error("能力列表响应格式无效。");
      setState({ status: "ready", facts: payload.items, error: null });
    }).catch((cause: unknown) => {
      if (!mounted.current || ticket !== sequence.current) return;
      setState({ status: "error", facts: [], error: errorMessage(cause) });
    });
  }, []);

  useEffect(() => {
    mounted.current = true;
    refresh(true);
    const onRefresh = (): void => refresh(false);
    const onVisibility = (): void => { if (document.visibilityState === "visible") refresh(false); };
    window.addEventListener(CAPABILITIES_CHANGED_EVENT, onRefresh);
    window.addEventListener("focus", onRefresh);
    document.addEventListener("visibilitychange", onVisibility);
    const timer = window.setInterval(onRefresh, pollMs);
    return () => {
      mounted.current = false;
      sequence.current += 1;
      window.clearInterval(timer);
      window.removeEventListener(CAPABILITIES_CHANGED_EVENT, onRefresh);
      window.removeEventListener("focus", onRefresh);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [pollMs, refresh]);

  return { ...state, refresh };
}
