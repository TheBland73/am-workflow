/** `pages/run/format.ts` 的纯函数：边界比正例更重要，这里只钉边界与可回退的默认值。 */

import { describe, expect, it } from "vitest";

import {
  ARTIFACT_LABELS,
  NODE_LABEL,
  SEV_LABEL,
  durationText,
  nodeTone,
  plainText,
} from "./format";

describe("plainText", () => {
  it("去掉代码围栏与行内反引号", () => {
    expect(plainText("```ts\nconst a = 1;\n```")).toBe("const a = 1;");
    expect(plainText("跑 `npm run build`")).toBe("跑 npm run build");
  });

  it("去掉标题井号、加粗星号，并把无序列表改成中点", () => {
    expect(plainText("## 标题")).toBe("标题");
    expect(plainText("这是 **重点**")).toBe("这是 重点");
    expect(plainText("- 第一项\n- 第二项")).toBe("· 第一项\n· 第二项");
  });

  it("压缩三个以上连续换行，首尾留白去掉", () => {
    expect(plainText("\n\n第一段\n\n\n\n第二段\n\n")).toBe("第一段\n\n第二段");
  });
});

describe("durationText", () => {
  it("没有开始时间就返回破折号", () => {
    expect(durationText(null, "2026-01-01T00:00:00Z")).toBe("—");
    expect(durationText(undefined, undefined)).toBe("—");
  });

  it("解析不出时间也返回破折号", () => {
    expect(durationText("not-a-date", "2026-01-01T00:00:00Z")).toBe("—");
  });

  it("按秒 / 分 / 时分 / 天时分档", () => {
    const start = "2026-01-01T00:00:00Z";
    expect(durationText(start, "2026-01-01T00:00:05Z")).toBe("5 秒");
    expect(durationText(start, "2026-01-01T00:01:05Z")).toBe("1 分");
    expect(durationText(start, "2026-01-01T01:01:05Z")).toBe("1 小时 1 分");
    expect(durationText(start, "2026-01-02T01:00:05Z")).toBe("1 天 1 小时");
  });

  it("结束早于开始时不出现负数", () => {
    expect(durationText("2026-01-01T00:00:10Z", "2026-01-01T00:00:00Z")).toBe("0 秒");
  });
});

describe("nodeTone", () => {
  it("六个已知状态各走一支", () => {
    expect(nodeTone("done")).toBe("ok");
    expect(nodeTone("running")).toBe("run");
    expect(nodeTone("waiting_human")).toBe("wait");
    expect(nodeTone("failed")).toBe("bad");
    expect(nodeTone("skipped")).toBe("stop");
    expect(nodeTone("pending")).toBe("idle");
  });

  it("未知状态落到 idle，不抛错", () => {
    expect(nodeTone("whatever")).toBe("idle");
    expect(nodeTone("")).toBe("idle");
  });
});

describe("文案表", () => {
  it("工件种类与标签一一对应", () => {
    expect(Object.keys(ARTIFACT_LABELS)).toContain("idea");
    expect(ARTIFACT_LABELS.proposal).toBe("方案");
  });

  it("节点状态与严重度都有中文名", () => {
    expect(NODE_LABEL.waiting_human).toBe("等待人工");
    expect(SEV_LABEL.blocker).toBe("阻塞");
  });
});
