import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { createCapabilityContext, validateRegistry } from "../core/registry";
import type { RegistryInput } from "../core/registry";
import { AppShell } from "../shell";
import type { NavigationContext } from "../shell";

function emptyRegistry() {
  const input: RegistryInput = { capabilities: [], modules: [] };
  const result = validateRegistry(input);
  if (!result.ok) throw new Error(JSON.stringify(result.errors));
  return result.registry;
}

function renderShell() {
  const navigation: NavigationContext = {
    location: { moduleId: "missing", viewId: "missing" },
    navigate: vi.fn(),
  };
  return render(
    <AppShell
      registry={emptyRegistry()}
      navigation={navigation}
      capabilities={createCapabilityContext([])}
    />,
  );
}

function pointerEvent(type: string, clientX: number, pointerId = 1): MouseEvent {
  const event = new MouseEvent(type, {
    bubbles: true,
    cancelable: true,
    button: 0,
    clientX,
  });
  Object.defineProperty(event, "pointerId", { value: pointerId });
  Object.defineProperty(event, "pointerType", { value: "mouse" });
  return event;
}

function drag(handle: HTMLElement, fromX: number, toX: number): void {
  fireEvent(handle, pointerEvent("pointerdown", fromX));
  fireEvent(window, pointerEvent("pointermove", toX));
  fireEvent(window, pointerEvent("pointerup", toX));
}

function sidebarWidth(app: HTMLElement): string {
  return app.style.getPropertyValue("--se-shell-sidebar-width");
}

