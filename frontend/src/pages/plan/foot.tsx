/** 页脚：状态一句话 + 就近提示 + 当前选中 uid。 */
import type { PlanStatus } from "../../api/types";
import { Dot } from "../../ui/mac/kit";
import { planTone } from "./format";
import type { Note } from "./note";

export interface PlanStatusLineInput {
  generating: boolean;
  empty: boolean;
  hasSnapshot: boolean;
  validationOk: boolean;
  errorCount: number;
  status: PlanStatus;
  hasRun: boolean;
}

export function planStatusLine(input: PlanStatusLineInput): string {
  if (input.generating) return "生成中，正在接收 PM 输出…";
  if (input.empty) return "还没有任务：先点「生成任务」让 PM 拆解设计章节。";
  if (!input.hasSnapshot) return "尚无快照：生成完成后会自动落一版。";
  if (!input.validationOk) return `校验未通过：${input.errorCount} 个问题，右侧可跳到对应任务。`;
  if (input.status === "committed") return input.hasRun ? "已提交并创建运行。" : "已提交为计划快照。";
  if (input.status === "archived") return "已归档，只读。";
  if (input.status === "editing") return "编辑中：改动会自动校验。";
  return "校验通过，可提交计划。";
}

export interface PlanFootProps {
  status: PlanStatus;
  statusLine: string;
  note: Note | null;
  selectedUid: string | null;
}

export function PlanFoot({ status, statusLine, note, selectedUid }: PlanFootProps) {
  return (
    <div className="mc-plan-foot">
      <Dot tone={planTone(status)} />
      <span>{statusLine}</span>
      <div className="mc-plan-foot-right">
        {note ? (
          <span className={`mc-plan-note is-${note.tone}`}>{note.text}</span>
        ) : null}
        {/* 版本、任务数、阶段数都已在页头与 tab 上出现过，底栏不再重复。 */}
        {selectedUid ? <code>{selectedUid}</code> : null}
      </div>
    </div>
  );
}
