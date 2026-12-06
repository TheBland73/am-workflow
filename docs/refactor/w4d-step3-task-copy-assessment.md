# W4 第 3 步：`plan_commit` 里 PlanTask→Task 的那次复制，现在能不能删

状态：草稿 ｜ 校准基线：`38a4d6c`

> **证据件。** 删 `plan_commit` 复制前的现场评估，数据可作为 P0 依据，结论不外推。

**结论：不能删。** 这次复制不是"多一份缓存"，它同时是**执行期唯一可写状态表**的初始化：
删掉它以后，`Task` 只能靠读时从文档回填，而文档只装得下六列内容（没有 `wave`、没有
`node_key`、没有 `phase`、写不出 `running`/`failed`），同时还有 22 处直接 SQL 读、
3 处构造、1 处 SQL 聚合不经过任何读入口。下面是逐点的测量。

## 一、被评估的那段代码

`backend/app/engine/plan_commit.py:269-286` 在提交计划的同一个事务里，把每行
`PlanTask` 复制成一行 `Task`：

- `backend/app/engine/plan_commit.py:271-277`——`task_uid`/`title`/`deps_json`/
  `design_section`/`test_cases_json`，这几列文档也能表达；
- `backend/app/engine/plan_commit.py:278-281`——`assignee_json={"role_key": …,
  "phase": <section title>}`，`phase` 是计划分节的**中文标题**，文档里没有；
- `backend/app/engine/plan_commit.py:282`——`node_key=node_key_of(uid)`，由
  `normalize_node_key(row.node_key, row.role_key)` 算出，两个入参都是 `PlanTask`
  的列，文档里只剩 `role_key`；
- `backend/app/engine/plan_commit.py:283`——`wave=waves.get(uid, 1)`，来自
  `compute_waves(deps_map)`（`backend/app/engine/plan_commit.py:197-198`）；
  `render_task_doc` 不写 `wave`，`parse_tasks` 读回来是 `0`；
- `backend/app/engine/plan_commit.py:284`——`status="pending"`，而文档的勾选框只能
  表达 `pending` / `done` 两态（见 `backend/app/engine/doc_render.py:50-66`，一律渲染
  `- [ ]`）。

同一事务里有 `materialize_task_doc`（`backend/app/engine/plan_commit.py:93-139`），
提交末尾在 `backend/app/engine/plan_commit.py:427` 首次渲染文档——也就是说**文档和
复制是同一次提交的两半**，删掉一半以后另一半照旧存在，不会报错，只会悄悄少数据。

## 二、文档装不下、只能留在库里的四列

| 列 | 谁在写 | 为什么不能进文档 |
| --- | --- | --- |
| `status` | 执行期各节点 | 会变 `running`/`failed`/`skipped`，`render_task_doc` 只有 `[ ]`/`[x]` |
| `wave` | `compute_waves` | 由依赖图算出，`render_task_doc` 不渲染，`parse_tasks` 读回 `0` |
| `node_key` | `normalize_node_key` | 依赖 `PlanTask.node_key` 与 `role_key`，文档只留 `assignee` |
| `assignee_json["phase"]` | `plan_commit` 的分节标题 | 文档只有 `assignee: <role_key>` |

## 三、删掉复制后读不到数据的具体调用方

> 行号基线是取证时的 `38a4d6c`。其中 `engine/orchestrator/failures.py` 与 `engine/node_actions.py` 已由 `0f26674` 按职责拆分，本节涉及这两份文件的 4 处已重锚到拆分后的位置（`failures_tasks.py`、`failures_review.py`、`node_actions.py`），结论不变。

### A. 写回点（删掉复制后写入变 no-op，执行态永远停在文档的 `[ ]`）

| 站点 | 做什么 | 症状 |
| --- | --- | --- |
| `backend/app/engine/runners/common.py:61-69` | `_mark_task` 把任务置 done/failed | dev 跑完了任务还是"未完成" |
| `backend/app/engine/node_actions.py:106-127` | `_sync_task_status` 把节点状态同步进任务 | 跳过/重跑后任务状态不再跟着变 |
| `backend/app/engine/orchestrator/failures.py:218-226` | 评审驳回，目标任务回 `pending`（`:223` 的 `_revert_tasks`） | 返工后任务仍显示 done |
| `backend/app/engine/orchestrator/failures_review.py:38-48` | 人工回退，目标任务回 `pending`（`rework_review`） | 同上，人工干预失效 |
| `backend/app/engine/roles/support.py:390-398` | 应用快照的 `tasks` 段 | 快照恢复不再恢复任务 |
| `backend/app/engine/roles/support.py:447-450` | `Task.node_key in victims and status=="done"` 批量回 pending | 作废下游时一条都改不到 |
| `backend/app/api/tasks.py:41-62` | `POST /runs/{id}/tasks` 建任务 | 建完就丢；`:46-47` 的查重永远不命中 |
| `backend/app/api/tasks.py:65-88` | `PATCH` 改任务 | 改完就丢 |
| `backend/app/api/tasks.py:91-106` | `DELETE` 删任务 | `:94-100` 查不到行 → 一律 404 |

