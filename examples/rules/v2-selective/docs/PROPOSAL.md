# PROPOSAL · 订单扣减幂等性变更提案

## Why

并发下单时重复扣减库存缺乏幂等键约束，需要通过前置规矩校验在开发阶段封堵接口边界漏洞。

## What Changes

- 为订单创建接口补充幂等键校验规则与黑盒探针；
- 启用 `PRD.md`、`DESIGN.md`、`TASKS.md`、`TEST.md` 与 `EVIDENCE.md` 开发层约束。

## Capabilities

- 同一幂等键重复提交在 50 ms 内返回同一订单号与状态码 `200` / `409`。

## Non-Goals

- 本期不做跨库分布式事务协调；
- 本期不改动运行层 `runs/<run-id>/artifacts/` 输出结构。
