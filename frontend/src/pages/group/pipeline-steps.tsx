import { useLayoutEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import type { Gate } from "../../api/types";
import { Icon } from "../../ui/mac/icons";
import type { StageKey, StageRow } from "./shared";
import { gateSection } from "./shared";

/* ---------- 步骤条：聚焦式刻度尺 / 各段面板 / 分页 ---------- */

/** 段状态 → 短状态词，只出现在聚焦段的副标签里。 */
const STATE_WORD: Record<string, string> = {
  done: "已完成",
  active: "进行中",
  blocked: "受阻",
  pending: "待办",
};

/** 容器宽度决定两侧预览几段、要不要显示标签：不按窗口宽度算，侧栏收放时同一窗口差 152px。 */
function previewOf(width: number): { previews: number; tier: string } {
  if (!width) return { previews: 2, tier: "auto" };
  if (width >= 560) return { previews: 2, tier: "full" };
  if (width >= 460) return { previews: 1, tier: "pair" };
  if (width >= 360) return { previews: 1, tier: "points" };
  return { previews: 0, tier: "min" };
}

/** 顶上步骤条：聚焦式刻度尺。
 *  当前段是一张白卡（172 宽、带状态本色内环），两侧各留 1–2 段淡化预览，放不下的远端折成「·3 / 5·」chip。
 *  颜色只表示状态，尺寸与表面只表示「我在看哪一段」，连接线只表示走到哪。 */
export function StepBar({
  rows,
  shownKey,
  gates,
  onSelect,
}: {
  rows: StageRow[];
  shownKey: StageKey;
  gates: Gate[];
  onSelect: (key: StageKey) => void;
}) {
  const navRef = useRef<HTMLElement | null>(null);
  const [width, setWidth] = useState(0);

  useLayoutEffect(() => {
    const el = navRef.current;
    if (!el) return;
    setWidth(el.clientWidth);
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver((entries) => {
      const box = entries[0]?.contentRect;
      if (box) setWidth(box.width);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const total = rows.length;
  const currentIndex = Math.max(0, rows.findIndex((row) => row.key === shownKey));
  const { previews, tier } = previewOf(width);
  const waitingOf = (key: StageKey) => gates.filter((gate) => gateSection(gate) === key).length;

  const leftStart = Math.max(0, currentIndex - previews);
  const rightEnd = Math.min(total - 1, currentIndex + previews);
  const foldLeft = leftStart;
  const foldRight = total - 1 - rightEnd;

  const jump = (key: StageKey) => {
    onSelect(key);
    requestAnimationFrame(() => {
      navRef.current?.querySelector<HTMLButtonElement>(`[data-step="${key}"]`)?.focus();
    });
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLElement>) => {
    const span = event.key === "PageDown" ? 3 : event.key === "PageUp" ? -3 : 0;
    let next = -1;
    if (event.key === "ArrowRight") next = currentIndex + 1;
    else if (event.key === "ArrowLeft") next = currentIndex - 1;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = total - 1;
    else if (span) next = currentIndex + span;
    else return;
    const target = rows[Math.min(total - 1, Math.max(0, next))];
    if (!target) return;
    event.preventDefault();
    jump(target.key);
  };

  /* 聚焦窗口：只画当前段和两侧各 1–2 段；窗口居中，两侧留白各由一条虚线接到折叠 chip。 */
  const windowNodes: ReactNode[] = [];

  for (let index = leftStart; index <= rightEnd; index += 1) {
    const row = rows[index];
    const isCurrent = index === currentIndex;
    const waiting = waitingOf(row.key);
    const stateClass = row.state === "active" ? "is-running" : `is-${row.state}`;
    const cls = [
      "gp-step",
      stateClass,
      isCurrent ? "is-current" : index < currentIndex ? "is-prev" : "is-next",
      !isCurrent && Math.abs(index - currentIndex) === 2 ? "is-point" : "",
    ]
      .filter(Boolean)
      .join(" ");

    if (index > leftStart) {
      const prev = rows[index - 1];
      const cut = prev.state === "blocked";
      const walked = prev.state === "done" || prev.state === "active";
      const wide = isCurrent || index - 1 === currentIndex;
      windowNodes.push(
        <span
          key={`link-${prev.key}`}
          className={[
            "gp-steps-link",
            cut ? "is-cut" : walked ? "is-walked" : "",
            wide ? "is-wide" : "",
          ]
            .filter(Boolean)
            .join(" ")}
          aria-hidden
        />,
      );
    }

    windowNodes.push(
      <button
        key={row.key}
        type="button"
        data-step={row.key}
        className={cls}
        onClick={() => onSelect(row.key)}
        tabIndex={isCurrent ? 0 : -1}
        aria-current={isCurrent ? "step" : undefined}
        aria-label={`第 ${index + 1} 段 ${row.label}，${STATE_WORD[row.state] ?? row.state}${
          waiting ? `，${waiting} 项待办` : ""
        }`}
        title={waiting ? `${row.label} · ${waiting} 项待处理` : row.label}
      >
        <span className="gp-step-mark">
          {row.state === "done" ? <Icon name="check" size={11} strokeWidth={2.4} /> : null}
          {row.state === "active" ? <i className="gp-step-arc" /> : null}
          {row.state === "blocked" ? <Icon name="alert" size={11} strokeWidth={2.2} /> : null}
        </span>
        <span className="gp-step-txt">
          <span className="gp-step-line">
            <span className="gp-step-label">{row.label}</span>
            {waiting ? <b className="gp-step-count">{waiting}</b> : null}
          </span>
          {isCurrent ? (
            <span className="gp-step-sub">
              {index + 1}/{total} · {STATE_WORD[row.state] ?? row.state}
            </span>
          ) : null}
        </span>
      </button>,
    );
  }

  const leftTarget = rows[leftStart - 1];
  const rightTarget = rows[rightEnd + 1];

  return (
    <nav
      ref={navRef}
      className="gp-steps"
      data-tier={tier}
      aria-label={`组会分段，共 ${total} 段`}
      onKeyDown={onKeyDown}
    >
      {/* 左侧：还有几段没展开，点一下跳过去；虚线把 chip 接到聚焦窗口 */}
      <div className="gp-steps-side">
        {foldLeft > 0 ? (
          <>
            <button
              type="button"
              className="gp-step-chip"
              onClick={() => leftTarget && jump(leftTarget.key)}
              aria-label={`前面还有 ${foldLeft} 段，跳到第 ${leftStart} 段`}
            >
              ·{foldLeft}
            </button>
            <span className="gp-steps-fill" aria-hidden />
          </>
        ) : null}
      </div>

      <div className="gp-steps-window">{windowNodes}</div>

      <div className="gp-steps-side is-right">
        {foldRight > 0 ? (
          <>
            <span className="gp-steps-fill" aria-hidden />
            <button
              type="button"
              className="gp-step-chip"
              onClick={() => rightTarget && jump(rightTarget.key)}
              aria-label={`后面还有 ${foldRight} 段，跳到第 ${rightEnd + 2} 段`}
            >
              {foldRight}·
            </button>
          </>
        ) : null}
      </div>
    </nav>
  );
}
