import { lazy } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ModuleManifest } from "../core/registry";
import { RunWorkbench } from "../workbench/RunWorkbench";

const RUN = "20261222T120000000000Z-exit-fixture";

function specimen(id: string, order: number): ModuleManifest {
  return {
    id,
    title: `字迹 ${id}`,
    scope: "run",
    order,
    requires: ["run:read"],
    views: [{
      id: `${id}.home`,
      title: "首页",
      component: lazy(async () => ({
        default: () => <output data-testid="location">{id}</output>,
      })),
    }],
    nav: { viewId: `${id}.home`, group: "run", label: id },
  };
}

afterEach(() => {
  cleanup();
  window.history.replaceState(null, "", "/");
  delete document.documentElement.dataset.theme;
  delete document.documentElement.dataset.themePreference;
});

describe("#235 run exit action", () => {
  it("keeps a labeled return-to-workbench action on every run tab and delegates to the host adapter", async () => {
    window.history.replaceState(null, "", `/runs/${RUN}?tab=second&theme=light`);
    const navigateTo = vi.fn();
    render(<RunWorkbench runId={RUN} modules={[specimen("first", 10), specimen("second", 20)]} navigateTo={navigateTo} />);

    expect(await screen.findByText("second")).toBeInTheDocument();
    const exit = screen.getByRole("button", { name: "返回工作台" });
    expect(exit).toHaveAttribute("title", "返回工作台");
    expect(exit).not.toHaveTextContent("不影响正在运行的任务");
    expect(document.querySelector(".run-subnav__context")).toBeNull();
    expect(document.querySelector(".run-subnav__tab small")).toBeNull();
    expect(screen.queryByText(`RUN · ${RUN}`)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /字迹 first/ }));
    expect(await screen.findByText("first")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "返回工作台" }));

    expect(navigateTo).toHaveBeenCalledTimes(1);
    expect(navigateTo).toHaveBeenCalledWith("/");
  });

  it("keeps the exit action available and operable when the sidebar collapses", async () => {
    const navigateTo = vi.fn();
    render(<RunWorkbench runId={RUN} modules={[specimen("first", 10)]} navigateTo={navigateTo} />);

    expect(await screen.findByText("first")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "折叠侧栏" }));
    expect(screen.getByTestId("app")).toHaveAttribute("data-sidebar-open", "false");

    fireEvent.click(screen.getByRole("button", { name: "返回工作台" }));
    expect(navigateTo).toHaveBeenCalledWith("/");
  });
});
