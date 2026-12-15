# refs · 规矩文件选择性启用与校验细则

> 本文件由 [AGENTS.md](../AGENTS.md) 下推，承载 A4 分形上下文细节，避免常驻根路由膨胀。
> 完整契约见 [spec-artifacts.md](../spec-artifacts.md) 与 [spec-doc-contracts.md](../spec-doc-contracts.md)。

## 1. 按项目启用 `[rules]`

在项目根 `se.toml` 增加 `[rules]` 节即可按需启用规矩文件；不声明或 `enabled = []` 时保持 v1 零变更行为：

```toml
[rules]
enabled = ["constraints", "decisions", "context", "agents", "handoff"]
dir = "docs"
strict = true
```

## 2. 校验与模板工作流

1. 从 `templates/rules/` 复制对应全大写模板到项目 `<rules.dir>/`（如 `docs/HANDOFF.md`、`docs/EVIDENCE.md`）。
2. 在 `se.toml` 的 `[rules].enabled` 加入对应键名（封闭词表见 `se.contracts.RULE_FILE_KEYS`）。
3. 运行 `uv run se check-rules`（或 `uv run se check-rules --json`）确认所有已启用规矩文件通过校验。
4. 切勿将开发层 `TASKS.md` / `TEST.md` / `PROPOSAL.md` / `DESIGN.md` 写入 `runs/<run-id>/artifacts/`，两层始终物理隔离（D-067）。
