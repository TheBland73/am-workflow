import { afterEach, describe, expect, it, vi } from "vitest";

import { installPageLifecycle } from "./lifecycle";

describe("installPageLifecycle", () => {
  const originalBeacon = navigator.sendBeacon;

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    if (originalBeacon) navigator.sendBeacon = originalBeacon;
    else delete (navigator as unknown as Record<string, unknown>).sendBeacon;
  });

  it("页面开着时定时 ping，pagehide 时发 bye，卸载后停止", () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(() => Promise.resolve({} as Response));
    vi.stubGlobal("fetch", fetchMock);
    const beacon = vi.fn();
    Object.defineProperty(navigator, "sendBeacon", {
      value: beacon,
      configurable: true,
      writable: true,
    });

    const uninstall = installPageLifecycle();
    vi.advanceTimersByTime(15_000);
    expect(fetchMock).toHaveBeenCalledWith("/__gw/ping", { cache: "no-store" });

    window.dispatchEvent(new Event("pagehide"));
    expect(beacon).toHaveBeenCalledWith("/__gw/bye");

    uninstall();
    fetchMock.mockClear();
    vi.advanceTimersByTime(60_000);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
