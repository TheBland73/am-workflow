import { useEffect } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { installPageLifecycle } from "./api/client/lifecycle";
import RunsPage from "./pages/RunsPage";
import RunPage from "./pages/RunPage";
import RunRedirect from "./pages/RunRedirect";
import GroupListPage from "./pages/GroupListPage";
import GroupCreatePage from "./pages/GroupCreatePage";
import GroupPage from "./pages/GroupPage";
import PlansPage from "./pages/PlansPage";
import PlanPage from "./pages/PlanPage";
import ProvidersPage from "./pages/ProvidersPage";
import TemplatesPage from "./pages/TemplatesPage";
import { NodeTypesPage } from "./pages/NodeTypesPage";
import AnalyticsPage from "./pages/AnalyticsPage";
import { SettingsPage } from "./pages/SettingsPage";
import { CrumbProvider } from "./ui/mac/crumbs";

/**
 * 每个页面自带外壳（Shell + PageHeader），所以这里按路径直接返回页面，
 * 不再套一层 <Routes>：一层嵌套会让页面拿不到 useParams，也没必要多一次重渲染。
 *
 * 面包屑的 Provider 必须挂在页面**之上**：页面自己要 useContext 注册细节段，
 * 如果 Provider 放在 Shell 里（页面下方），页面就读不到它了。
 *
 * 组会占工作台首屏：`/group`（列表）、`/group/new`（四步向导）、`/group/:runId`（详情）、
 * `/group/:runId/:stage`（详情里的某一段子界面，一次只画一段）。
 * `/group/new` 必须排在 `:runId` 之前，否则会被当成一个 run_id。
 * `/meetings` 与组会列表同构，已合并进 `/group`，旧路由不再保留。
 */
function page(path: string) {
  if (path === "/runs") return <RunsPage />;
  if (/^\/runs\/[^/]+$/.test(path)) return <RunRedirect />;
  if (path === "/group") return <GroupListPage />;
  if (path === "/group/new") return <GroupCreatePage />;
  if (/^\/group\/[^/]+(\/[a-z]+)?$/.test(path)) return <GroupPage />;
  if (path === "/plans") return <PlansPage />;
  if (/^\/plans\/[^/]+$/.test(path)) return <PlanPage />;
  if (path === "/providers") return <ProvidersPage />;
  if (path === "/templates") return <TemplatesPage />;
  if (path === "/node-types") return <NodeTypesPage />;
  if (path === "/analytics") return <AnalyticsPage />;
  if (path === "/settings") return <SettingsPage />;
  return <Navigate to="/plans" replace />;
}

export default function App() {
  const { pathname } = useLocation();
  const path = pathname.replace(/\/+$/, "") || "/";
  // 页面开着就向网关报活；关页/刷新时发 bye，网关据此在宽限期后自动停服
  useEffect(() => installPageLifecycle(), []);
  return <CrumbProvider>{page(path)}</CrumbProvider>;
}
