# AGENTS · 目录级局部规则模板（分形路由）

> 继承根 [AGENTS.md](../AGENTS.md)；本目录文件 ≤40 行，仅补充本模块专属约束。

## 适用范围

- 目录：`<relative/subdir/>`
- 上级引用：[../docs/AGENTS.md](../docs/AGENTS.md) ｜ 专题：[../docs/refs/topic.md](../docs/refs/topic.md)

## 局部命令与边界

- 局部验证：`uv run pytest -q tests/unit/`
- 边界：本目录对外公开入口仅通过 `__init__.py` 导出，禁止跨模块直导内部文件。
