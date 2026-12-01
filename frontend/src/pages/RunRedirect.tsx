import { useQuery } from "@tanstack/react-query";
import { Navigate, useLocation } from "react-router-dom";

import { api } from "../api/client";
import RunPage from "./RunPage";

/**
 * `/runs/:id` 只是一层跳板：编排产生的运行一律回到编排页看（就是"运行界面=编排界面"）。
 * 只有没有 plan 的模板直跑还留在旧的运行页 —— 那是唯一没有编排图可看的运行。
 */
export default function RunRedirect() {
  const { pathname } = useLocation();
  const runId = pathname.replace(/^\/runs\//, "");

  const run = useQuery({
    queryKey: ["run", runId],
    queryFn: () => api.getRun(runId),
    enabled: Boolean(runId),
    retry: false,
  });

  if (run.isPending) {
    return <div className="mc-plan-empty"><p>正在打开运行…</p></div>;
  }

  const planId = run.data?.run.plan_id;
  if (planId) {
    return <Navigate to={`/plans/${planId}?run=${runId}`} replace />;
  }

  /* 拿不到运行（已删除）或本来就没有 plan：交回旧运行页自己报错/展示 */
  return <RunPage />;
}
