---
updated_at: 2026-12-15T12:30:00Z
branch: feat/orders-idempotency
---

# HANDOFF · 会话交接单

## 压缩上下文

- 当前分支：`feat/orders-idempotency`，`REQ-01` 设计与黑盒探针已冻结。
- 关键指针：[DECISIONS.md](DECISIONS.md)、[CONTEXT.md](CONTEXT.md)、[PRD.md](PRD.md)

## 已定与未决项

- **已定**：采用单库唯一索引方案（`D-001`）。
- **未决**：无；待执行 `TASKS.md` 中 `1.1` 与 `1.2`。

## 下一步

1. 运行 `uv run se check-rules --root examples/rules/v2-selective` 核验规矩文件；
2. 按 `TASKS.md` 实现 `1.1` 并生成最新 `EVIDENCE.md`。