describe("#276 resizable sidebar", () => {
  it("tracks the pointer 1:1 and commits the released width", () => {
    renderShell();
    const app = screen.getByTestId("app");
    const handle = screen.getByRole("separator", { name: "调整侧栏宽度" });

    expect(handle).toHaveAttribute("aria-orientation", "vertical");
    expect(handle).toHaveAttribute("aria-valuemin", "76");
    expect(handle).toHaveAttribute("aria-valuemax", "480");
    expect(handle).toHaveAttribute("aria-valuenow", "272");
    expect(handle).toHaveAttribute("tabindex", "0");
    expect(sidebarWidth(app)).toBe("");

    fireEvent(handle, pointerEvent("pointerdown", 300));
    expect(app).toHaveAttribute("data-sidebar-dragging", "true");
    expect(sidebarWidth(app)).toBe("272px");

    fireEvent(window, pointerEvent("pointermove", 340));
    expect(sidebarWidth(app)).toBe("312px");
    expect(handle).toHaveAttribute("aria-valuenow", "312");
    expect(handle).toHaveAttribute("aria-valuetext", "侧栏宽度 312 像素");

    fireEvent(window, pointerEvent("pointermove", 380));
    expect(sidebarWidth(app)).toBe("352px");
    expect(app).toHaveAttribute("data-sidebar-compact", "false");

    fireEvent(window, pointerEvent("pointerup", 380));
    expect(app).not.toHaveAttribute("data-sidebar-dragging");
    expect(app).toHaveAttribute("data-sidebar-open", "true");
    expect(sidebarWidth(app)).toBe("352px");
    expect(handle).toHaveAttribute("aria-valuenow", "352");
  });

  it("clamps to the maximum width that leaves a usable workspace", () => {
    renderShell();
    const app = screen.getByTestId("app");
    const handle = screen.getByRole("separator", { name: "调整侧栏宽度" });

    drag(handle, 300, 900);
    expect(sidebarWidth(app)).toBe("480px");
    expect(handle).toHaveAttribute("aria-valuemax", "480");
    expect(handle).toHaveAttribute("aria-valuenow", "480");

    drag(handle, 900, 800);
    expect(sidebarWidth(app)).toBe("380px");
    expect(handle).toHaveAttribute("aria-valuenow", "380");
  });

  it("collapses below the release threshold and restores the previous expanded width", () => {
    renderShell();
    const app = screen.getByTestId("app");
    const handle = screen.getByRole("separator", { name: "调整侧栏宽度" });

    drag(handle, 300, 380);
    expect(sidebarWidth(app)).toBe("352px");
    drag(handle, 380, 120);
    expect(app).toHaveAttribute("data-sidebar-open", "false");
    expect(app).toHaveAttribute("data-sidebar-compact", "true");
    expect(sidebarWidth(app)).toBe("");
    expect(handle).toHaveAttribute("aria-valuenow", "76");
    expect(screen.getByRole("button", { name: "展开侧栏" })).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(screen.getByRole("button", { name: "展开侧栏" }));
    expect(app).toHaveAttribute("data-sidebar-open", "true");
    expect(app).toHaveAttribute("data-sidebar-compact", "false");
    expect(sidebarWidth(app)).toBe("352px");
    expect(handle).toHaveAttribute("aria-valuenow", "352");
  });

  it("drags from the collapsed rail back to the minimum expanded width", () => {
    renderShell();
    const app = screen.getByTestId("app");
    const handle = screen.getByRole("separator", { name: "调整侧栏宽度" });
    fireEvent.click(screen.getByRole("button", { name: "折叠侧栏" }));

    fireEvent(handle, pointerEvent("pointerdown", 50));
    expect(sidebarWidth(app)).toBe("76px");
    fireEvent(window, pointerEvent("pointermove", 150));
    expect(sidebarWidth(app)).toBe("176px");
    expect(app).toHaveAttribute("data-sidebar-compact", "true");
    expect(app).toHaveAttribute("data-sidebar-dragging", "true");

    fireEvent(window, pointerEvent("pointerup", 150));
    expect(app).toHaveAttribute("data-sidebar-open", "true");
    expect(app).toHaveAttribute("data-sidebar-compact", "false");
    expect(app).not.toHaveAttribute("data-sidebar-dragging");
    expect(sidebarWidth(app)).toBe("192px");
    expect(handle).toHaveAttribute("aria-valuenow", "192");
  });

  it("restores the committed layout when a pointer gesture is cancelled", () => {
    renderShell();
    const app = screen.getByTestId("app");
    const handle = screen.getByRole("separator", { name: "调整侧栏宽度" });

    fireEvent(handle, pointerEvent("pointerdown", 300));
    fireEvent(window, pointerEvent("pointermove", 120));
    expect(sidebarWidth(app)).toBe("92px");
    expect(app).toHaveAttribute("data-sidebar-compact", "true");
    fireEvent(window, pointerEvent("pointercancel", 120));

    expect(app).not.toHaveAttribute("data-sidebar-dragging");
    expect(app).toHaveAttribute("data-sidebar-open", "true");
    expect(app).toHaveAttribute("data-sidebar-compact", "false");
    expect(sidebarWidth(app)).toBe("");
    expect(handle).toHaveAttribute("aria-valuenow", "272");
  });

  it("supports keyboard resize, collapse, expand and maximum width", () => {
    renderShell();
    const app = screen.getByTestId("app");
    const handle = screen.getByRole("separator", { name: "调整侧栏宽度" });
    handle.focus();

    fireEvent.keyDown(handle, { key: "ArrowRight" });
    expect(sidebarWidth(app)).toBe("288px");
    expect(handle).toHaveAttribute("aria-valuenow", "288");

    fireEvent.keyDown(handle, { key: "ArrowRight", shiftKey: true });
    expect(sidebarWidth(app)).toBe("352px");
    fireEvent.keyDown(handle, { key: "ArrowLeft" });
    expect(sidebarWidth(app)).toBe("336px");

    fireEvent.keyDown(handle, { key: "End" });
    expect(sidebarWidth(app)).toBe("480px");
    expect(handle).toHaveAttribute("aria-valuemax", "480");

    fireEvent.keyDown(handle, { key: "Home" });
    expect(app).toHaveAttribute("data-sidebar-open", "false");
    expect(app).toHaveAttribute("data-sidebar-compact", "true");
    expect(sidebarWidth(app)).toBe("");
    expect(handle).toHaveAttribute("aria-valuenow", "76");

    fireEvent.keyDown(handle, { key: "ArrowRight" });
    expect(app).toHaveAttribute("data-sidebar-open", "true");
    expect(sidebarWidth(app)).toBe("480px");

    fireEvent.keyDown(handle, { key: "Enter" });
    expect(app).toHaveAttribute("data-sidebar-open", "false");
    fireEvent.keyDown(handle, { key: " " });
    expect(app).toHaveAttribute("data-sidebar-open", "true");
    expect(sidebarWidth(app)).toBe("480px");
  });
});
