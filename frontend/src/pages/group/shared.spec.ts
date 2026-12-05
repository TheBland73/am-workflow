import { describe, expect, it, vi } from "vitest";

import {
  buildStageRows,
  budgetLabel,
  bytesLabel,
  collectOpenGates,
  downloadMarkdown,
  errorText,
  foldStages,
  gateCardKind,
  gateKind,
  gateSection,
  gateVerb,
  handoffState,
  isGateConflict,
  resolveCurrentStage,
  resolveShownKey,
  runFlags,
  sectionClass,
  statusLabel,
  waitingBadge,
} from "./shared";
import type { Gate, GroupDetail, GroupStage } from "../../api/types";

type Row = { key: string; label: string; state: "pending" | "active" | "done" | "blocked" };

function stage(key: string, state: StageStage, label = ""): GroupStage {
  return { key, label, state } as unknown as GroupStage;
}

type StageStage = "pending" | "active" | "done" | "blocked";

function gate(over: Partial<Gate> & { id: number }): Gate {
  return { status: "open", kind: "", node_key: "", ...over } as unknown as Gate;
}

describe("尺寸与状态格式", () => {
  it("bytesLabel 按 1024 进位，百位以上取整、以下留一位", () => {
    expect(bytesLabel(0)).toBe("0 B");
    expect(bytesLabel(512)).toBe("512 B");
    expect(bytesLabel(1024)).toBe("1.0 KB");
    expect(bytesLabel(1536)).toBe("1.5 KB");
    expect(bytesLabel(1024 * 100)).toBe("100 KB");
    expect(bytesLabel(1024 * 1024)).toBe("1.0 MB");
    expect(bytesLabel(5 * 1024 * 1024 * 1024)).toBe("5.0 GB");
    // 超过 GB 就停在 GB，不再进位
    expect(bytesLabel(2048 * 1024 * 1024 * 1024)).toBe("2048 GB");
  });

  it("runFlags 的两个派生位互不替代", () => {
    expect(runFlags("running")).toEqual({ live: true, halted: false });
    expect(runFlags("waiting_human")).toEqual({ live: true, halted: true });
    expect(runFlags("waiting_rework")).toEqual({ live: false, halted: true });
    expect(runFlags("finished")).toEqual({ live: false, halted: false });
    expect(runFlags("")).toEqual({ live: false, halted: false });
  });

  it("statusLabel 认不出时把原值摊出来", () => {
    expect(statusLabel("waiting_rework")).toBe("等返工");
    expect(statusLabel("paused")).toBe("paused");
  });

  it("budgetLabel 对超支与未记额度都说人话", () => {
    expect(budgetLabel(0, 0)).toBe("—（这条运行没记额度）");
    expect(budgetLabel(1200, 10000)).toBe("1k / 10k");
    expect(budgetLabel(12000, 10000)).toBe("12k / 10k（超 2k）");
  });

  it("errorText 吃 Error 也吃字符串", () => {
    expect(errorText(new Error("炸了"))).toBe("炸了");
    expect(errorText("裸字符串")).toBe("裸字符串");
  });
});

describe("阶段折叠", () => {
  it("confirm 并进需求规格，状态只往更靠后那头合", () => {
    const rows = foldStages([
      stage("idea", "done"),
      stage("requirement", "active"),
      stage("confirm", "blocked"),
    ]);
    expect(rows).toEqual([
      { key: "idea", label: "想法", state: "done" },
      { key: "requirement", label: "需求规格", state: "blocked" },
    ]);
  });

  it("没有需求规格段时 confirm 自成一行的兜底标签", () => {
    const rows = foldStages([stage("confirm", "active")]);
    expect(rows).toEqual([{ key: "confirm", label: "需求确认", state: "active" }]);
  });

  it("后端新加的段原样出现，label 缺省用 key", () => {
    const rows = foldStages([stage("custom_stage", "pending"), stage("design", "active", "设计")]);
    expect(rows.map((row) => row.label)).toEqual(["custom_stage", "设计"]);
  });

  it("空 stages 退成五段空壳", () => {
    const rows = buildStageRows([]);
    expect(rows.map((row) => row.key)).toEqual(["idea", "discuss", "proposal", "review", "requirement"]);
    expect(rows.every((row) => row.state === "pending")).toBe(true);
  });

  it("resolveShownKey 听用户，用户没点就跟着引擎走", () => {
    const rows: Row[] = [
      { key: "idea", label: "", state: "done" },
      { key: "discuss", label: "", state: "active" },
    ];
    expect(resolveShownKey("idea", rows, "discuss")).toBe("idea");
    // 点过的段在行里不存在时回落到引擎段
    expect(resolveShownKey("gone", rows, "discuss")).toBe("discuss");
    expect(resolveShownKey("", rows, "gone")).toBe("idea");
  });

  it("resolveCurrentStage 跑完摊最后一段、confirm 按已有产出回退", () => {
    const rows: Row[] = [
      { key: "proposal", label: "", state: "done" },
      { key: "requirement", label: "", state: "done" },
    ];
    expect(resolveCurrentStage("done", rows, "x", "y")).toBe("requirement");
    expect(resolveCurrentStage("done", [], "x", "")).toBe("requirement");
    expect(resolveCurrentStage("confirm", rows, "", "req")).toBe("requirement");
    expect(resolveCurrentStage("confirm", rows, "prop", "")).toBe("review");
    expect(resolveCurrentStage("confirm", rows, "", "")).toBe("discuss");
    expect(resolveCurrentStage(undefined, rows, "", "")).toBe("idea");
    expect(resolveCurrentStage("design", rows, "", "")).toBe("design");
  });

  it("sectionClass 只给当前段加 is-shown", () => {
    expect(sectionClass("idea", "idea")).toBe("gp-sec is-shown");
    expect(sectionClass("idea", "discuss")).toBe("gp-sec");
  });
});

