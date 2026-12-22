import { lazy } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { ModuleManifest, ModuleSurfaceProps } from "../core/registry";
import { builtInModules, runModules } from "../modules";
import { createAppService } from "../../server/app-service.ts";
import { runIdFromPath, runPath } from "../workbench/run-route";
import { RunWorkbench } from "../workbench/RunWorkbench";

const RUN = "20261222T120000000000Z-fixture01";

function specimen(id: string, order: number, requires: readonly string[] = []): ModuleManifest {
  return {
    id, title: `字迹 ${id}`, scope: "run", order, requires,
    views: [{ id: `${id}.home`, title: "首页", component: lazy(async () => ({
      default: ({ context }: ModuleSurfaceProps) => <output data-testid="location">{context.location.moduleId}/{context.location.viewId}/{context.location.runId}</output>,
    })) }],
    nav: { viewId: `${id}.home`, group: "run", label: id },
  };
}

afterEach(() => {
  window.history.replaceState(null, "", "/");
  delete document.documentElement.dataset.theme;
  delete document.documentElement.dataset.themePreference;
});

describe("#97 run-scoped workbench host", () => {
  it("recognises only canonical run URLs and keeps malformed segments out", () => {
    expect(runIdFromPath(`/runs/${RUN}`)).toBe(RUN);
    expect(runIdFromPath(`/runs/${RUN}/`)).toBe(RUN);
    expect(runIdFromPath(`/run/${RUN}`)).toBe(RUN);
    expect(runIdFromPath(`/run/${RUN}/`)).toBe(RUN);
    expect(runPath(RUN)).toBe(`/runs/${RUN}`);
    expect(runIdFromPath("/runs/%2e%2e")).toBeNull();
    expect(runIdFromPath("/run/a/b")).toBeNull();
    expect(runIdFromPath("/runs/a/b")).toBeNull();
    expect(runIdFromPath("/")).toBeNull();
    expect(runIdFromPath("/runs/%E0%A4%A")).toBeNull();
  });

  it("serves the built entry for canonical run routes without a catch-all fallback", async () => {
    const root = await mkdtemp(join(tmpdir(), "se-run-entry-"));
    const assets = join(root, "dist");
    await mkdir(assets);
    await writeFile(join(assets, "index.html"), "<!doctype html><title>run entry</title>", "utf8");
    const service = createAppService({
      appInfo: { name: "run-entry-test", version: "0.0.0", platform: "win32" },
      runsDir: join(root, "runs"), assetsDir: assets, secureCookies: false,
    });
    try {
      const address = await service.start();
      for (const pathname of [`/runs/${RUN}`, `/runs/${RUN}/`, `/run/${RUN}`, `/run/${RUN}/`, `/runs/${RUN}?tab=run-overview&theme=dark`]) {
        const response = await fetch(address.origin + pathname);
        expect(response.status).toBe(200);
        expect(response.headers.get("content-type")).toContain("text/html");
        expect(await response.text()).toContain("<title>run entry</title>");
      }
      for (const pathname of [`/runs/${RUN}/extra`, "/runs/-malformed", "/not-a-run"]) {
        expect((await fetch(address.origin + pathname)).status).toBe(404);
      }
      expect((await fetch(address.origin + `/runs/${RUN}`, { method: "POST" })).status).toBe(403);
    } finally {
      await service.close();
      await rm(root, { recursive: true, force: true });
    }
  });

  it("registers a lazy run overview without changing the standalone demonstration aggregate", () => {
    expect(builtInModules.map((module) => module.id)).toEqual(["sample-alpha", "sample-beta"]);
    expect(runModules.map((module) => [module.id, module.scope, module.order, module.nav?.group, module.requires])).toEqual([
      ["run-overview", "run", 0, "run", ["run:read"]],
      ["evidence", "run", 30, "run", ["run:read"]],
    ]);
    expect(runModules[0]!.views).toHaveLength(1);
    expect((runModules[0]!.views[0]!.component as unknown as { $$typeof: symbol }).$$typeof).toBe(Symbol.for("react.lazy"));
    expect(runModules[1]!.views).toHaveLength(2);
    for (const view of runModules[1]!.views) {
      expect((view.component as unknown as { $$typeof: symbol }).$$typeof).toBe(Symbol.for("react.lazy"));
    }
  });

  it("owns run identity across tabs, restores a requested tab and preserves run on navigation", async () => {
    window.history.replaceState(null, "", `/runs/${RUN}?tab=second&theme=dark`);
    const modules = [specimen("first", 10, ["run:read"]), specimen("second", 20, ["run:read"])];
    render(<RunWorkbench runId={RUN} modules={modules} initialTheme="dark" />);
    expect(await screen.findByText(`second/second.home/${RUN}`)).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "运行内导航" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /字迹 second/ })).toHaveAttribute("aria-current", "page");
    expect(document.documentElement.dataset.theme).toBe("dark");

    fireEvent.click(screen.getByRole("button", { name: /字迹 first/ }));
    expect(await screen.findByText(`first/first.home/${RUN}`)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /字迹 first/ })).toHaveAttribute("aria-current", "page");
    expect(new URL(window.location.href).searchParams.get("tab")).toBeNull();
    expect(new URL(window.location.href).pathname).toBe(`/runs/${RUN}`);

    fireEvent.click(screen.getByRole("button", { name: /字迹 second/ }));
    expect(await screen.findByText(`second/second.home/${RUN}`)).toBeInTheDocument();
    expect(new URL(window.location.href).searchParams.get("tab")).toBe("second");

    fireEvent.click(screen.getByRole("button", { name: "浅色" }));
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(screen.getByRole("button", { name: "浅色" })).toHaveAttribute("aria-pressed", "true");
  });

  it("falls back to the first available contribution when a tab name is unknown", async () => {
    window.history.replaceState(null, "", `/runs/${RUN}?tab=no-such-module`);
    render(<RunWorkbench runId={RUN} modules={[specimen("first", 10), specimen("second", 20)]} />);
    expect(await screen.findByText(`first/first.home/${RUN}`)).toBeInTheDocument();
  });

  it("renders only contributions granted by the host and omits the subnav when none are granted", async () => {
    const modules = [specimen("alpha", 10, ["run:read"]), specimen("beta", 20, ["run:admin"])];
    const first = render(<RunWorkbench runId={RUN} modules={modules} activeCapabilities={["run:read"]} />);
    expect(await screen.findByText(`alpha/alpha.home/${RUN}`)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /字迹 alpha/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /字迹 beta/ })).not.toBeInTheDocument();
    first.unmount();

    render(<RunWorkbench runId={RUN} modules={[modules[0]!]} activeCapabilities={[]} />);
    expect(screen.queryByRole("navigation", { name: "运行内导航" })).not.toBeInTheDocument();
    expect(screen.queryByTestId("location")).not.toBeInTheDocument();
  });

  it("submits a valid run switch through the full-navigation adapter and rejects malformed ids", async () => {
    const navigateTo = vi.fn();
    render(<RunWorkbench runId={RUN} modules={[specimen("first", 10)]} navigateTo={navigateTo} />);
    expect(await screen.findByText(`first/first.home/${RUN}`)).toBeInTheDocument();
    const input = screen.getByRole("textbox", { name: "切换运行" });
    const form = input.closest("form")!;
    fireEvent.change(input, { target: { value: "  .. " } });
    fireEvent.submit(form);
    expect(screen.getByRole("alert")).toHaveTextContent("请输入有效的运行 ID。");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(navigateTo).not.toHaveBeenCalled();

    fireEvent.change(input, { target: { value: "  run-next-02  " } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.submit(form);
    expect(navigateTo).toHaveBeenCalledTimes(1);
    expect(navigateTo.mock.calls).toEqual([["/runs/run-next-02"]]);
  });
});
