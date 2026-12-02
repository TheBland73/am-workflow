import { useEffect, type ReactNode } from "react";
import { IconButton } from "../../ui/mac/kit";

export type SheetKind = "none" | "source" | "commit" | "task" | "node";

export interface SheetProps {
  title: string;
  sub?: string;
  wide?: boolean;
  /** 从右侧滑出的抽屉（窄屏编辑用） */
  side?: boolean;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
}

export function Sheet({ title, sub, wide, side, onClose, children, footer }: SheetProps) {
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div
      className={side ? "mc-scrim is-side" : "mc-scrim"}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        className={side ? "mc-sheet is-side" : "mc-sheet"}
        style={wide && !side ? { width: 760 } : undefined}
        role="dialog"
        aria-modal="true"
        aria-label={title}
      >
        <div className="mc-sheet-head">
          <div className="mc-sheet-title">
            {title}
            {sub ? <span className="mc-plan-sheet-sub">{sub}</span> : null}
          </div>
          <IconButton icon="close" label="关闭" onClick={onClose} />
        </div>
        <div className="mc-plan-sheet-body">{children}</div>
        {footer ? <div className="mc-sheet-foot"><div className="mc-plan-sheet-foot">{footer}</div></div> : null}
      </div>
    </div>
  );
}
