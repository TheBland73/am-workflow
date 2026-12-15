# AGENTS · 开发层上下文路由模板

> 根文件 ≤30 行；只放门禁命令、铁律与专题内链，细节下推 `refs/`。

## 门禁命令

- 规则校验：`uv run se check-rules`
- 静态检查：`uv run ruff check .`、`uv run ruff format --check .`、`uv run mypy src/se`
- 测试门禁：`uv run pytest -q`

## 铁律

1. 改前先读目标文件；只通过包根公开入口导入测试。
2. 禁止在运行层目录写入开发层规矩文件；两层物理隔离。

## 专题与索引

- 红线卡：[CONSTRAINTS.md](CONSTRAINTS.md) ｜ 决策账本：[DECISIONS.md](DECISIONS.md) ｜ 活地图：[CONTEXT.md](CONTEXT.md)
- 专题细则：[refs/topic.md](refs/topic.md)
