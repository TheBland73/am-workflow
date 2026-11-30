import { useEffect, type ReactNode } from "react";
import { Btn } from "./kit";
import { Icon } from "./icons";
import "./confirm.css";

/**
 * 一次性不可撤销动作的确认单。
 *
 * 只做一件事：把「删掉什么、留下什么、撤不回」摆在按钮旁边。
 * 表单放在 children 里——确认单不该知道业务字段，否则每加一种删除就要改它。
 */
export function ConfirmSheet({
  title,
  sub,
  confirmLabel = "确认",
  pendingLabel = "处理中…",
  pending = false,
  danger = true,
  error = null,
  onCancel,
  onConfirm,
  children,
}: {
  title: string;
  sub?: ReactNode;
  confirmLabel?: string;
  pendingLabel?: string;
  pending?: boolean;
  danger?: boolean;
  error?: string | null;
  onCancel: () => void;
  onConfirm: () => void;
  children?: ReactNode;
}) {
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape" && !pending) onCancel();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel, pending]);

  return (
    <div
      className="mc-scrim"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !pending) onCancel();
      }}
    >
      <div className="mc-sheet mc-confirm" role="dialog" aria-modal="true" aria-label={title}>
        <div className="mc-sheet-head">
          <div>
            <h2 className="mc-sheet-title">{title}</h2>
            {sub ? <div className="mc-sub">{sub}</div> : null}
          </div>
          <button
            type="button"
            className="mc-iconbtn"
            onClick={onCancel}
            disabled={pending}
            aria-label="关闭"
          >
            <Icon name="close" size={14} />
          </button>
        </div>

        {children}

        {error ? <div className="mc-confirm-error">{error}</div> : null}

        <div className="mc-confirm-actions">
          <Btn onClick={onCancel} disabled={pending}>
            取消
          </Btn>
          <Btn danger={danger} primary={!danger} onClick={onConfirm} disabled={pending}>
            {pending ? pendingLabel : confirmLabel}
          </Btn>
        </div>
      </div>
    </div>
  );
}