### B. 直接 SQL 读（不走 `doc_read` 就是空结果）

| 站点 | 读什么 | 症状 |
| --- | --- | --- |
| `backend/app/engine/runners/taskgraph.py:80-91` | `expand` 的执行图来源就是 Task 行 | 直接 `NodeFailureError("没有可展开的任务")`，**整条执行链断在这里** |
| `backend/app/engine/runners/taskgraph.py:43-53` | `parse` 的差异比对（删/改判定） | 每次解析都当全新任务重建 |
| `backend/app/engine/runners/review.py:50-64` | 评审 prompt 的任务清单与验收项 | 评审收到"（没有任务）"，等于盲评 |
| `backend/app/engine/runners/common.py:44-58` | `_task_row` 读自己任务的验收项与角色 | dev 节点拿不到验收标准 |
| `backend/app/engine/orchestrator/failures_tasks.py:62-84` | `_nodes_for_targets` 用 `Task.node_key` 把任务 uid 映射到节点 | 只能退回 `dev_<uid>` 猜，配了自定义 `node_key` 就找不到 |
| `backend/app/engine/roles/support.py:185-188` | `task_rows`（角色层看板） | 角色看不到自己挂了哪些任务 |
| `backend/app/engine/roles/mounts.py:41` | 用 `support.task_rows` 过滤 `node_key` | 误报 `mount_forbidden` 之类的挂载问题 |
| `backend/app/engine/analytics.py:100-116` | SQL 聚合 `count(*)` 按 status | 统计页 total/done 归零；改成读文件就是 N 个 run 读 N 次盘 |
| `backend/app/api/group_meetings/plan.py:24-38` | 组会页的任务表（含 `acceptance`/`node_key`） | 组会页任务区空白 |
| `backend/app/api/tasks.py:34-38` | `GET /runs/{id}/tasks` | 任务页空列表 |
| `backend/app/api/tasks.py:24-31` | `_rewave` 用 `Task.deps_json` 重算 wave | 依赖校验失去依据 |

### C. 已经迁移、不再挡路的

| 站点 | 现在怎么读 |
| --- | --- |
| `backend/app/api/runs/crud.py:81-93` | 库行拍平成 dict，出事务后交给 `doc_read.task_rows` |
| `backend/app/api/runs/crud.py:167-168` | `snapshot["tasks"] = list(doc_task_rows(run_id, db_tasks))` |

`docs/` 与 `packages/py/**` 不碰 `Task`；`backend/app/api/plans/**` 读的是 `PlanTask`，
复制删不删都与它无关。

## 四、最短可删路径（每一步都能单独跑全量）

1. 把 A 类九个写回点改成"写 `Node`/`NodeAttempt`，任务状态读时合成"，`Task` 只当投影；
2. `expand` 的图来源（`backend/app/engine/runners/taskgraph.py:80-91`）改成
   `doc_read.task_rows`，顺带把 `node_key` 落到 `Node.config_json` 或文档的
   `node-key:` 元信息里；
3. B 类读点逐个换成 `doc_read.task_rows`，`analytics.task_counts` 改成按 run 聚合；
4. `POST/PATCH/DELETE /runs/{id}/tasks`（`backend/app/api/tasks.py:41-106`）改成
   走 `FileDocStore.patch` 改文档——这是"文档即事实源"真正落地的那一步；
5. 以上全部到位后，`backend/app/engine/plan_commit.py:269-286` 才能删，删的时候
   `materialize_task_doc` 必须已经承担 `wave`/`node_key`/`phase` 的落地（否则第 2 步
   的 `expand` 没有图可展）。

## 五、这份测量怎么来的

```
cd backend
git grep -n "query(Task)" app | wc -l      # 22
git grep -n "Task(" app | wc -l            # 3（plan_commit / taskgraph / api/tasks）
git grep -n "Task.status" app/engine/analytics.py   # 1 处 SQL 聚合
```

26 处 `Task` 站点分布在 12 个文件里；逐个读实现确认"是读内容、是写执行态、还是两者
都有"，据此分成 A/B/C 三类。第 2 步新增的 `backend/app/engine/doc_read.py:73` 已经把
"内容取文档、执行态取库"的规则写好，A 类九个站点就是它下一步要消化掉的对手。
