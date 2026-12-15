# PRD · 开发层 EARS 需求规格模板

> 将需求编译为可验证条款：强制 `REQ-<id>` + `MUST`/`SHALL` + 可测量阈值 + 覆盖正常与异常路径的 `GIVEN/WHEN/THEN` 场景。
> 本文件仅用于开发层可选启用，不替代运行层 `requirement.md`。

### REQ-01 规矩文件配置校验

When a project configures `[rules]` in `se.toml`, the loader SHALL validate every rule key against the closed vocabulary within `100` ms and reject unknown keys with exit code `1` or `ValueError`.

- **Normal Scenario**: GIVEN a valid `se.toml` with `enabled = ["constraints"]`, WHEN `load_config()` runs, THEN it returns a `Config` object with `rules.enabled == ("constraints",)`.
- **Exception Scenario**: GIVEN a `se.toml` with an unknown rule key `enabled = ["unknown"]`, WHEN `load_config()` runs, THEN it raises `ValueError` naming the invalid rule key.
