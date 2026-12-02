/** 人工门裁决卡：三个动作的调用参数与按钮可用性，是这一页最不能回归的部分。 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import type { ArtifactRecord, Gate, Node, Snapshot } from "../../api/types";

const mocks = vi.hoisted(() => ({
  decideGate: vi.fn(),
  getArtifact: vi.fn(),
}));

vi.mock("../../api/client", () => ({
  api: {
    decideGate: mocks.decideGate,
    getArtifact: mocks.getArtifact,
  },
}));

const { GateCard } = await import("./gate-card");

function gate(overrides: Partial<Gate> = {}): Gate {
  return {
    id: "g1",
    node_id: "n2",
    node_key: "judge.spec",
    status: "pending",
    title: "验收门",
    description: "确认需求是否完整",
    artifact: "requirement",
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  } as Gate;
}

function snapshot(withGate: boolean): Snapshot {
  const nodes = [
    { id: "n1", node_key: "entry.start", name: "开始", type: "ENTRY_START", config: {} },
    { id: "n2", node_key: "judge.spec", name: "验收门", type: "HUMAN_GATE", config: {} },
  ] as unknown as Node[];
  return {
    run: { id: "r1" },
    nodes,
    gates: withGate ? [gate()] : [],
    artifacts: [
      { kind: "requirement", status: "active", version: 2 },
    ] as unknown as ArtifactRecord[],
  } as Snapshot;
}

function renderCard(options: { withGate?: boolean; onDecided?: () => void } = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const onDecided = options.onDecided ?? (() => {});
  render(
    <QueryClientProvider client={client}>
      <GateCard
        snapshot={snapshot(options.withGate ?? true)}
        gate={options.withGate === false ? null : gate()}
        heldCount={3}
        onDecided={onDecided}
      />
    </QueryClientProvider>,
  );
  return { client, onDecided };
}

describe("GateCard", () => {
  beforeEach(() => {
    mocks.decideGate.mockReset().mockResolvedValue({});
    mocks.getArtifact.mockReset().mockResolvedValue({ body: "现有工件正文" });
  });

  it("没有待批的门时只给一句说明", () => {
    renderCard({ withGate: false });
    expect(screen.getByText(/当前没有待审批的人工门/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "通过" })).not.toBeInTheDocument();
  });

  it("渲染门的标题、工件版本与等待计数", async () => {
    renderCard();
    expect(screen.getByText("验收门")).toBeInTheDocument();
    expect(screen.getByText("requirement.md")).toBeInTheDocument();
    expect(screen.getByText("v2")).toBeInTheDocument();
    await waitFor(() => expect(mocks.getArtifact).toHaveBeenCalledWith("r1", "requirement"));
    expect(screen.getByText(/下游 3 个节点暂停/)).toBeInTheDocument();
  });

  it("驳回按钮在填意见并选节点之前不可用", async () => {
    const user = userEvent.setup();
    renderCard();
    const reject = screen.getByRole("button", { name: "驳回" });
    expect(reject).toBeDisabled();

    await user.type(screen.getByPlaceholderText(/裁决意见/), "缺了验收标准");
    expect(reject).toBeDisabled();

    await user.selectOptions(screen.getByLabelText("驳回后重做的节点"), "entry.start");
    expect(reject).toBeEnabled();
  });

  it("点通过时调用 decideGate(approve) 并刷新", async () => {
    const user = userEvent.setup();
    const onDecided = vi.fn();
    renderCard({ onDecided });

    await user.click(screen.getByRole("button", { name: "通过" }));

    await waitFor(() => expect(mocks.decideGate).toHaveBeenCalledTimes(1));
    expect(mocks.decideGate).toHaveBeenCalledWith(
      "g1",
      "approve",
      expect.objectContaining({ decided_by: "user" }),
    );
    await waitFor(() => expect(onDecided).toHaveBeenCalledTimes(1));
  });

  it("点驳回时带上意见与被选的重做节点", async () => {
    const user = userEvent.setup();
    renderCard();

    await user.type(screen.getByPlaceholderText(/裁决意见/), "缺了验收标准");
    await user.selectOptions(screen.getByLabelText("驳回后重做的节点"), "entry.start");
    await user.click(screen.getByRole("button", { name: "驳回" }));

    await waitFor(() => expect(mocks.decideGate).toHaveBeenCalledTimes(1));
    expect(mocks.decideGate).toHaveBeenCalledWith(
      "g1",
      "reject",
      expect.objectContaining({ feedback: "缺了验收标准", target_node: "entry.start" }),
    );
  });
});
