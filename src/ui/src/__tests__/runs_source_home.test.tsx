/// <reference types="vite/client" />
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import HomeView, { type HomeViewProps } from "../modules/home/HomeView";
import type { HomeApi } from "../modules/home/api";
import { createCapabilityContext, type ModuleContext } from "../core/registry";
import type { RunSummary } from "../../../shared/app-contract";
import type { RunsSourceSnapshot } from "../../../shared/runs-source-contract";

const DEFAULT_PATH = String.raw`D:\Project\SE\runs`;
const PROJECT = String.raw`D:\Projects\Atlas`;
const ATLAS_PATH = String.raw`D:\Projects\Atlas\runs`;
const EMPTY_PATH = String.raw`D:\Projects\Empty`;

function snapshot(overrides: Partial<RunsSourceSnapshot> = {}): RunsSourceSnapshot {
  return {
    currentPath: DEFAULT_PATH,
    defaultPath: DEFAULT_PATH,
    isDefault: true,
    recentPaths: [],
    notice: null,
    ...overrides,
  };
}

function run(runId: string, projectName: string): RunSummary {
  return {
    runId,
    projectName,
    status: "completed",
    createdAt: "2026-12-27T03:00:00.000Z",
    updatedAt: "2026-12-27T03:20:00.000Z",
    pending: false,
  };
}

function harness() {
  const api = {
    runs: vi.fn(async () => ({ runs: [run("default-run", "默认记录")] })),
    runDetail: vi.fn(async () => { throw new Error("not used on home"); }),
    environment: vi.fn(async () => ({
      state: "checked",
      readiness: "ready",
      checkedAt: "2026-12-27T03:55:00.000Z",
      startedAt: "2026-12-27T03:54:59.000Z",
      durationMs: 1000,
      checks: [],
    })),
    checkEnvironment: vi.fn(async () => ({
      state: "checked",
      readiness: "ready",
      checkedAt: "2026-12-27T03:55:00.000Z",
      startedAt: "2026-12-27T03:54:59.000Z",
      durationMs: 1000,
      checks: [],
    })),
    supervisor: vi.fn(async () => ({
      capabilities: {
        startNewRun: true,
        resumeExistingRun: false,
        submitControlledCommand: false,
        terminateProcessTree: true,
      },
      evidence: { adapter: "test", probedAt: "2026-12-27T03:55:00.000Z", detail: "test fixture" },
      records: [],
      notices: [],
    })),
    resume: vi.fn(async () => { throw new Error("not used"); }),
    stop: vi.fn(async () => { throw new Error("not used"); }),
    runsSource: vi.fn(async () => snapshot()),
    selectRunsSource: vi.fn(async (_path: string) => snapshot()),
    resetRunsSource: vi.fn(async () => snapshot()),
  };
  const context = {
    capabilities: createCapabilityContext(["run:read", "settings:read"]),
    location: { moduleId: "app-home", viewId: "home" },
    navigate: vi.fn(),
    notify: vi.fn(),
  } as unknown as ModuleContext;
  return { api, context };
}

function picker(result: string | null): ReturnType<typeof vi.fn> {
  const pickFolder = vi.fn(async () => result);
  Object.defineProperty(window, "seDesktop", {
    configurable: true,
    writable: true,
    value: { pickFolder },
  });
  return pickFolder;
}

afterEach(() => {
  delete (window as unknown as { seDesktop?: unknown }).seDesktop;
  vi.restoreAllMocks();
});

