# v2-selective 示例：按项目选择性启用全部 A1–A7 / B1–B5 规矩文件

本目录演示项目在 `se.toml` 中开启 `[rules]` 与 `strict = true`，并通过 `uv run se check-rules --root examples/rules/v2-selective` 完成校验：

- 开发层根规则：`docs/AGENTS.md`（≤30 行）、`docs/CONSTRAINTS.md`、`docs/DECISIONS.md`、`docs/CONTEXT.md`
- 分形上下文路由：`docs/refs/workflow.md` + `src/AGENTS.md`
- 可选变更包与回执：`docs/PROPOSAL.md`、`docs/PRD.md`、`docs/DESIGN.md`、`docs/TASKS.md`、`docs/TEST.md`、`docs/EVIDENCE.md`、`docs/HANDOFF.md`
