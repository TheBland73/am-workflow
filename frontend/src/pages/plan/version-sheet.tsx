/** 「版本历史」抽屉：左列版本流 + 右列该版正文。 */
import type { PlanTask, PlanTaskVersion, PlanTaskVersionDetail } from "../../api/types";
import { Btn } from "../../ui/mac/kit";
import { relTime } from "../../ui/mac/run-format";
import { Sheet } from "./sheet";
import { authorLabel } from "./format";
import { VersionDetail } from "./version";

export interface VersionSheetProps {
  taskUid: string;
  current: PlanTask | null;
  items: PlanTaskVersion[];
  pick: number | null;
  onPick: (version: number) => void;
  listLoading: boolean;
  listError: string | null;
  detailLoading: boolean;
  detailError: string | null;
  detail: PlanTaskVersionDetail | undefined;
  onClose: () => void;
}

export function VersionSheet({
  taskUid, current, items, pick, onPick,
  listLoading, listError, detailLoading, detailError, detail, onClose,
}: VersionSheetProps) {
  return (
    <Sheet
      title="版本历史"
      sub={current ? `${taskUid} · 当前 v${current.version_label}` : taskUid}
      wide
      onClose={onClose}
      footer={<Btn onClick={onClose}>关闭</Btn>}
    >
      <div className="mc-task-ver">
        <div className="mc-task-ver-list">
          {listLoading ? (
            <p className="mc-task-ver-blank">载入版本…</p>
          ) : null}
          {listError !== null ? (
            <p className="mc-task-ver-blank is-bad">
              {listError}
            </p>
          ) : null}
          {!listLoading && listError === null && items.length === 0 ? (
            <p className="mc-task-ver-blank">这条任务还没留过档。</p>
          ) : null}
          {items.map((item) => (
            <button
              key={item.version}
              type="button"
              className={`mc-task-ver-item${item.version === pick ? " is-on" : ""}`}
              onClick={() => onPick(item.version)}
              title={item.title}
            >
              <span className="mc-task-ver-item-top">
                <span className="mc-task-ver-badge is-static">v{item.label}</span>
                <span className="mc-task-ver-by">{authorLabel(item.created_by)}</span>
                <span className="mc-task-ver-when">{relTime(item.created_at)}</span>
              </span>
              <span className="mc-task-ver-note">{item.note?.trim() || item.title}</span>
            </button>
          ))}
        </div>
        <div className="mc-task-ver-body">
          {detailLoading ? (
            <p className="mc-task-ver-blank">载入这一版…</p>
          ) : null}
          {detailError !== null ? (
            <p className="mc-task-ver-blank is-bad">
              {detailError}
            </p>
          ) : null}
          {detail !== undefined ? (
            <VersionDetail row={detail} current={current} />
          ) : null}
        </div>
      </div>
    </Sheet>
  );
}
