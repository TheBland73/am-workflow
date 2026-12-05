/**
 * `ReviewSection` 里意见账本（.gp-issue）的 DOM 形状回归线。
 *
 * 排版塌陷的根因是「轨道数 ≠ 直接子元素数」：.gp-issue 声明了 3 条 grid 轨道
 * （34px 编号 / minmax(0,1fr) 正文 / auto 动作），旧 DOM 却有 4 个直接子元素，
 * 于是 .gp-issue-head 落进 34px 首列逐字竖排、建议跑到问题右边、按钮挤回首列。
 *
 * 这一节只做装配（段头 + 账本 + 门列表），所以断言停在账本的 DOM 形状与文案落位，
 * 不去测 CSS 实际像素——jsdom 没有布局引擎，锁住结构就锁住了那次塌陷的成因。
 */

import { within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { MeetingIssue } from "../../api/types";
import { renderWithQuery } from "../../test/mocks";
import { ReviewSection } from "./pipeline";

/* 账本本身不取数；但同页的确认点卡片内部 import 了 api.client，用共享工厂替掉，
   免得以后有人在这里加取数就直接打到真网络上。 */
vi.mock("../../api/client", async () => (await import("../../test/mocks")).apiStub());

/** 两条意见：一条带 location + suggestion + 已采纳，一条只有 location（无 suggestion）。 */
const ISSUES: MeetingIssue[] = [
  {
    id: "I1",
    location: "总体方案D2;里程碑M4验收",
    problem: "验收口径没写死，验收时各有各的理解",
    suggestion: "在方案里补一张验收清单，逐条写清判定标准",
    accepted: true,
  },
  {
    id: "I2",
    location: "frontend/src/pages/group/pipeline.tsx",
    problem: "意见账本的排版塌陷",
  },
];

type ReviewProps = Parameters<typeof ReviewSection>[0];

function makeProps(over: Partial<ReviewProps> = {}): ReviewProps {
  return {
    issues: ISSUES,
    verdict: "",
    shown: true,
    className: "gp-sec is-shown",
    label: "多方评价",
    hint: "评审开始后，这里会列出各方的意见。",
    gates: [],
    onPatch: vi.fn(async () => {}),
    onGatesDone: vi.fn(),
    onEditRoster: vi.fn(),
    onDecideGate: vi.fn(async () => {}),
    onResync: vi.fn(),
    ...over,
  };
}

function rowsOf(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(".gp-issue"));
}

describe("ReviewSection 意见账本", () => {
  it("每条 .gp-issue 恰好 3 个直接子元素：编号 / 正文 / 动作，顺序固定", () => {
    const { container } = renderWithQuery(<ReviewSection {...makeProps()} />);

    const rows = rowsOf(container);
    expect(rows).toHaveLength(2);

    for (const row of rows) {
      const kids = Array.from(row.children) as HTMLElement[];
      // 这是 .gp-issue 的 grid 轨道数必须与 DOM 子元素数一致的回归线：
      // 3 轨 ↔ 3 个子元素。少一个轨道没人用，多一个子元素就会把编号压回 34px 列竖排。
      expect(kids).toHaveLength(3);
      expect(kids.map((el) => el.className)).toEqual([
        "gp-issue-id",
        "gp-issue-body",
        "gp-issue-acts",
      ]);
    }

    // 编号必须是独立的首列元素，不能再被 .gp-issue-head 包着（那是塌陷的起点）
    expect(rows[0].firstElementChild).toHaveClass("gp-issue-id");
    expect(container.querySelector(".gp-issue-head .gp-issue-id")).toBeNull();
    expect(container.querySelector(".gp-issue-id .gp-note")).toBeNull();
  });

  it("正文按「部位 + 状态 → 问题 → 建议」竖排，动作列横排两个按钮", () => {
    const { container } = renderWithQuery(<ReviewSection {...makeProps()} />);

    const [first, second] = rowsOf(container);
    const firstBody = first.querySelector(".gp-issue-body") as HTMLElement;
    const secondBody = second.querySelector(".gp-issue-body") as HTMLElement;

    // 第 1 条：head / problem / fix 三行都在正文块里，不再和编号抢轨道
    expect(Array.from(firstBody.children).map((el) => el.className)).toEqual([
      "gp-issue-head",
      "gp-issue-problem",
      "gp-issue-fix",
    ]);
    expect(within(firstBody).getByText("总体方案D2;里程碑M4验收")).toBeInTheDocument();
    expect(within(firstBody).getByText("已采纳")).toBeInTheDocument();
    expect(within(firstBody).getByText("验收口径没写死，验收时各有各的理解")).toBeInTheDocument();
    expect(within(firstBody).getByText("建议：在方案里补一张验收清单，逐条写清判定标准")).toBeInTheDocument();

    // 第 2 条没有 suggestion：正文块只有 head + problem 两行，不渲染空的建议行
    expect(Array.from(secondBody.children).map((el) => el.className)).toEqual([
      "gp-issue-head",
      "gp-issue-problem",
    ]);
    expect(within(secondBody).queryByText(/^建议：/)).toBeNull();

    // 动作列是第 3 个子元素，两个按钮并在里面，文案不变
    expect(first.lastElementChild).toHaveClass("gp-issue-acts");
    expect(within(first.lastElementChild as HTMLElement).getAllByRole("button")).toHaveLength(2);
  });

  it("采纳 / 驳回仍按 accepted 布尔回调，交互语义不变", async () => {
    const user = userEvent.setup();
    const onPatch = vi.fn(async () => {});
    const { container } = renderWithQuery(<ReviewSection {...makeProps({ onPatch })} />);

    const first = rowsOf(container)[0];
    const acts = first.lastElementChild as HTMLElement;

    await user.click(within(acts).getByRole("button", { name: "采纳" }));
    expect(onPatch).toHaveBeenCalledWith(ISSUES[0], true);

    await user.click(within(acts).getByRole("button", { name: "驳回" }));
    expect(onPatch).toHaveBeenLastCalledWith(ISSUES[0], false);

    // accepted === false 才出现「已驳回」：第二条未表态，两个状态 Chip 都不该出现
    expect(within(first).getByText("已采纳")).toBeInTheDocument();
    expect(within(first).queryByText("已驳回")).toBeNull();

    const second = rowsOf(container)[1];
    expect(within(second).queryByText("已采纳")).toBeNull();
    expect(within(second).queryByText("已驳回")).toBeNull();
  });
});
