import { useEffect } from "react";

import { IconButton } from "../../ui/mac/kit";
import { usePanelRoute } from "../../ui/mac/panel-route";
import { PANELS, panelTitle } from "./registry";

/**
 * 面板宿主：画布右侧的抽屉，一份面板清单（registry.tsx）在这里落地。
 *
 * 挂在 App 里、`.mc-main` 之内；`.mc-scrim` 是 `position: absolute`，而 `.mc-main`
 * 不是定位祖先，所以它铺满整屏、也不会被主列的滚动裁掉（与页面里已有的 Sheet 同一条路）。
 *
 * P3-3 的验收要求构建产物里的 CSS 尺寸不变，所以这里只借用现有的
 * `.mc-scrim.is-side` / `.mc-sheet.is-side` / `.mc-sheet-head`，不新增任何样式规则：
 * 抽屉宽度、内部滚动容器都用 inline style 表达。
 */
export function PanelHost() {
  const { panel, id, close } = usePanelRoute();

  useEffect(() => {
    if (!panel) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [panel, close]);

  if (!panel) return null;
  const entry = PANELS[panel];
  const Panel = entry.Component;
  const title = panelTitle(panel, id);

  return (
    <div
      className="mc-scrim is-side"
      onClick={(event) => {
        // 面板自己可能再弹一层 Sheet：只有点在宿主这层遮罩上才收面板。
        if (event.target === event.currentTarget) close();
      }}
    >
      <section
        className="mc-sheet is-side"
        role="dialog"
        aria-modal="true"
        aria-label={title}
        style={{
          width: "min(1180px, 96vw)",
          maxWidth: "96vw",
          padding: 0,
          display: "flex",
          flexDirection: "column",
        }}
        onClick={(event) => event.stopPropagation()}
      >
        <header
          className="mc-sheet-head"
          style={{
            margin: 0,
            padding: "10px 12px 10px 16px",
            alignItems: "center",
            boxShadow: "inset 0 -1px 0 var(--mc-sep)",
          }}
        >
          <div>
            <h2 className="mc-sheet-title">{title}</h2>
            <div className="mc-sheet-sub">{entry.en}</div>
          </div>
          <IconButton icon="close" label="关闭面板" onClick={close} />
        </header>
        <div key={`${panel}:${id ?? ""}`} style={{ flex: 1, minHeight: 0, overflowY: "auto" }}>
          <Panel />
        </div>
      </section>
    </div>
  );
}
