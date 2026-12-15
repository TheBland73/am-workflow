# v1-minimal 示例：未开启 v2 可选规矩文件（100% 兼容 v1）

本目录演示不配置 `[rules]`（或将 `[rules].enabled` 保持为空数组 `[]`）的旧项目配置：

- `se.toml` 中不启用任何可选规矩文件；
- `uv run se check-rules --root examples/rules/v1-minimal` 返回退出码 `0`（零报错，零强制迁移）；
- 现有 `se run` 流程与 `runs/<run-id>/artifacts/` 9 类运行层产物契约行为完全保持 v1 原状。
