import { afterEach, describe, expect, it, vi } from "vitest";
import { TITLEBAR_OVERLAY_COLORS } from "../../../shared/desktop-contract";
import { applyTheme } from "../shared/ui/theme";

const originalMatchMedia = Object.getOwnPropertyDescriptor(window, "matchMedia");
const expectedLight = { color: "#f5f5f7", symbolColor: "#1d1d1f" };
const expectedDark = { color: "#1c1c1e", symbolColor: "#f5f5f7" };

afterEach(() => {
  vi.restoreAllMocks();
  Reflect.deleteProperty(window, "seDesktop");
  if (originalMatchMedia) Object.defineProperty(window, "matchMedia", originalMatchMedia);
  else Reflect.deleteProperty(window, "matchMedia");
});

describe("native titlebar theme synchronization", () => {
  it("writes the UI theme before forwarding light, dark and system-resolved palettes", async () => {
    expect(TITLEBAR_OVERLAY_COLORS).toEqual({ light: expectedLight, dark: expectedDark });
    let dark = true;
    const listeners = new Set<() => void>();
    const query = {
      get matches() { return dark; },
      addEventListener: (_type: string, listener: () => void) => { listeners.add(listener); },
      removeEventListener: (_type: string, listener: () => void) => { listeners.delete(listener); },
    };
    Object.defineProperty(window, "matchMedia", { configurable: true, value: vi.fn(() => query) });
    const root = document.createElement("div");
    const observed: Array<{ palette: unknown; theme: string; preference: string; scheme: string }> = [];
    const setTitleBarTheme = vi.fn(async (palette: unknown) => {
      observed.push({
        palette,
        theme: root.dataset.theme ?? "",
        preference: root.dataset.themePreference ?? "",
        scheme: root.style.colorScheme,
      });
    });
    Object.defineProperty(window, "seDesktop", { configurable: true, value: { setTitleBarTheme } });

    const disposeSystem = applyTheme("system", root);
    expect(setTitleBarTheme).toHaveBeenLastCalledWith(expectedDark);
    dark = false;
    for (const listener of [...listeners]) listener();
    expect(setTitleBarTheme).toHaveBeenLastCalledWith(expectedLight);
    expect(observed).toEqual([
      { palette: expectedDark, theme: "dark", preference: "system", scheme: "dark" },
      { palette: expectedLight, theme: "light", preference: "system", scheme: "light" },
    ]);
    disposeSystem();
    dark = true;
    for (const listener of [...listeners]) listener();
    expect(setTitleBarTheme).toHaveBeenCalledTimes(2);

    const disposeDark = applyTheme("dark", root);
    const disposeLight = applyTheme("light", root);
    await Promise.resolve();
    expect(setTitleBarTheme).toHaveBeenLastCalledWith(expectedLight);
    expect(observed.slice(2)).toEqual([
      { palette: expectedDark, theme: "dark", preference: "dark", scheme: "dark" },
      { palette: expectedLight, theme: "light", preference: "light", scheme: "light" },
    ]);
    disposeDark();
    disposeLight();
  });

  it("keeps Web theme updates silent without the optional desktop bridge", () => {
    const root = document.createElement("div");
    expect(() => applyTheme("dark", root)).not.toThrow();
    expect(root.dataset.theme).toBe("dark");
    expect(root.dataset.themePreference).toBe("dark");
    expect(window.seDesktop).toBeUndefined();
  });
});
