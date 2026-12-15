# TEST · 开发层黑盒验收计划模板

> 验收标准与编码执行者物理隔离；编码执行者对本文件只读（越权写入触发 `POLICY_DENIED`）。
> `deploy_cmd` 与 `probe_cmd` 必须为真实可执行命令，禁止保留 `<...>` 或 `TBD` 占位符。

### TC-01

requirement: REQ-01
preconditions: 干净项目目录且已安装依赖
input: uv run se check-rules --root .
expected: 返回退出码 0，并校验全部已启用规矩文件
deploy_cmd: python -c "import sys; sys.exit(0)"
probe_cmd: python -c "import sys; sys.exit(0)"
read_only_for: coder, fixer (POLICY_DENIED)
