import {
  createContext,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { NAV_GROUPS, activePanel, type PanelKey } from "./nav";
import { usePanelRoute } from "./panel-route";

export type Crumb = { label: string; to?: string };

const SetCrumbs = createContext<(items: Crumb[] | null) => void>(() => {});
const ExtraCrumbs = createContext<Crumb[] | null>(null);

/** 分组不是真实页面，点击落到该组的主面板上（工作台的主入口是画布本身）。 */
const GROUP_HOME: Record<string, string> = {
  工作台: "/",
  配置: "/?panel=providers",
};

/** 面板在画布上的地址：crumbs 只用字符串地址，点一下就是打开面板。 */
function panelHref(panel: PanelKey): string {
  return `/?panel=${panel}`;
}

/** 路径 + 当前面板 → 基础段：优先复用侧栏的「分组 / 面板」，深链页面单独给一条。
 *
 * 每一级都带 to，才能「点回上一层」。
 */
function baseCrumbs(pathname: string, panel: PanelKey | null): Crumb[] {
  const name = activePanel(pathname, panel);
  for (const group of NAV_GROUPS) {
    const item = group.items.find((entry) => entry.name === name);
    if (item) {
      const home = GROUP_HOME[group.title] ?? "/";
      return [
        { label: group.title, to: home },
        { label: item.label, to: panelHref(item.name) },
      ];
    }
  }
  /* 检查器（`/runs/:id`）与其面板（`?panel=runs`）走同一条面包屑。 */
  if (pathname.startsWith("/runs")) {
    return [
      { label: "工作台", to: "/" },
      { label: "运行记录", to: panelHref("runs") },
    ];
  }
  return [{ label: "画布", to: "/" }];
}

/** 页面用它把「当前这一层」的细节交给面包屑（计划名、运行编号、组会主题）。
 *
 * 依赖只看内容指纹：调用方可以内联数组字面量，不会因为每次渲染新建数组而反复写入。
 */
export function useCrumbs(items: Crumb[]): void {
  const set = useContext(SetCrumbs);
  const key = items.map((item) => `${item.label}→${item.to ?? ""}`).join("|");
  useEffect(() => {
    set(items);
    return () => set(null);
  }, [key]);
}

/** 挂在页面之上（App.tsx）：页面自己要用 useCrumbs 注册，Provider 必须在它外层。 */
export function CrumbProvider({ children }: { children: ReactNode }) {
  const [extra, setExtra] = useState<Crumb[] | null>(null);
  return (
    <SetCrumbs.Provider value={setExtra}>
      <ExtraCrumbs.Provider value={extra}>{children}</ExtraCrumbs.Provider>
    </SetCrumbs.Provider>
  );
}

/** 位置面包屑，摆在标题右侧，逐级可点，末级是当前页、不可点。
 *
 * 只有两级（分组 / 页面）说明当前就是列表页，直接不渲染；
 * 放得下就全显示，放不下才把中间级收进「…」——首级与末两级始终保留，点「…」展开。
 */
export function Crumbs() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const { panel } = usePanelRoute();
  const extra = useContext(ExtraCrumbs);
  const [open, setOpen] = useState(false);
  /* 0=全显示，1=首级 + … + 末两级，2=首级 + … + 末级 */
  const [fold, setFold] = useState<0 | 1 | 2>(0);
  const navRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    setOpen(false);
    setFold(0);
  }, [pathname, panel]);

  const items = [...baseCrumbs(pathname, panel), ...(extra ?? [])];

  /* 溢出用 scrollWidth 判：先按「全显示」渲染，放不下才逐级收起，窗口变宽后重新量。 */
  useLayoutEffect(() => {
    const nav = navRef.current;
    if (!nav || items.length < 3 || fold === 2) return;
    if (nav.scrollWidth > nav.clientWidth + 1) setFold((level) => (level === 0 ? 1 : 2) as 0 | 1 | 2);
  }, [items.length, fold, pathname, extra]);

  useEffect(() => {
    const onResize = () => setFold(0);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  if (items.length < 3) return null;

  const shown: Crumb[] =
    open || fold === 0
      ? items
      : fold === 1
        ? [items[0], { label: "…", to: undefined }, ...items.slice(-2)]
        : [items[0], { label: "…", to: undefined }, items[items.length - 1]];
  const visible = shown;

  return (
    <nav className="mc-crumbs" aria-label="当前位置" ref={navRef}>
      {visible.map((item, index) => {
        const current = index === visible.length - 1;
        const trail = index > 0;
        const isFold = !item.to && item.label === "…";
        return (
          <span className="mc-crumb-cell" key={`${item.label}-${index}`}>
            {trail ? (
              <span className="mc-crumb-sep" aria-hidden="true">
                /
              </span>
            ) : null}
            {isFold ? (
              <button
                type="button"
                className="mc-crumb is-fold"
                title="展开中间层级"
                onClick={() => setOpen(true)}
              >
                …
              </button>
            ) : current || !item.to ? (
              <span className="mc-crumb is-current" aria-current="page" title={item.label}>
                {item.label}
              </span>
            ) : (
              <button
                type="button"
                className="mc-crumb"
                title={`回到${item.label}`}
                onClick={() => navigate(item.to as string)}
              >
                {item.label}
              </button>
            )}
          </span>
        );
      })}
    </nav>
  );
}
