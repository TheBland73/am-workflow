# CONSTRAINTS · 开发层常驻红线卡

> 全篇 ≤10 条编号红线；每条为可判定事实句，不写形容词。

1. 修改任何代码或文档前必须先读取目标文件与对应规范，禁止凭记忆改写。
2. 单张开发层工单净增生产代码不超过 `500` 行，改动 `src/` 下 `.py` 文件不超过 `5` 个（数据、模板、示例与夹具文件不计入）。
3. 每个 Python 领域包仅通过包根 `__init__.py` 暴露公开 API，实现放在 `_internal/` 或下划线前缀模块，测试不得导入内部符号。
4. 门禁执行顺序固定为 `npm --prefix src/ui run build`、`uv run ruff check .`、`uv run ruff format --check .`、`uv run mypy src/se`、`uv run pytest -q`，不得用 marker 排除 e2e。
5. 禁止修改既有测试断言以换取通过，禁止使用 `# type: ignore` 压制类型检查。
6. 文档与代码新增术语必须先在 [glossary.md](glossary.md) 登记，禁止混用开发层（工单）与运行层（任务项 / 票）术语。
7. 开发层规矩文件位于 `docs/` 且采用全大写命名（`AGENTS.md` / `CONSTRAINTS.md` / `DECISIONS.md` / `CONTEXT.md` 及可选 v2 规矩文件）；运行层产物位于 `runs/<run-id>/artifacts/` 且除 `CHANGELOG.md` 外全小写。
8. 运行层编码执行器只能修改所属 worktree 与 `allowed_files` 白名单内文件，越界即判 `FAILED_DRIFT`。
9. 门禁与探针结论只采信进程退出码、`git diff` 与契约校验结果，禁止采信模型自述替代客观证据。
10. 禁止直接向 `main` 提交或强推；一工单一分支，收尾必须追加更新 `PROGRESS.md` 与 `DEVLOG.md`。
