import type { GroupStage } from "../../api/types";
import { Icon } from "./icons";
import "./group.css";

/**
 * 五段流水线条：想法 → 讨论 → 建设方案 → 多方评价 → 需求规格。
 *
 * 后端 `stages` 是六段（多一个 `confirm` 需求确认），前端把 `confirm` 折叠进
 * 「需求规格」这一段——确认只是需求规格的门，不是独立产出，段落数对不上会让
 * 用户以为漏了一段。
 */

export type StageBarKey = "idea" | "discuss" | "proposal" | "review" | "requirement";
export type StageBarState = "pending" | "active" | "done" | "blocked";

export type StageBarItem = {
  key: StageBarKey;
  label: string;
  state: StageBarState;
};

const ORDER: Array<{ key: StageBarKey; label: string }> = [
  { key: "idea", label: "想法" },
  { key: "discuss", label: "讨论" },
  { key: "proposal", label: "建设方案" },
  { key: "review", label: "多方评价" },
  { key: "requirement", label: "需求规格" },
];

const DEFAULT_LABEL: Record<StageBarKey, string> = {
  idea: "想法",
  discuss: "讨论",
  proposal: "建设方案",
  review: "多方评价",
  requirement: "需求规格",
};

/** 六段 → 五段：需求规格吸收需求确认；状态取最坏的那个（blocked > done > active > pending）。 */
export function stageBarItems(stages: GroupStage[]): StageBarItem[] {
  return ORDER.map(({ key }) => {
    const own = stages.find((stage) => stage.key === key);
    const extra = key === "requirement" ? stages.find((stage) => stage.key === "confirm") : null;
    const states = [own?.state, extra?.state].filter(Boolean) as StageBarState[];
    const state: StageBarState = states.includes("blocked")
      ? "blocked"
      : states.includes("done")
        ? "done"
        : states.includes("active")
          ? "active"
          : "pending";
    // 标签用前端这套：后端把讨论段叫「多体讨论」，读起来像黑话
    return { key, label: DEFAULT_LABEL[key], state };
  });
}

export type GroupStageBarProps = {
  stages: GroupStage[];
  /** 当前所在段；`confirm` 归并到 `requirement`。 */
  activeKey?: string | null;
  onJump: (key: StageBarKey) => void;
};

export function GroupStageBar({ stages, activeKey, onJump }: GroupStageBarProps) {
  const items = stageBarItems(stages);
  const current = activeKey === "confirm" ? "requirement" : activeKey ?? null;

  return (
    <nav className="gsb" aria-label="组会流水线">
      {items.map((item, index) => {
        const active = current === item.key;
        const classes = ["gsb-item"];
        if (active) classes.push("is-active");
        if (item.state === "done") classes.push("is-done");
        if (item.state === "blocked") classes.push("is-blocked");
        return (
          <button
            key={item.key}
            type="button"
            className={classes.join(" ")}
            onClick={() => onJump(item.key)}
            title={`跳到「${item.label}」`}
          >
            <span className="gsb-mark">
              {item.state === "done" ? (
                <Icon name="check" size={10} />
              ) : item.state === "blocked" ? (
                <Icon name="alert" size={10} />
              ) : (
                index + 1
              )}
            </span>
            <span className="gsb-label">{item.label}</span>
          </button>
        );
      })}
    </nav>
  );
}
