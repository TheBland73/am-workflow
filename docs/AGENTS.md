# AGENTS · 开发层上下文路由

> 根文件 ≤30 行；细节下推 `refs/` 与专题规范。

## 门禁命令（本地与 CI 同源）

- 文档巡检：`uv run python tools/doc_check.py`
- 规则校验：`uv run se check-rules`
- 前端构建：`npm --prefix src/ui run build`
- 代码与类型：`uv run ruff check .`、`uv run ruff format --check .`、`uv run mypy src/se`
- 全量测试：`uv run pytest -q`（含 e2e，先构建前端）

## 铁律摘要

1. 只通过领域包根 `__init__.py` 导入与测试，不改 `_internal/` 外部跨包边界。
2. 改前先读目标文件；术语先登记 [glossary.md](glossary.md)，决策追加 [DECISIONS.md](DECISIONS.md)。
3. 一工单一分支（`feat/<no>-<slug>`），禁止直推 `main`；收尾追加 `PROGRESS.md` 与 `DEVLOG.md`。
4. 严守开发层（`docs/` 全大写）与运行层（`runs/<run-id>/artifacts/` 小写）隔离。

## 导航

- 红线卡：[CONSTRAINTS.md](CONSTRAINTS.md) ｜ 决策账本：[DECISIONS.md](DECISIONS.md) ｜ 活地图：[CONTEXT.md](CONTEXT.md)
- 运行层契约：[spec-doc-contracts.md](spec-doc-contracts.md) ｜ 规矩文件规范：[spec-artifacts.md](spec-artifacts.md)
- 专题细则：[refs/rule-files.md](refs/rule-files.md)
