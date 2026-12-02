# 任务清单：AM-Workflow W1

- [ ] 实现运行创建与快照接口 <!-- id: T1; deps: ; design-section: 4; test-cases: TC-01; assignee: dev; wave: 1; status: pending -->
- [ ] 实现事件总线与 SSE 推送 <!-- id: T2; deps: ; design-section: 3; test-cases: TC-02; assignee: dev; wave: 1; status: pending -->

## 说明

两个任务无相互依赖，可同波并行；验证节点在两者完成后统一运行
`python -m unittest discover -s . -p "test_*.py"`。
