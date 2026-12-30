import { createElement, lazy } from "react";
import type { ModuleManifest } from "../../core/registry";
import { Glyph } from "../../shell/icons";

/** Read-only evidence module mounted inside every run workbench. */
export const evidenceModule = {
  id: "evidence",
  title: "证据",
  description: "确认事件时间线、筛选定位与只读文件预览。",
  scope: "run",
  order: 30,
  requires: ["run:read"],
  views: [
    {
      id: "evidence.timeline",
      title: "事件时间线",
      description: "按确认顺序查看、过滤、向历史载入并定位事件。",
      component: lazy(() => import("./EvidenceView")),
    },
    {
      id: "evidence.files",
      title: "证据文件",
      description: "按类别浏览只读证据，并对文本做有界预览。",
      component: lazy(() => import("./EvidenceView")),
    },
  ],
  nav: { viewId: "evidence.timeline", group: "run", label: "证据", icon: createElement(Glyph, { name: "evidence" }) },
} satisfies ModuleManifest;
