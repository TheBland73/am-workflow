/** 「提交计划」抽屉：仅提交 / 提交并运行两种模式与运行预算。 */
import { Btn, Seg } from "../../ui/mac/kit";
import { Sheet } from "./sheet";

export type CommitMode = "save" | "run";

export interface CommitSheetProps {
  taskCount: number;
  snapshotVersion: number;
  mode: CommitMode;
  onMode: (mode: CommitMode) => void;
  budget: number;
  onBudget: (budget: number) => void;
  review: boolean;
  onReview: (on: boolean) => void;
  accept: boolean;
  onAccept: (on: boolean) => void;
  runNodes: number;
  validBudget: boolean;
  submitting: boolean;
  error: string | null;
  onSubmit: () => void;
  onClose: () => void;
}

export function CommitSheet({
  taskCount, snapshotVersion, mode, onMode, budget, onBudget,
  review, onReview, accept, onAccept, runNodes, validBudget,
  submitting, error, onSubmit, onClose,
}: CommitSheetProps) {
  return (
    <Sheet
      title="提交计划"
      sub={`${taskCount} 任务 · v${snapshotVersion}`}
      onClose={onClose}
      footer={(
        <>
          <Btn onClick={onClose}>取消</Btn>
          <Btn
            primary
            onClick={onSubmit}
            disabled={submitting || (mode === "run" && !validBudget)}
          >
            {submitting ? "提交中…" : mode === "run" ? "提交并运行" : "保存快照"}
          </Btn>
        </>
      )}
    >
      <div className="mc-plan-form">
        <div className="mc-plan-form-row">
          <span className="mc-plan-form-label">模式</span>
          <Seg
            items={[{ value: "save", label: "仅提交" }, { value: "run", label: "提交并运行" }]}
            value={mode}
            onChange={(next) => onMode(next)}
          />
        </div>

        {mode === "run" ? (
          <>
            <div className="mc-plan-form-row">
              <span className="mc-plan-form-label">预算 tokens</span>
              <input
                className="mc-plan-input"
                type="number"
                min={10_000}
                max={20_000_000}
                step={100_000}
                value={budget}
                onChange={(event) => onBudget(Number(event.target.value) || 0)}
              />
            </div>
            <div className="mc-plan-form-row">
              <span className="mc-plan-form-label">节点</span>
              <span className="mc-plan-check">
                <label>
                  <input
                    type="checkbox"
                    checked={review}
                    onChange={(event) => onReview(event.target.checked)}
                  />{" "}
                  评审节点 +1
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={accept}
                    onChange={(event) => onAccept(event.target.checked)}
                  />{" "}
                  验收门 +1
                </label>
              </span>
            </div>
            <p className="mc-plan-desc">
              运行时共 {runNodes} 个节点 = {taskCount} 任务 + 1 起始
              {review ? " + 1 评审" : ""}{accept ? " + 1 验收门" : ""}。
            </p>
            {!validBudget ? (
              <p className="mc-plan-sheet-err">预算需在 10000 – 20000000 之间。</p>
            ) : null}
          </>
        ) : (
          <p className="mc-plan-desc">仅把当前快照标为已提交，不创建运行。</p>
        )}

        {error !== null ? (
          <p className="mc-plan-sheet-err">
            {error}
          </p>
        ) : null}
      </div>
    </Sheet>
  );
}
