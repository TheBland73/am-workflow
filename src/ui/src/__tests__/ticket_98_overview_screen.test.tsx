import * as fs from "node:fs";
import * as path from "node:path";
import { fileURLToPath } from "node:url";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { projectState, type RunSnapshot } from "../core/run";
import { projectRunOverview } from "../modules/run-overview";
import { RunOverviewScreen } from "../modules/run-overview/RunOverviewView";

const overviewCss = fs.readFileSync(
  path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../modules/run-overview/overview.css"),
  "utf8",
);

const RUN = "20261222T120000000000Z-fixture01";
const GOAL = "把一份需要多人协作的长篇产品规划，变成可追踪、可验证、可回到证据的交付过程";
const richState = {
  run_id: RUN, seq: 42, status: "needs_human",
  tasks: [
    { id: "P-DISCUSSION", status: "DONE" }, { id: "T-1", status: "RUNNING" },
    { id: "T-2", status: "NEEDS_HUMAN" }, { id: "T-3", status: "MIGRATING" },
  ],
  tickets: [
    { id: "TCK-1", task_id: "T-1", status: "RUNNING" }, { id: "TCK-2", task_id: "T-2", status: "NEEDS_HUMAN" },
    { id: "TCK-3", task_id: "T-1", status: "DONE" }, { id: "TCK-4", task_id: "T-2", status: "LOST" },
  ],
  running: ["TCK-1", "TCK-5"], queue: ["T-4"], quarantine: ["T-2"],
  evaluation: { status: "waiting_human", current_round: 2, revisions_used: 1, max_revisions: 3 },
};
const ready = (value: Record<string, unknown> = {}) => ({ status: "ready", data: null, raw: null, source: null, error: null, ...value });

function projected(mode: "rich" | "degraded" = "rich", projectName = "Atlas / 交付工作台") {
  const rawState = mode === "rich" ? richState : { run_id: RUN };
  const state = projectState(rawState);
  const snapshot = {
    runId: RUN, generation: 1, visible: true, phase: mode === "rich" ? "ready" : "partial",
    summary: ready({ data: { runId: RUN, projectName, createdAt: "2026-12-22T08:00:00Z", updatedAt: "2026-12-22T10:20:00Z", sealed: false } }),
    state: ready({ data: state, raw: rawState }),
    graph: ready({ status: mode === "rich" ? "ready" : "missing" }),
    layout: ready(), acceptance: ready({ acceptanceId: null, record: null, warnings: [] }),
    events: ready({ status: mode === "rich" ? "ready" : "missing", confirmed: [
      { seq: 41, raw: { event: "ticket_finished", ticket_id: "TCK-3", ts: "2026-12-22T10:10:00Z" } },
      { seq: 43, raw: { event: "human_accept", ts: "2026-12-22T10:20:00Z" } },
    ], parseErrorCount: 0 }),
    evaluation: ready({ status: mode === "rich" ? "ready" : "missing", goal: { idea: GOAL }, warnings: [] }),
    capabilities: ready({ capabilities: { flags: {} } }),
  } as unknown as RunSnapshot;
  const manifest = { idea: GOAL, evaluation: { max_revisions: 3 } };
  return projectRunOverview(snapshot, mode === "rich" ? manifest : null);
}

