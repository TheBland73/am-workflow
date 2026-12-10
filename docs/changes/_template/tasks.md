---
id: CHG-0000
change_id: CHG-0000-slug
doc_type: tasks
status: draft
owner: <owner>
created: 2026-12-09
updated: 2026-12-09
depends_on: []
wave: 1
---
# 变更任务：<标题>

状态：现行 ｜ 校准基线：`b0125a2`

`scope` 写清这个任务允许改的路径；超出范围先改提案。冻结后任务表也进 SHA 锁
（见 `tools/change_lock.py:1`），不许事后加任务。

| task_id | parent | deps | scope | req | done_when |
| --- | --- | --- | --- | --- | --- |
| T1 | — | — | tools/、specs/ | REQ-01 | 对应命令退出 0 |
| T2 | T1 | T1 | backend/tests/ | REQ-01 | 用例覆盖 AC-01 |

## 不在本包内

列出被排除但容易顺手改的项，写清归属批次或另开提案。
