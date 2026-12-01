/** 计划页的通用侧弹层：Esc 关闭、点遮罩关闭、可带底部操作区。 */

import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { Icon } from "../../ui/mac/icons";
import "../../ui/mac/plans.css";

/* ── 弹层 ─────────────────────────────────────────────────── */

export function Sheet({
  title,
  sub,
  wide,
  onClose,
  children,
  footer,
}: {
  title: string;
  sub?: string;
  /** 新建计划要放下正文，760px 比默认 460px 好读 */
  wide?: boolean;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
}) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="mc-scrim" onMouseDown={onClose}>
      <div
        className={`mc-sheet${wide ? " mc-plans-sheet-wide" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="mc-sheet-head">
          <div>
            <div className="mc-sheet-title">{title}</div>
            {sub ? <div className="mc-plans-note">{sub}</div> : null}
          </div>
          <button type="button" className="mc-iconbtn" onClick={onClose} aria-label="关闭">
            <Icon name="close" />
          </button>
        </div>
        {children}
        {footer ? <div className="mc-sheet-foot">{footer}</div> : null}
      </div>
    </div>
  );
}

