import type {
  PlanTask,
  PlanTaskVersionDetail,
  TaskEffort,
  TaskPriority,
  TaskRole,
} from "../../api/types";
import { KV } from "../../ui/mac/kit";
import { absTime } from "../../ui/mac/run-format";
import { EFFORT_LABEL, ROLE_LABEL, authorLabel } from "./format";

export interface Draft {
  title: string;
  description: string;
  deps: string[];
  section: string;
  acceptance: string;
  role: TaskRole;
  effort: TaskEffort;
  priority: TaskPriority;
  /** 这次改了什么——写进版本留档，空字符串表示不留说明 */
  note: string;
}

export function draftOf(task: PlanTask): Draft {
  return {
    title: task.title,
    description: task.description,
    deps: [...task.deps],
    section: task.design_section,
    acceptance: task.acceptance.join("\n"),
    role: task.role_key,
    effort: task.effort,
    priority: task.priority,
    note: "",
  };
}

/** 版本徽标：小、灰、等宽——只当入口，不跟标题抢视线。 */
export function VersionBadge({
  label,
  onOpen,
}: {
  label: string;
  onOpen: () => void;
}) {
  return (
    <span
      className="mc-task-ver-badge"
      role="button"
      tabIndex={0}
      title={`查看 v${label} 的版本历史`}
      onClick={(event) => {
        /* 徽标在任务卡按钮里，点它不能顺带把卡片也选一遍 */
        event.stopPropagation();
        onOpen();
      }}
      onKeyDown={(event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        event.stopPropagation();
        onOpen();
      }}
    >
      v{label}
    </span>
  );
}

/** 版本对比只回答「这一版和当前差在哪」，不做逐字段 diff 高亮。 */
export function versionDiffNote(row: PlanTaskVersionDetail, current: PlanTask | null): string {
  if (!current) return "当前计划里已经没有这条任务，这里是它最后一版存稿。";
  if (row.version === current.version) return `这就是当前版本 v${row.label}。`;
  const changed: string[] = [];
  if (row.title !== current.title) changed.push("标题");
  if (row.description !== current.description) changed.push("描述");
  if (row.deps.join(",") !== current.deps.join(",")) changed.push("依赖");
  if (row.design_section !== current.design_section) changed.push("设计章节");
  if (row.acceptance.join("\n") !== current.acceptance.join("\n")) changed.push("验收标准");
  if (row.role_key !== current.role_key) changed.push("角色");
  if (row.effort !== current.effort) changed.push("工作量");
  if (row.priority !== current.priority) changed.push("优先级");
  if (changed.length === 0) {
    return `内容与当前 v${current.version_label} 一致，中间没有实质改动。`;
  }
  return `相对当前 v${current.version_label}，这一版的${changed.join("、")}不一样。`;
}

/** 版本正文：只读展示某一版的完整内容，外加一句和当前版的差异说明。 */
export function VersionDetail({
  row,
  current,
}: {
  row: PlanTaskVersionDetail | null;
  current: PlanTask | null;
}) {
  if (!row) return <p className="mc-task-ver-blank">从左边选一版看内容。</p>;
  return (
    <>
      <div className="mc-task-ver-head">
        <b className="mc-task-ver-title">{row.title}</b>
        <span className="mc-task-ver-badge is-static">v{row.label}</span>
      </div>
      <p className="mc-task-ver-diff">{versionDiffNote(row, current)}</p>
      <div className="mc-task-ver-facts">
        <KV k="来源" v={authorLabel(row.created_by)} />
        <KV k="留档时间" v={row.created_at ? absTime(row.created_at) : "—"} />
        <KV k="角色" v={ROLE_LABEL[row.role_key] ?? row.role_key} />
        <KV k="工作量" v={EFFORT_LABEL[row.effort] ?? row.effort} />
        <KV k="优先级" v={row.priority} />
        <KV k="设计章节" v={row.design_section || "—"} />
      </div>
      <span className="mc-plan-kicker">描述</span>
      <p className="mc-task-ver-text">{row.description.trim() || "（没写描述）"}</p>
      <span className="mc-plan-kicker">依赖</span>
      {row.deps.length === 0 ? (
        <p className="mc-task-ver-text">无依赖，可并行。</p>
      ) : (
        <div className="mc-plan-chips">
          {row.deps.map((dep) => (
            <span className="mc-plan-chip is-static" key={dep}>
              {dep}
            </span>
          ))}
        </div>
      )}
      <span className="mc-plan-kicker">验收标准</span>
      {row.acceptance.length === 0 ? (
        <p className="mc-task-ver-text">（没写验收标准）</p>
      ) : (
        <ul className="mc-plan-acc">
          {row.acceptance.map((line, index) => (
            <li
              key={`${index}-${line.slice(0, 10)}`}
              data-index={String(index + 1).padStart(2, "0")}
            >
              {line}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