describe("#98 evidence-first run overview", () => {
  it("does not publish a health conclusion while the first durable slices are loading", () => {
    render(<RunOverviewScreen overview={projected()} loading />);
    expect(screen.getByRole("status")).toHaveTextContent("正在读取运行概览");
    expect(screen.queryByRole("heading", { name: GOAL })).toBeNull();
    expect(screen.queryByRole("button", { name: /运行健康轨道/ })).toBeNull();
  });

  it("ends after the evidence sections without a read-only footer", () => {
    const { container } = render(<RunOverviewScreen overview={projected()} goal={GOAL} />);
    expect(container.querySelector(".ov-footer")).toBeNull();
    expect(screen.queryByText("READ-ONLY RUN VIEW")).not.toBeInTheDocument();
    expect(screen.queryByText("持久数据投影 · 无写入口")).not.toBeInTheDocument();
  });

  it("shows the goal, authoritative status, five declared stages and raw evidence on demand", () => {
    render(<RunOverviewScreen overview={projected()} goal={GOAL} />);
    expect(screen.getByRole("heading", { level: 1, name: GOAL })).toBeInTheDocument();
    expect(screen.getByText("Atlas / 交付工作台")).toBeInTheDocument();
    expect(screen.getByText("等待人工处理", { selector: "strong" })).toBeInTheDocument();
    const hero = screen.getByRole("heading", { level: 1, name: GOAL }).closest(".ov-hero")!;
    expect(hero).not.toHaveTextContent("来自权威状态");
    expect(hero).not.toHaveTextContent("运行状态");
    expect(document.querySelector(".ov-hero__status small")).toBeNull();
    expect(screen.getByRole("status", { name: "运行关注信号" })).toHaveTextContent("有事项需要关注");
    expect(screen.getByRole("status", { name: "运行关注信号" })).toHaveTextContent("T-2 NEEDS_HUMAN");
    const rail = screen.getByRole("heading", { name: "运行健康轨道" }).closest("section")!;
    const stages = within(rail).getAllByRole("button");
    expect(stages.map((node) => node.querySelector("strong")?.textContent)).toEqual(["讨论收敛", "任务规划", "执行与验证", "评价", "验收与封存"]);
    for (const stage of stages) expect(stage).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(stages[3]!);
    expect(stages[3]).toHaveAttribute("aria-pressed", "true");
    const evidence = screen.getByRole("region", { name: "评价依据" });
    expect(evidence).toHaveAttribute("id", "stage-evaluate");
    expect(evidence).toHaveTextContent("waiting_human");
    expect(evidence).toHaveTextContent("当前轮次 2");
    expect(evidence).toHaveTextContent("evaluation slice");
    expect(evidence).toHaveTextContent("当前轮次 2");
    fireEvent.click(stages[1]!);
    expect(screen.getByRole("region", { name: "任务规划依据" })).toHaveTextContent("匹配任务：无");
  });

  it("does not repeat a goal-derived project label above the full goal", () => {
    const { container } = render(<RunOverviewScreen overview={projected("rich", GOAL.slice(0, 24))} goal={GOAL} />);
    expect(container.querySelector(".ov-hero__eyebrow")).toBeNull();
    expect(screen.queryByText("RUN OVERVIEW")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: GOAL })).toBeInTheDocument();
    expect(screen.getAllByText(GOAL)).toHaveLength(1);
  });

  it("keeps the non-authoritative source warning and removes it once status is authoritative", () => {
    const base = projected();
    const unverified = {
      ...base,
      header: {
        ...base.header,
        status: { known: false, raw: "running", source: "summary" as const, text: "状态不可用（摘要：运行中）" },
      },
    };
    const { rerender } = render(<RunOverviewScreen overview={unverified} goal={GOAL} />);
    expect(document.querySelector(".ov-hero__status")).toHaveTextContent("来源：摘要（非权威）");
    expect(document.querySelector(".ov-hero__status")).toHaveAttribute("data-known", "false");

    rerender(<RunOverviewScreen overview={projected()} goal={GOAL} />);
    expect(document.querySelector(".ov-hero__status")).not.toHaveTextContent("来源：摘要（非权威）");
    expect(document.querySelector(".ov-hero__status small")).toBeNull();
  });

  it("keeps unknown tally labels raw and distinguishes durable counts from cumulative ticket attempts", () => {
    render(<RunOverviewScreen overview={projected()} goal={GOAL} />);
    const tasks = screen.getByRole("heading", { name: "任务" }).closest("article")!;
    const tickets = screen.getByRole("heading", { name: "票" }).closest("article")!;
    expect(tasks).toHaveTextContent("未识别状态 · 保留原文");
    expect(tasks).toHaveTextContent("MIGRATING");
    expect(tasks).toHaveTextContent("× 1");
    expect(tickets).toHaveTextContent("LOST");
    const queue = screen.getByRole("heading", { name: "执行队列" }).closest("article")!;
    expect(within(queue).getByText("运行中").closest("div")).toHaveTextContent("2");
    expect(within(queue).getByText("排队中").closest("div")).toHaveTextContent("1");
    expect(within(queue).getByText("隔离中").closest("div")).toHaveTextContent("1");
    expect(screen.getByRole("heading", { name: "正在执行" }).closest("article")).toHaveTextContent("TCK-1");
    const focus = screen.getByRole("heading", { name: "待处理与异常" }).closest("article")!;
    expect(focus).toHaveTextContent("T-2");
    expect(focus).toHaveTextContent("NEEDS_HUMAN");
    const notes = screen.getByRole("heading", { name: "数据边界与投影提示" }).closest("section")!;
    expect(notes).toHaveTextContent("状态投影提示");
    expect(notes).toHaveTextContent("MIGRATING");
    expect(notes).toHaveTextContent("LOST");
  });

  it("aligns recent activity to the durable cutoff and reports absent evidence without inventing progress", () => {
    const { rerender } = render(<RunOverviewScreen overview={projected()} goal={GOAL} />);
    const recent = screen.getByRole("heading", { name: "最近事件" }).closest("article")!;
    expect(recent).toHaveTextContent("对齐至 #42");
    expect(recent).toHaveTextContent("票结束");
    expect(recent).not.toHaveTextContent("工单");
    expect(recent).toHaveTextContent("ticket_id=TCK-3");
    expect(recent).not.toHaveTextContent("人工接受");
    expect(recent).toHaveTextContent("只显示 seq ≤ 42 的最近 1 条已确认事件");

    rerender(<RunOverviewScreen overview={projected("degraded")} goal={GOAL} />);
    expect(screen.getByRole("status", { name: "运行关注信号" })).toHaveTextContent("状态尚未完整对齐");
    const degradedStages = screen.getAllByRole("button").filter((node) => node.classList.contains("ov-stage"));
    expect(degradedStages).toHaveLength(5);
    expect(degradedStages.every((node) => node.getAttribute("data-tone") === "unknown")).toBe(true);
    expect(degradedStages[0]).toHaveTextContent("任务数据不可用");
    expect(screen.getByRole("heading", { name: "最近事件" }).closest("article")).toHaveTextContent("事件流暂不可用");
    const notes = screen.getByRole("heading", { name: "数据边界与投影提示" }).closest("section")!;
    expect(notes).toHaveTextContent("state.json");
    expect(notes).toHaveTextContent("缺失");
    expect(notes).toHaveTextContent("无法确认评价配置");
    expect(screen.queryByText("已验收封存")).toBeNull();
  });

  it("keeps the full long title in a keyboard-focusable, height-bounded scroll viewport", () => {
    const title = `# 教务管理系统设计规格说明书\n\n${"需求原文必须完整保留，页面只限制标题视口高度。".repeat(260)}`;
    const base = projected();
    const overview = { ...base, header: { ...base.header, title, titleSource: "manifest" as const } };
    render(<RunOverviewScreen overview={overview} goal={title} />);

    const heading = screen.getByRole("heading", { level: 1 });
    expect(heading.textContent).toBe(title);
    expect(heading).toHaveAttribute("title", title);
    expect(heading).toHaveAttribute("tabindex", "0");

    const heroTitleRule = overviewCss.match(/\.ov-hero h1\s*\{([^}]*)\}/)?.[1] ?? "";
    expect(heroTitleRule).toMatch(/max-height:\s*clamp\(7\.5rem, 24vh, 15rem\)/);
    expect(heroTitleRule).toMatch(/overflow-y:\s*auto/);
    expect(heroTitleRule).toMatch(/overscroll-behavior:\s*contain/);
  });
});
