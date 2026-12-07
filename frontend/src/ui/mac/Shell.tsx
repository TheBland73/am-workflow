import { useEffect, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { Icon } from "./icons";
import { NAV_GROUPS, activePanel } from "./nav";
import { usePanelRoute } from "./panel-route";
import { clamp, readSize, SplitHandle, writeSize } from "./split";
import "./tokens.css";
import "./kit.css";

const COLLAPSE_KEY = "am.rail.collapsed";
const GROUPS_KEY = "am.rail.groups";
const WIDTH_KEY = "am.rail.width";
/** 版本只有 package.json 一处定义，构建期注入；下面的角标读它。 */
const APP_VERSION = `v${__APP_VERSION__}`;
const BUILT_AT = (() => {
  const at = new Date(__APP_BUILT_AT__);
  return Number.isNaN(at.getTime()) ? "" : at.toLocaleString("zh-CN", { hour12: false });
})();

function readCollapsed(): boolean {
  try {
    return localStorage.getItem(COLLAPSE_KEY) === "1";
  } catch {
    return false;
  }
}

function readClosedGroups(): string[] {
  try {
    const raw = localStorage.getItem(GROUPS_KEY);
    const parsed = raw ? (JSON.parse(raw) as unknown) : [];
    return Array.isArray(parsed) ? parsed.filter((item): item is string => typeof item === "string") : [];
  } catch {
    return [];
  }
}

/** 侧栏 + 内容区。侧栏分组可折叠，折叠状态记在 localStorage。
 *
 * P3-3 前端收敛后外壳只有这一份（以前每个页面各包一层）：侧栏是**面板启动器**，
 * 点一项就是在当前画布上打开对应面板（`?panel=`），不再是页面跳转。
 */
export function Shell({ children }: { children: ReactNode }) {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const { panel, hrefOf } = usePanelRoute();
  const active = activePanel(pathname, panel);
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const [closed, setClosed] = useState<string[]>(readClosedGroups);
  // 侧栏宽度可拖；拖动期间关掉 transition，否则每帧都在追动画
  const [railW, setRailW] = useState(() => readSize(WIDTH_KEY, 208));
  const [resizing, setResizing] = useState(false);

  useEffect(() => {
    try {
      localStorage.setItem(COLLAPSE_KEY, collapsed ? "1" : "0");
    } catch {
      /* storage is optional */
    }
  }, [collapsed]);

  useEffect(() => {
    try {
      localStorage.setItem(GROUPS_KEY, JSON.stringify(closed));
    } catch {
      /* storage is optional */
    }
  }, [closed]);

  useEffect(() => {
    const query = window.matchMedia("(max-width: 1080px)");
    const apply = () => {
      if (query.matches) setCollapsed(true);
    };
    apply();
    query.addEventListener("change", apply);
    return () => query.removeEventListener("change", apply);
  }, []);

  return (
    <div className="mc-root">
      <aside
        className={`mc-rail${collapsed ? " is-collapsed" : ""}`}
        aria-label="侧栏"
        style={collapsed ? undefined : { width: railW, transition: resizing ? "none" : undefined }}
      >
        <div className="mc-brand-row">
          <button
            type="button"
            className="mc-brand"
            onClick={() => navigate("/")}
            title="AM-Workflow"
          >
            <span className="mc-brand-mark" aria-hidden="true">
              <svg viewBox="0 0 40 20" width="38" height="19" focusable="false">
                <defs>
                  <clipPath id="mc-brand-baseline">
                    <rect x="0" y="0" width="40" height="18.4" />
                  </clipPath>
                </defs>
                <g
                  clipPath="url(#mc-brand-baseline)"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="3.1"
                  strokeLinejoin="miter"
                  strokeLinecap="butt"
                >
                  <path d="M1.55 19.4 L8.6 1.4 L15.65 19.4" />
                  <path d="M4.6 12.6 H12.6" />
                  <path
                    d="M21.2 19.4 V1.4 L28.7 12.4 L36.2 1.4 V19.4"
                    transform="translate(1.1 0)"
                  />
                </g>
              </svg>
            </span>
            <span className="mc-brand-name">workflow</span>
            {/* 版本紧贴品牌，落在 wordmark 的右下；折叠时随品牌一起隐藏。 */}
            <span className="mc-brand-ver" title={BUILT_AT ? `构建于 ${BUILT_AT}` : undefined}>
              {APP_VERSION}
            </span>
          </button>
          <button
            type="button"
            className="mc-rail-toggle"
            onClick={() => setCollapsed((value) => !value)}
            aria-label={collapsed ? "展开侧栏" : "折叠侧栏"}
            title={collapsed ? "展开侧栏" : "折叠侧栏"}
          >
            <Icon name="back" size={14} className={collapsed ? "is-flipped" : ""} />
          </button>
        </div>

        <nav className="mc-nav" aria-label="分区">
          {NAV_GROUPS.map((group) => {
            const isClosed = closed.includes(group.title);
            return (
              <div className="mc-nav-group" key={group.title}>
                <button
                  type="button"
                  className={`mc-nav-grouphead${isClosed ? " is-closed" : ""}`}
                  onClick={() =>
                    setClosed((list) =>
                      list.includes(group.title)
                        ? list.filter((item) => item !== group.title)
                        : [...list, group.title],
                    )
                  }
                  aria-expanded={!isClosed}
                >
                  <Icon name={isClosed ? "right" : "down"} size={11} className="mc-nav-caret" />
                  <span>{group.title}</span>
                </button>
                {isClosed ? null : (
                  <div className="mc-nav-items">
                    {group.items.map((item) => (
                      <Link
                        key={item.name}
                        to={hrefOf(item.name)}
                        title={`${item.label} ${item.en}`}
                        className={`mc-nav-item${active === item.name ? " is-on" : ""}`}
                        aria-current={active === item.name ? "page" : undefined}
                      >
                        <Icon name={item.icon} size={15} />
                        <span className="mc-nav-label">{item.label}</span>
                      </Link>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </nav>

        <div className="mc-rail-spacer" />

        <div className="mc-rail-foot">
          <span className="mc-foot-dot" aria-hidden="true" />
          <span>{import.meta.env.DEV ? "本地 · dev" : "本地"}</span>
        </div>
      </aside>

      {collapsed ? null : (
        <SplitHandle
          orientation="v"
          label="调整侧边栏宽度"
          onDelta={(delta) => {
            setResizing(true);
            setRailW((current) => {
              const next = clamp(current + delta, 168, 340);
              writeSize(WIDTH_KEY, next);
              return next;
            });
          }}
          onEnd={() => setResizing(false)}
        />
      )}

      <main className="mc-main">
        {children}
      </main>
    </div>
  );
}
