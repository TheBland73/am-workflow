/**
 * `DiscussionSection` 的最小集：空态、有数据、顺序、停机、折叠。
 *
 * 这一节只做装配（段标题 / 组员与未决点派生 / 讨论室与监视盘 / 停机条与门列表），
 * 所以断言也停在「谁被渲染出来、派生数字对不对、回调接到哪个 prop」，不测 ChatStream
 * 的气泡细节，也不测确认点卡片的提交逻辑（那是 gates.tsx / checkpoint-card 的事）。
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { Gate, GroupDetail, GroupTurn } from "../../api/types";
import type { DecisionPoint, MeetingDetail, Participant } from "../../api/types/meeting";
import { renderWithQuery } from "../../test/mocks";
import { DiscussionSection } from "./discussion";

/* 讨论段本身不取数；但确认点卡片内部 import 了 api.client，用共享工厂替掉，
   免得以后有人在这里加取数就直接打到真网络上。 */
vi.mock("../../api/client", async () => (await import("../../test/mocks")).apiStub());

function makeParticipant(over: Partial<Participant> = {}): Participant {
  return {
    id: 1,
    meeting_id: 11,
    role_key: "pm",
    display_name: "产品经理",
    mode: "expert",
    system_prompt: "",
    model_id: null,
    source: "template",
    expertise: [],
    status: "active",
    position: 0,
    ...over,
  };
}

function makePoint(over: Partial<DecisionPoint> = {}): DecisionPoint {
  return {
    id: 1,
    meeting_id: 11,
    index: 1,
    title: "要不要上多端",
    question: "",
    options: [],
    raised_by: null,
    status: "open",
    conclusion: null,
    rationale: null,
    exchange_summary: null,
    stances: {},
    origin_round: 1,
    closed_round: null,
    superseded_by: null,
    ...over,
  };
}

function makeMeeting(over: Partial<MeetingDetail> = {}): MeetingDetail {
  return {
    meeting: {
      id: 11,
      run_id: "run-1",
      node_id: 5,
      node_key: "discuss",
      protocol: "discussion",
      status: "running",
      phase: "positions",
      round: 1,
    },
    participants: [
      makeParticipant(),
      // 退出的组员不该出现在「N 位组员」和监视盘名单里
      makeParticipant({ id: 2, display_name: "已退出", status: "removed" }),
    ],
    decision_points: [
      makePoint(),
      makePoint({ id: 2, index: 2, title: "已关闭的议题", status: "closed", closed_round: 1 }),
      makePoint({
        id: 3,
        index: 3,
        title: "被取代的议题",
        status: "superseded",
        superseded_by: 2,
      }),
    ],
    checkpoints: [],
    turn_count: 2,
    node_status: "running",
    issues: [],
    ...over,
  };
}

function makeDetail(meeting: MeetingDetail | null, over: Partial<GroupDetail> = {}): GroupDetail {
  return {
    run: {
      id: "run-1",
      idea: "做一个记账 App",
      status: "running",
      phase: "discuss",
      template_key: "standard",
      created_at: "2026-02-01T09:00:00Z",
      finished_at: null,
      budget_tokens: 1_000_000,
      spent_tokens: 120_000,
      plan_id: null,
    },
    stage: "discuss",
    stages: [],
    meeting,
    meetings: [],
    convergence: {
      protocol: "discussion",
      round: 1,
      max_rounds: 3,
      closed: false,
      total: 3,
      agreed: 1,
      open: 1,
      deferred: 1,
      ratio: 0.33,
      stances: { agree: 1, reserve: 0, oppose: 0 },
      converged: false,
    },
    gates: [],
    artifacts: [],
    requirement: { content: null },
    materials: [],
    events: [],
    ...over,
  };
}

function makeTurn(over: Partial<GroupTurn> = {}): GroupTurn {
  return {
    id: 1,
    seq: 1,
    round: 1,
    phase: "positions",
    kind: "position",
    speaker: "产品经理",
    content: "先对齐目标",
    structured: {},
    reply_to: null,
    created_at: "2026-02-01T09:05:00Z",
    tokens_in: 120,
    tokens_out: 60,
    cached_tokens: 0,
    ...over,
  };
}

function makeGate(over: Partial<Gate> = {}): Gate {
  return {
    id: 7,
    node_id: 5,
    node_key: "discuss.clarify",
    status: "open",
    feedback: null,
    decided_by: null,
    decided_at: null,
    title: "澄清目标用户",
    description: null,
    artifact: null,
    kind: "clarify",
    meeting_id: 11,
    payload: { questions: ["目标用户是谁？"] },
    decision: {},
    reject_target: null,
    ...over,
  };
}

type DiscussionProps = Parameters<typeof DiscussionSection>[0];

/** labelOf 由页面层注入：这里给个只认 discuss 的假实现，顺带证明标题不是写死的。 */
function labelOf(key: string): string {
  return ({ discuss: "讨论" } as Record<string, string>)[key] ?? key;
}

function makeProps(over: Partial<DiscussionProps> = {}): DiscussionProps {
  return {
    detail: makeDetail(makeMeeting()),
    turns: [
      makeTurn(),
      makeTurn({
        id: 2,
        seq: 2,
        round: 2,
        phase: "proposal",
        kind: "proposal",
        speaker: "架构师",
        content: "给出两版方案",
      }),
    ],
    live: true,
    halted: false,
    busy: false,
    gates: [],
    shown: true,
    className: "gp-sec is-shown",
    labelOf,
    onIntervene: vi.fn(async () => {}),
    onContinue: vi.fn(),
    onSelectStage: vi.fn(),
    onGatesDone: vi.fn(),
    onEditRoster: vi.fn(),
    onDecideGate: vi.fn(async () => {}),
    ...over,
  };
}