describe("确认点归属与文案", () => {
  it("collectOpenGates 只留 open 的，会议侧覆盖工件型，按 id 排序", () => {
    const detail = {
      gates: [gate({ id: 3 }), gate({ id: 1, status: "decided" })],
      meeting: { checkpoints: [gate({ id: 3, kind: "proposal" }), gate({ id: 2 })] },
    } as unknown as GroupDetail;
    const merged = collectOpenGates(detail);
    expect(merged.map((row) => row.id)).toEqual([2, 3]);
    // 会议侧带的 kind 盖上来了，gates 里的字段还在
    expect(merged.find((row) => row.id === 3)?.kind).toBe("proposal");
    expect(merged.find((row) => row.id === 3)?.status).toBe("open");
  });

  it("collectOpenGates 对空详情返回空数组", () => {
    expect(collectOpenGates(null)).toEqual([]);
  });

  it("gateKind 统一小写，gateVerb 认不出时给通用动词", () => {
    expect(gateKind(gate({ id: 1, kind: "Proposal" }))).toBe("proposal");
    expect(gateKind(null)).toBe("");
    expect(gateVerb(gate({ id: 1, kind: "consensus" }))).toBe("从共识选项里挑一个");
    expect(gateVerb(gate({ id: 1, kind: "unknown" }))).toBe("处理确认点");
    expect(gateVerb(null)).toBe("处理确认点");
  });

  it("waitingBadge 说清在等什么、多于一项时报数量", () => {
    expect(waitingBadge([])).toBe("等你处理");
    expect(waitingBadge([gate({ id: 1, kind: "requirement" })])).toBe("等你通过需求规格");
    expect(waitingBadge([gate({ id: 1, kind: "roster" }), gate({ id: 2 })])).toBe("等你确认参会名单等 2 项");
  });

  it("gateSection 先看 kind 再看节点名", () => {
    expect(gateSection(gate({ id: 1, kind: "clarify" }))).toBe("discuss");
    expect(gateSection(gate({ id: 1, kind: "review" }))).toBe("review");
    expect(gateSection(gate({ id: 1, kind: "confirm" }))).toBe("requirement");
    expect(gateSection(gate({ id: 1, node_key: "meeting_review" }))).toBe("discuss");
    expect(gateSection(gate({ id: 1, node_key: "proposal_gate" }))).toBe("proposal");
    expect(gateSection(gate({ id: 1, node_key: "requirement_gate" }))).toBe("requirement");
    expect(gateSection(gate({ id: 1, node_key: "whatever" }))).toBe("proposal");
  });
});

describe("门卡分流与冲突判定", () => {
  it("gateCardKind 先用 kind，历史门靠节点类型/MEETING 关系兜底成升级卡", () => {
    expect(gateCardKind(gate({ id: 1, kind: "Clarify" }))).toBe("clarify");
    // 修复后失败转人工的门带 kind="escalation"；历史门 kind 为空，靠 node_type 兜底
    expect(gateCardKind(gate({ id: 1, kind: "", node_type: "MEETING" }))).toBe("escalation");
    expect(gateCardKind({ id: 1, kind: null, node_type: "meeting" } as unknown as Gate)).toBe("escalation");
    expect(gateCardKind(gate({ id: 1, kind: "", node_type: "MEETING", meeting_id: 7 }))).toBe("escalation");
    // 工件型门：node_type 不是 MEETING 也没有会议归属，就还是通过/驳回卡
    expect(gateCardKind(gate({ id: 1, kind: "", node_type: "HUMAN_GATE" }))).toBe("");
    expect(gateCardKind(gate({ id: 1, kind: "" }))).toBe("");
    expect(gateCardKind(null)).toBe("");
  });

  it("isGateConflict 只认 409（后端把「门已处理」改成 409）", () => {
    expect(isGateConflict({ status: 409 })).toBe(true);
    expect(isGateConflict({ status: 404 })).toBe(false);
    expect(isGateConflict(new Error("门已处理"))).toBe(false);
    expect(isGateConflict("409")).toBe(false);
    expect(isGateConflict(null)).toBe(false);
    expect(isGateConflict(undefined)).toBe(false);
  });

  it("runFlags 在等人时仍然 live，只是 halted 置位", () => {
    expect(runFlags("waiting_human")).toEqual({ live: true, halted: true });
  });
});

describe("交接与下载", () => {
  it("handoffState 认 plan_id，也认 taskgraph 段已完成", () => {
    const withPlan = { run: { plan_id: "p1" }, stages: [] } as unknown as GroupDetail;
    expect(handoffState(withPlan)).toEqual({ planId: "p1", canHandoff: true });
    const withStage = {
      run: { plan_id: "" },
      stages: [stage("taskgraph", "done")],
    } as unknown as GroupDetail;
    expect(handoffState(withStage)).toEqual({ planId: "", canHandoff: true });
    expect(handoffState(null)).toEqual({ planId: "", canHandoff: false });
  });

  it("downloadMarkdown 对空正文不动作，有正文时落 link 并回收 URL", () => {
    const createObjectURL = vi.fn(() => "blob:fake");
    const revokeObjectURL = vi.fn();
    vi.stubGlobal("URL", { ...URL, createObjectURL, revokeObjectURL });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

    // 空正文直接 return：不建 blob、不点
    downloadMarkdown("a.md", "");
    expect(createObjectURL).not.toHaveBeenCalled();
    expect(click).not.toHaveBeenCalled();

    downloadMarkdown("a.md", "# 标题");
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(click).toHaveBeenCalledTimes(1);
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:fake");

    click.mockRestore();
    vi.unstubAllGlobals();
  });
});
