# refs · 示例项目工作流细则

## 1. 适用范围

本专题补充开发层变更包与验收流程的命令细节。

## 2. 核验步骤

1. 先运行 `uv run se check-rules --root examples/rules/v2-selective`。
2. 再校验测试与门禁退出码均为 `0`。
