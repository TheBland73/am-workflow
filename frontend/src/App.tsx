import { Navigate, useLocation } from "react-router-dom";
import RunsPage from "./pages/RunsPage";
import RunPage from "./pages/RunPage";
import PlansPage from "./pages/PlansPage";
import PlanPage from "./pages/PlanPage";
import ProvidersPage from "./pages/ProvidersPage";
import TemplatesPage from "./pages/TemplatesPage";
import MeetingsPage from "./pages/MeetingsPage";
import MeetingPage from "./pages/MeetingPage";
import { NodeTypesPage } from "./pages/NodeTypesPage";
import AnalyticsPage from "./pages/AnalyticsPage";
import { CrumbProvider } from "./ui/mac/crumbs";

/**
 * 每个页面自带外壳（Shell + PageHeader），所以这里按路径直接返回页面，
 * 不再套一层 <Routes>：一层嵌套会让页面拿不到 useParams，也没必要多一次重渲染。
 *
 * 面包屑的 Provider 必须挂在页面**之上**：页面自己要 useContext 注册细节段，
 * 如果 Provider 放在 Shell 里（页面下方），页面就读不到它了。
 */
function page(path: string) {
  if (path === "/runs") return <RunsPage />;
  if (/^\/runs\/[^/]+$/.test(path)) return <RunPage />;
  if (path === "/meetings") return <MeetingsPage />;
  if (/^\/meetings\/[^/]+$/.test(path)) return <MeetingPage />;
  if (path === "/plans") return <PlansPage />;
  if (/^\/plans\/[^/]+$/.test(path)) return <PlanPage />;
  if (path === "/providers") return <ProvidersPage />;
  if (path === "/templates") return <TemplatesPage />;
  if (path === "/node-types") return <NodeTypesPage />;
  if (path === "/analytics") return <AnalyticsPage />;
  return <Navigate to="/plans" replace />;
}

export default function App() {
  const { pathname } = useLocation();
  const path = pathname.replace(/\/+$/, "") || "/";
  return <CrumbProvider>{page(path)}</CrumbProvider>;
}
