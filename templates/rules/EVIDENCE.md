---
signed_by: deterministic-e2e-verifier
---

# EVIDENCE · 机器签发证据回执模板

> 禁止使用模型主观自述替代命令输出；仅采信确定性校验器签发的退出码、SHA-256 指纹与探针结果。

## 命令与退出码

- command: `uv run pytest -q`
- exit_code: 0

## 产物校验与指纹

- artifact: `templates/rules/EVIDENCE.md`
- sha256: `0000000000000000000000000000000000000000000000000000000000000000`

## 探针与可观察结果

- probe: `uv run se check-rules` -> `OK`（退出码 `0`）