describe("DiscussionSection", () => {
  it("还没开会：说明文案出现两次（段头摘要 + 空态块），不渲染讨论室与门列表", () => {
    const { container } = renderWithQuery(
      <DiscussionSection {...makeProps({ detail: makeDetail(null), turns: [] })} />,
    );

    const section = container.querySelector("#gp-sec-discuss");
    expect(section).not.toBeNull();
    expect(section).not.toHaveAttribute("hidden");
    // 段标题来自 labelOf 注入，不是组件里写死的中文
    expect(screen.getByText("讨论")).toBeInTheDocument();
    expect(screen.getAllByText("组会还没开场")).toHaveLength(2);
    expect(
      screen.getByText("想法提交后，主持人会召集组员开会；这段会变成逐条发言的讨论室。"),
    ).toBeInTheDocument();
    expect(screen.queryByText("讨论室")).toBeNull();
    // 没有门时 GateList 自己返回 null，不该留一个空壳容器
    expect(container.querySelector(".gp-gates")).toBeNull();
  });

  it("有会时：组员数与未决点从 detail 派生，讨论室与监视盘同时在场", () => {
    const { container } = renderWithQuery(<DiscussionSection {...makeProps()} />);

    // 3 个议点里 closed / superseded 两个不算未决；removed 的组员不计入人数
    expect(screen.getByText("1 位组员 · 2 条发言 · 1 个未决点")).toBeInTheDocument();
    expect(screen.getByText("第 1 轮 · 上限 3 轮")).toBeInTheDocument();

    const stream = container.querySelector(".gcs") as HTMLElement;
    expect(within(stream).getByText("讨论室")).toBeInTheDocument();
    expect(within(stream).getByText("产品经理")).toBeInTheDocument();
    expect(within(stream).getByText("架构师")).toBeInTheDocument();
    expect(within(stream).getByText("先对齐目标")).toBeInTheDocument();
    // 轮次换了就插分割线，并带上阶段人话
    expect(within(stream).getByText("第 1 轮 · 立场")).toBeInTheDocument();
    expect(within(stream).getByText("第 2 轮 · 方案")).toBeInTheDocument();

    const monitor = screen.getByLabelText("组会监视盘");
    expect(within(monitor).getByText(/个议题已收敛/)).toHaveTextContent("1 / 3 个议题已收敛");
    expect(within(monitor).getByText("未决议题 · 1")).toBeInTheDocument();
    expect(within(monitor).queryByText("已退出")).toBeNull();
  });

  it("发言顺序照传入数组走，不替后端重排（乱序进来就乱序显示）", () => {
    const turns = [
      makeTurn({ id: 9, seq: 9, round: 3, phase: "exchange", speaker: "末位", content: "第三条发言" }),
      makeTurn({ id: 1, seq: 1, round: 1, phase: "positions", speaker: "首位", content: "第一条发言" }),
    ];
    const { container } = renderWithQuery(
      <DiscussionSection {...makeProps({ turns })} />,
    );

    // 只看发言区：房间头里的「第 1 轮 · 上限 3 轮」会把 indexOf 带偏
    const scroll = container.querySelector(".gcs-scroll") as HTMLElement;
    const text = scroll.textContent ?? "";
    expect(text.indexOf("第三条发言")).toBeLessThan(text.indexOf("第一条发言"));
    expect(text.indexOf("第 3 轮")).toBeLessThan(text.indexOf("第 1 轮"));
  });

  it("停在确认点：停机条、作答卡与锁住的输入条一起出现，去处理切到讨论段", async () => {
    const user = userEvent.setup();
    const onSelectStage = vi.fn();
    renderWithQuery(
      <DiscussionSection
        {...makeProps({ halted: true, gates: [makeGate()], onSelectStage })}
      />,
    );

    expect(screen.getByText(/组会停在「澄清目标用户」这个确认点上/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "去处理" }));
    expect(onSelectStage).toHaveBeenCalledWith("discuss");

    // clarify 归属讨论段，所以卡片出现在这里而不是别的段
    expect(screen.getByText("确认点")).toBeInTheDocument();
    expect(
      screen.getByText("要你做的事：回答 1 个澄清问题（答不出的留空，按假设继续）"),
    ).toBeInTheDocument();

    // 挂了确认点就不能再假装能插话：输入条锁住、继续按钮禁用
    expect(
      screen.getByPlaceholderText("先处理上面的确认点；插话会在恢复后生效。"),
    ).toBeDisabled();
    expect(screen.getByText("处理完确认点后这里自动解锁")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "让主持人继续" })).toBeDisabled();
  });

  it("shown=false 只加 hidden，不卸载（插话草稿与滚动位置要留着）", () => {
    const { container } = renderWithQuery(
      <DiscussionSection {...makeProps({ shown: false })} />,
    );

    const section = container.querySelector("#gp-sec-discuss") as HTMLElement;
    expect(section).toHaveClass("gp-sec", "is-shown");
    expect(section).toHaveAttribute("hidden");
    // 关键：DOM 还在，else 切回来就得重新拉一遍会、草稿也丢了
    expect(container.querySelector("#gp-sec-discuss .gcs")).not.toBeNull();
    expect(screen.getByText("讨论室")).toBeInTheDocument();
  });
});
