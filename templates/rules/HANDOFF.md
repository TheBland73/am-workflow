---
updated_at: 2026-12-15T12:00:00Z
branch: feat/<no>-<slug>
---

# HANDOFF · 跨会话交接单模板

> 将会话上下文压缩、未决项与下一步指针落盘，解决智能体跨会话无记忆问题；仅存指针与客观状态，不存模型推测。

## 压缩上下文

- 当前分支与基准：`<branch>`，基于 `upstream/main`
- 关键索引：[DECISIONS.md](DECISIONS.md)、[CONTEXT.md](CONTEXT.md)、`PROGRESS.md`

## 已定与未决项

- **已定**：<已完成事项与对应提交/验证命令>
- **未决**：<待确认问题、触发条件与复查人>

## 下一步

1. 读取目标文件与 `PROGRESS.md` 末尾记录；
2. 执行 `<下一条具体验证或开发命令>`。
