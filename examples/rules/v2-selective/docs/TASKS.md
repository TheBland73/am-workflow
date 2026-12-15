# TASKS · 开发层任务 DAG

## Phase 1

- [ ] 新增订单幂等键存储字段与约束 <!-- id: 1.1; deps: -; scope: src/app/orders.py; req: REQ-01; cp: cp-1.1 -->
- [ ] 补齐冲突返回 409 的黑盒验收脚本 <!-- id: 1.2; deps: 1.1; scope: tests/test_orders.py; req: REQ-01; cp: cp-1.2 -->
