import { useLocation, useNavigate } from "react-router-dom";
import { PANEL_KEYS, type PanelKey } from "./nav";

/** 画布上的一块面板住在哪：`?panel=<key>&id=<子对象>`。
 *
 * 面板不是页面：地址始终是画布自己的地址（`/`、`/plans/:id`、`/runs/:id`），
 * 打开/关闭只改查询串，所以关掉面板就回到画布，浏览器前进后退也自然回到上一步。
 */
export type PanelRoute = {
  /** 当前打开的面板；没有就是 null。 */
  panel: PanelKey | null;
  /** 面板里的子对象（组会 run_id 之类）。 */
  id: string | null;
  /** 打开面板；给了 id 就顺手把 id 写进去。 */
  open: (panel: PanelKey, id?: string) => void;
  /** 关闭面板：只删 `panel` / `id` 两个参数，其它参数（`run`、`pane`）原样留着。 */
  close: () => void;
  /** 某块面板在当前页面上的地址——侧栏用它渲染 `<a>`，中键/新标签页也能用。 */
  hrefOf: (panel: PanelKey) => { pathname: string; search: string };
};

export function isPanelKey(value: string | null): value is PanelKey {
  return value !== null && (PANEL_KEYS as readonly string[]).includes(value);
}

/** 旧地址 → 画布上的面板地址。P3-3 把 13 个顶层页面收成 2 个之后，
 * 这些路径只做**兼容入口**：进来就被折成 `?panel=`，不再各自渲染一页。
 *
 * 认不出来的路径一律回画布（`/`）——以前是回 `/plans`，现在就是画布本身。
 */
export function legacyPanelPath(pathname: string): string {
  const path = pathname.replace(/\/+$/, "") || "/";
  if (path === "/plans") return "/?panel=plans";
  if (path === "/runs") return "/?panel=runs";
  if (path === "/group") return "/?panel=groups";
  if (path === "/group/new") return "/?panel=group-new";
  const group = /^\/group\/([^/]+)(?:\/[a-z]+)?$/.exec(path);
  if (group) return `/?panel=group&id=${encodeURIComponent(group[1])}`;
  if (path === "/providers") return "/?panel=providers";
  if (path === "/templates") return "/?panel=roles";
  if (path === "/node-types") return "/?panel=node-types";
  if (path === "/analytics") return "/?panel=analytics";
  if (path === "/settings") return "/?panel=storage";
  return "/";
}

function paramsOf(search: string): URLSearchParams {
  return new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
}

export function usePanelRoute(): PanelRoute {
  const location = useLocation();
  const navigate = useNavigate();
  const params = paramsOf(location.search);
  const raw = params.get("panel");

  const hrefOf = (panel: PanelKey) => {
    const next = paramsOf(location.search);
    next.set("panel", panel);
    next.delete("id");
    return { pathname: location.pathname, search: `?${next.toString()}` };
  };

  return {
    panel: isPanelKey(raw) ? raw : null,
    id: params.get("id"),
    open: (panel, id) => {
      const next = paramsOf(location.search);
      next.set("panel", panel);
      if (id) next.set("id", id);
      else next.delete("id");
      navigate({ pathname: location.pathname, search: `?${next.toString()}` });
    },
    close: () => {
      const next = paramsOf(location.search);
      next.delete("panel");
      next.delete("id");
      const search = next.toString();
      navigate({ pathname: location.pathname, search: search ? `?${search}` : "" }, { replace: true });
    },
    hrefOf,
  };
}
