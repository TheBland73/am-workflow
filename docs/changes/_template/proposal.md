---
id: CHG-0000
change_id: CHG-0000-slug
doc_type: proposal
status: draft
owner: <owner>
created: 2026-12-09
updated: 2026-12-09
depends_on: []
---
# 变更提案：<标题>

状态：现行 ｜ 校准基线：`b0125a2`

模板用法：复制 `_template/` 为 `CHG-xxxx-<slug>/`，五件套填完、`status` 推进到
`approved` 后，用 `tools/change_lock.py --freeze` 冻结。状态机与字段清单见
`docs/refactor/plans/04-过程资产.md:186`。

## 问题

写清现场：哪条命令/哪个页面/哪份日志暴露了问题，带可复跑的路径与行号。
没有现场证据的问题不许开工。

## 目标

一句话结论，后面列可执行约束（改哪些文件、加哪条门、退出码是什么）。

## 非目标

明确不做什么，防止评审时把范围越拉越大。

## 影响面

- 模块：<要改的目录/文件>
- 契约面：配置项 / 事件 / 节点类型 / 路由分别是改、加还是不动（见 `docs/CONSTRAINTS.md`）。

## 替代方案与被否原因

至少一个。写清否掉的硬理由，否则下次还会被提出来。

## 预估工时

<人日>，关键路径与依赖包写在这里。