describe("home run-record directory selector", () => {
  it("shows the active default directory and its kind without making a change", async () => {
    const { api, context } = harness();
    render(<HomeView context={context} api={api as unknown as HomeApi} />);

    expect(await screen.findByTestId("home-runs-source-path")).toHaveTextContent(DEFAULT_PATH);
    expect(screen.getByTestId("home-runs-source-kind")).toHaveTextContent("默认运行目录");
    expect(screen.queryByTestId("home-runs-source-reset")).toBeNull();
    expect(await screen.findByText("默认记录")).toBeInTheDocument();
    expect(api.runsSource).toHaveBeenCalledTimes(1);
    expect(api.selectRunsSource).not.toHaveBeenCalled();
    expect(api.resetRunsSource).not.toHaveBeenCalled();
  });

  it("selects a project, reloads its records, restores default, and reopens a recent directory", async () => {
    const { api, context } = harness();
    let activePath = DEFAULT_PATH;
    api.runs.mockImplementation(async () => ({
      runs: activePath === DEFAULT_PATH
        ? [run("default-run", "默认记录")]
        : [run("atlas-run", "Atlas 记录")],
    }));
    api.selectRunsSource.mockImplementation(async (path: string) => {
      activePath = ATLAS_PATH;
      if (path === PROJECT || path === ATLAS_PATH) {
        return snapshot({
          currentPath: ATLAS_PATH,
          isDefault: false,
          recentPaths: [DEFAULT_PATH],
        });
      }
      activePath = path;
      return snapshot({ currentPath: path, isDefault: false, recentPaths: [DEFAULT_PATH] });
    });
    api.resetRunsSource.mockImplementation(async () => {
      activePath = DEFAULT_PATH;
      return snapshot({ recentPaths: [ATLAS_PATH] });
    });
    const pickFolder = picker(PROJECT);
    render(<HomeView context={context} api={api as unknown as HomeApi} />);

    expect(await screen.findByText("默认记录")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("home-runs-source-choose"));

    expect(await screen.findByText("Atlas 记录")).toBeInTheDocument();
    expect(screen.getByTestId("home-runs-source-path")).toHaveTextContent(ATLAS_PATH);
    expect(screen.getByTestId("home-runs-source-kind")).toHaveTextContent("已选目录");
    expect(screen.queryByText("默认记录")).toBeNull();
    expect(pickFolder).toHaveBeenCalledTimes(1);
    expect(api.selectRunsSource).toHaveBeenNthCalledWith(1, PROJECT);

    fireEvent.click(screen.getByTestId("home-runs-source-reset"));
    expect(await screen.findByText("默认记录")).toBeInTheDocument();
    expect(screen.getByTestId("home-runs-source-path")).toHaveTextContent(DEFAULT_PATH);
    expect(screen.getByTestId("home-runs-source-kind")).toHaveTextContent("默认运行目录");
    expect(screen.queryByTestId("home-runs-source-reset")).toBeNull();
    expect(api.resetRunsSource).toHaveBeenCalledTimes(1);

    const recent = screen.getByTestId("home-runs-source-recent");
    expect(recent).toHaveTextContent(ATLAS_PATH);
    fireEvent.click(recent);
    expect(await screen.findByText("Atlas 记录")).toBeInTheDocument();
    expect(screen.getByTestId("home-runs-source-path")).toHaveTextContent(ATLAS_PATH);
    expect(api.selectRunsSource).toHaveBeenNthCalledWith(2, ATLAS_PATH);
  });

  it("keeps the current records when the picker is cancelled or selecting fails", async () => {
    const { api, context } = harness();
    const pickFolder = picker(null);
    render(<HomeView context={context} api={api as unknown as HomeApi} />);
    expect(await screen.findByText("默认记录")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("home-runs-source-choose"));
    await waitFor(() => expect(pickFolder).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByTestId("home-runs-source-choose")).toBeEnabled());
    expect(api.selectRunsSource).not.toHaveBeenCalled();
    expect(screen.queryByTestId("home-runs-source-error")).toBeNull();

    pickFolder.mockResolvedValueOnce(PROJECT);
    api.selectRunsSource.mockRejectedValueOnce(new Error("这个目录没有读取权限"));
    fireEvent.click(screen.getByTestId("home-runs-source-choose"));
    expect(await screen.findByTestId("home-runs-source-error")).toHaveTextContent("这个目录没有读取权限");
    expect(screen.getByTestId("home-runs-source-path")).toHaveTextContent(DEFAULT_PATH);
    expect(screen.getByText("默认记录")).toBeInTheDocument();
    expect(screen.queryByTestId("home-runs-source-reset")).toBeNull();
  });

  it("explains an empty selected directory and offers a way back to the default", async () => {
    const { api, context } = harness();
    let activePath = DEFAULT_PATH;
    api.runs.mockImplementation(async () => ({
      runs: activePath === EMPTY_PATH ? [] : [run("default-run", "默认记录")],
    }));
    api.selectRunsSource.mockImplementation(async (path: string) => {
      activePath = path;
      return snapshot({ currentPath: EMPTY_PATH, isDefault: false, recentPaths: [DEFAULT_PATH] });
    });
    picker(EMPTY_PATH);
    render(<HomeView context={context} api={api as unknown as HomeApi} />);
    expect(await screen.findByText("默认记录")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("home-runs-source-choose"));
    const empty = await screen.findByTestId("home-runs-empty");
    expect(within(empty).getByText("这个目录里还没有运行记录")).toBeInTheDocument();
    expect(screen.queryByTestId("home-run-row")).toBeNull();
    expect(within(empty).getByRole("button", { name: "恢复默认目录" })).toBeInTheDocument();
  });
});
