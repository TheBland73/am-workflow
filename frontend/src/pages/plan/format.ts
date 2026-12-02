import type {
  PlanActivityItem,
  PlanStatus,
  TaskEffort,
  TaskPriority,
  TaskRole,
} from "../../api/types";
import { absTime, type Tone } from "../../ui/mac/run-format";
import type { Point } from "../../ui/mac/graph/plan-canvas";

/* ------------------------------------------------------------------ */
/* labels                                                              */
/* ------------------------------------------------------------------ */

export const ROLE_LABEL: Record<TaskRole, string> = {
  dev: "开发", test: "测试", design: "设计", pm: "计划", review: "评审", ops: "运维",
};

export const ROLES: TaskRole[] = ["dev", "test", "design", "pm", "review", "ops"];
export const PRIORITIES: TaskPriority[] = ["P0", "P1", "P2"];
export const EFFORTS: TaskEffort[] = ["S", "M", "L", "XL"];
export const EFFORT_LABEL: Record<TaskEffort, string> = { S: "S 小", M: "M 中", L: "L 大", XL: "XL 超大" };

/* 版本留档来源 → 人话：用户更关心「谁动的」，而不是留档键名 */
export const VERSION_AUTHOR_LABEL: Record<string, string> = {
  user: "你改的",
  generate: "计划生成",
  system: "历史建档",
};

export function authorLabel(by: string): string {
  return VERSION_AUTHOR_LABEL[by] ?? by;
}


export const STATUS_LABEL: Record<PlanStatus, string> = {
  draft: "草稿",
  generating: "生成中",
  generated: "已生成",
  validating: "校验中",
  valid: "校验通过",
  invalid: "需修正",
  editing: "编辑中",
  committed: "已提交",
  archived: "已归档",
  failed: "失败",
};

/* 计划状态 → 状态点颜色：编辑中是中性（还没结论），校验通过才绿，失败才红。 */
export const PLAN_TONE: Record<PlanStatus, Tone> = {
  draft: "idle",
  generating: "run",
  generated: "idle",
  validating: "run",
  valid: "ok",
  invalid: "bad",
  editing: "idle",
  committed: "ok",
  archived: "stop",
  failed: "bad",
};

export const SOURCE_LABEL: Record<string, string> = {
  artifact: "工件导入",
  upload: "上传文件",
  text: "粘贴文本",
};

export const KIND_LABEL: Record<PlanActivityItem["kind"], string> = {
  created: "创建",
  generate: "生成",
  validate: "校验",
  commit: "提交",
  archive: "归档",
};

export function planTone(status: PlanStatus): Tone {
  switch (status) {
    case "generating":
    case "validating":
      return "run";
    case "valid":
    case "committed":
      return "ok";
    case "invalid":
    case "failed":
      return "bad";
    case "editing":
      return "wait";
    case "archived":
      return "stop";
    default:
      return "idle";
  }
}

/* ------------------------------------------------------------------ */
/* graph geometry — 纯 SVG，无第三方画布                                */
/* ------------------------------------------------------------------ */

export const LAYOUT_VERSION = 2;
export const LAYOUT_STAMP_KEY = "__v";

/** 拖动结束时把版本标记一起写进布局，下次打开才认这些坐标 */
export function withLayoutStamp(positions: Record<string, Point>): Record<string, Point> {
  return { ...positions, [LAYOUT_STAMP_KEY]: { x: LAYOUT_VERSION, y: 0 } };
}

/** 只接受当前算法写下的布局；没有标记（老数据）或版本不符就当没有自定义布局 */
export function savedLayout(raw: Record<string, Point> | undefined): Record<string, Point> {
  if (!raw) return {};
  const stamp = raw[LAYOUT_STAMP_KEY];
  if (!stamp || stamp.x !== LAYOUT_VERSION) return {};
  const { [LAYOUT_STAMP_KEY]: _stamp, ...rest } = raw;
  return rest;
}

/* ------------------------------------------------------------------ */
/* helpers                                                             */
/* ------------------------------------------------------------------ */

export function normalizeLines(value: unknown): string[] {
  if (!value) return [];
  const list = Array.isArray(value) ? value : [value];
  return list
    .map((item) => {
      if (typeof item === "string") return item;
      if (item && typeof item === "object") {
        const record = item as Record<string, unknown>;
        const message = typeof record.message === "string" ? record.message : "";
        const code = typeof record.code === "string" ? record.code : "";
        const hint = typeof record.hint === "string" ? record.hint : "";
        return [message || code, hint].filter(Boolean).join(" · ") || "未知错误";
      }
      return String(item);
    })
    .filter(Boolean);
}

export function stamp(iso: string | null | undefined): string {
  if (!iso) return "—";
  const hasZone = /[zZ]$|[+-]\d{2}:?\d{2}$/.test(iso);
  const date = new Date(hasZone ? iso : `${iso}Z`);
  if (Number.isNaN(date.getTime())) return absTime(iso);
  return date.toLocaleString("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
  });
}
