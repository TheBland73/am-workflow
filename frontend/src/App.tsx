import { Navigate, Route, Routes, useLocation } from "react-router-dom";

import PlanPage from "./pages/PlanPage";
import RunPage from "./pages/RunPage";
import { PanelHost } from "./pages/panels/host";
import { Shell } from "./ui/mac/Shell";
import { CrumbProvider } from "./ui/mac/crumbs";
import { legacyPanelPath } from "./ui/mac/panel-route";

/**
 * 收敛后的两个主面（P3-3 前端收敛，2026-12）：
 *
 * - **画布**：`/` 与 `/plans/:planId` —— 编排、运行叠加层、以及所有面板都长在这里；
 * - **检查器**：`/runs/:runId` —— 只有没有编排图的模板直跑才停在这儿，
 *   有计划的一律折回画布（`RunPage` 里那段 `<Navigate>`，原来在 `pages/RunRedirect.tsx`）。
 *
 * 其余能力（编排列表 / 运行记录 / 组会 / 角色 / 供应商 / 节点类型 / 统计 / 存储目录）
 * 都是画布上的面板：地址是 `?panel=<key>`，由 `pages/panels/host.tsx` 渲染。
 * 旧地址仍然可用，但只是**兼容入口**（`LegacyPath` 一次性折成对应的 `?panel=`）。
 *
 * 外壳（Shell）上移到这一层：以前每个页面各自包一份 `<Shell>`，13 份外壳就有 13 个
 * 侧栏实例；现在全局只有一份，页面只画内容。
 *
 * 面包屑的 Provider 必须挂在页面**之上**：页面自己要 useContext 注册细节段。
 */

/** 没被上面两条主面接住的路径：折成面板（或回画布），并且不留在历史里。 */
function LegacyPath() {
  const { pathname } = useLocation();
  return <Navigate to={legacyPanelPath(pathname)} replace />;
}

export default function App() {
  return (
    <CrumbProvider>
      <Shell>
        <Routes>
          <Route path="/" element={<PlanPage />} />
          <Route path="/plans/:planId" element={<PlanPage />} />
          <Route path="/runs/:runId" element={<RunPage />} />
          <Route path="*" element={<LegacyPath />} />
        </Routes>
        <PanelHost />
      </Shell>
    </CrumbProvider>
  );
}
