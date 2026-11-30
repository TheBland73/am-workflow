"""组会域：独立于 Run 的 DAG，复用模型池与角色模板（设计见 docs/组会功能.md）。"""

from app.meetings import presets as presets_module  # noqa: F401  （保持包内导入顺序稳定）
