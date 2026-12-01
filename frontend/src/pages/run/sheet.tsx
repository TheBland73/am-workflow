/** 运行页的通用侧弹层。 */

import type {
  ArtifactRecord, Gate, Node, NodeDetail, RunMetrics, RunReview, Snapshot, StreamEvent,
} from "../../api/types";
import { Icon } from "../../ui/mac/icons";
import {
  STATUS_LABEL, absTime, ideaTitle, phaseLabel, relTime, spanText, statusTone, tokens,
} from "../../ui/mac/run-format";
import {
  stageEdges as buildStageEdges,
  stageKeyOf,
  stageNodes as buildStageNodes,
  stageUid,
  type MemberTone,
  type StageCell,
} from "../../ui/mac/graph/stage-view";


export function Sheet({
  title, sub, onClose, children, footer, wide,
}: {
  title: string;
  sub?: string;
  onClose: () => void;
  children: React.ReactNode;
  footer?: React.ReactNode;
  wide?: boolean;
}) {
  return (
    <div className="mc-scrim" onMouseDown={onClose}>
      <div
        className="mc-sheet"
        style={wide ? { width: 760 } : undefined}
        onMouseDown={(event) => event.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label={title}
      >
        <div className="mc-sheet-head">
          <div>
            <div className="mc-sheet-title">{title}</div>
            {sub ? <div className="mc-sheet-sub">{sub}</div> : null}
          </div>
          <button type="button" className="mc-iconbtn" onClick={onClose} aria-label="关闭">
            <Icon name="close" />
          </button>
        </div>
        <div className="mc-sheet-body-wrap">{children}</div>
        {footer ? <div className="mc-sheet-foot">{footer}</div> : null}
      </div>
    </div>
  );
}

