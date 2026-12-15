# v2 角色变体示例包（默认不加载）

本目录展示 Issue #144 定义的独立角色变体与角色包机制（D-105 / D-106）：

- `reviewer-strict`：基于 `reviewer`（`executor: direct`），以 `prompt_mode: append` 追加边界条件与回归核对要求，继承输入切片与 `output.schema.json`。
- `coder-python`：基于 `coder`（`executor: cli`），替换专长提示词，继承默认 `harness`、`capabilities` 与输出契约。

默认配置下仓库仅加载 `roles/` 下的七个基础角色，不会混入本目录。要在某项目启用，请在项目根目录 `se.toml` 加入 `se.example.toml` 中的 `[roles]` 配置片段。
