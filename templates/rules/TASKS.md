# TASKS · 开发层任务 DAG 模板

> 开发层规矩文件（复数全大写），禁止与运行层 `runs/<run-id>/artifacts/task.md`（单数小写）混用。
> 每行摘要 20–35 字，行内注释固定携带 `id` / `deps` / `scope` / `req` / `cp`。

## Phase 1

- [ ] 建立规则配置结构与校验规则 <!-- id: 1.1; deps: -; scope: src/se/config/__init__.py; req: REQ-01; cp: cp-1.1 -->
- [ ] 实现规矩文件模板加载与契约校验 <!-- id: 1.2; deps: 1.1; scope: src/se/contracts/__init__.py; req: REQ-02; cp: cp-1.2 -->
