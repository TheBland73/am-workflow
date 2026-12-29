import { createElement, lazy } from "react";
import type { ModuleManifest } from "../../core/registry";
import { Glyph } from "../../shell/icons";

/** Read-only evaluation dossier. Selection stays in the URL so every round can be cited. */
export const evaluationModule = {
  id: "evaluation",
  title: "评价档案",
  description: "只读查阅各轮评价、三席评审、规则与人工决定、接受依据和冻结原文。",
  scope: "run",
  order: 10,
  requires: ["run:read"],
  views: [
    {
      id: "evaluation.dossier",
      title: "本轮评价",
      description: "评价状态、三席意见、旧问题去向与接受证据。",
      component: lazy(() => import("./EvaluationView")),
    },
  ],
  nav: { viewId: "evaluation.dossier", group: "run", label: "评价档案", icon: createElement(Glyph, { name: "evaluation" }) },
} satisfies ModuleManifest;
