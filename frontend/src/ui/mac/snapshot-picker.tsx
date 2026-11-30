import { useEffect, useRef, useState } from "react";
import { Icon } from "./icons";
import { Chip } from "./kit";
import { relTime } from "./run-format";

export type SnapshotOption = {
  version: number;
  is_valid: boolean;
  created_at: string | null;
  metrics?: Record<string, number>;
};

/**
 * 版本选择器：页头里的 v6 不再是静态文字，点开能看到这个计划有哪些版本、
 * 哪一版校验通过、各有多少任务。选中只切换「正在查看」的快照，不改数据。
 */
export function SnapshotPicker({
  items,
  current,
  viewing,
  onSelect,
  onReset,
}: {
  items: SnapshotOption[];
  /** 最新版本号（未选择历史版本时显示它） */
  current: number;
  /** 正在回看的历史版本；null 表示跟随最新 */
  viewing: number | null;
  onSelect: (version: number) => void;
  onReset: () => void;
}) {
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLSpanElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (event: MouseEvent) => {
      if (!boxRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const shown = viewing ?? current;

  const pick = (version: number) => {
    setOpen(false);
    if (version === current) onReset();
    else onSelect(version);
  };

  return (
    <span className="mc-snap" ref={boxRef}>
      <button
        type="button"
        className={`mc-snap-btn${viewing != null ? " is-past" : ""}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        title={viewing != null ? `正在查看历史版本 v${viewing}，点击切换` : "查看历史版本"}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="mc-snap-ver">v{shown}</span>
        {viewing != null ? <span className="mc-snap-flag">历史</span> : null}
        <Icon name="down" size={10} />
      </button>

      {open ? (
        <div className="mc-snap-pop" role="listbox" aria-label="快照版本">
          <div className="mc-snap-head">版本历史</div>
          <div className="mc-snap-list">
            {items.length === 0 ? <div className="mc-snap-empty">还没有快照</div> : null}
            {items.map((item) => {
              const on = item.version === shown;
              const count = item.metrics?.task_count;
              return (
                <button
                  key={item.version}
                  type="button"
                  role="option"
                  aria-selected={on}
                  className={`mc-snap-item${on ? " is-on" : ""}`}
                  onClick={() => pick(item.version)}
                >
                  <span className="mc-snap-ver">v{item.version}</span>
                  <span className="mc-snap-meta">
                    {typeof count === "number" ? `${count} 任务` : "—"}
                  </span>
                  <span className="mc-snap-time">{relTime(item.created_at)}</span>
                  {/* 只有「通过」值得用彩色；未通过的版本用中性灰，避免一排红把抽屉变吵。 */}
                  <Chip tone={item.is_valid ? "ok" : undefined}>
                    {item.is_valid ? "有效" : "未通过"}
                  </Chip>
                </button>
              );
            })}
          </div>
          {viewing != null ? (
            <button type="button" className="mc-snap-foot" onClick={() => { setOpen(false); onReset(); }}>
              返回最新 v{current}
            </button>
          ) : null}
        </div>
      ) : null}
    </span>
  );
}
