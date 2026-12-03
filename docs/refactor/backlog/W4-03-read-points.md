状态：已完成 ｜ 校准基线：`21a1ecd`

# W4-03 余下读点改成文档优先

## 现在卡在哪

`GET /api/runs/{run_id}/tasks` 与四处决策读点已经文档优先，但全仓还有 11 处直接 `query(Task)`，它们仍在"按库说话"（行号为 `99269bc` 时的位置）：

| 位置 | 用途 | 是否要改 |
|---|---|---|
| `backend/app/api/tasks.py:61` | `_rewave` 算波次 | 要（改完才能删复制） |
| `backend/app/api/tasks.py:230-311` 六处 | 端点内的存在性判断与写回 | 读侧已走 `task_rows`，这些是写路径，保留 |
| `backend/app/api/runs/crud.py:81` | run 详情里的任务摘要 | 要 |
| `backend/app/api/group_meetings/plan.py:26` | 组会计划落任务 | 要 |
| `backend/app/engine/analytics.py:104` | 任务状态分布聚合 | 要（但可延后，见"不做"） |
| `backend/app/engine/runners/common.py:57`、`:77` | `_task_row` / 状态写回入口 | 部分（写回已加，读要改） |
| `backend/app/engine/runners/review.py:53` | 评审取任务 | 要 |
| `backend/app/engine/roles/support.py:188`、`:194`、`:205`、`:420`、`:480` | 角色看板 / 快照 / 下游失效 | 要 |
| `backend/app/engine/node_actions.py:106` | 任务动作 | 要 |
| `backend/app/engine/orchestrator/failures.py:21`、`:39`、`:55` | 返工与回退 | 已用 `_doc_statuses`，但取行仍从库，可整段换 `task_rows` |

## 为什么非做不可

`W4-04` 的 2 号前置。只要还有读点从库行出发，删掉 `Task` 复制就会有功能直接空掉。

## 怎么做

1. 由低风险到高风险逐个改：`runners/review.py` → `roles/support.py` → `node_actions.py` → `failures.py` → `api/runs/crud.py` → `api/group_meetings/plan.py` → `api/tasks.py` 的 `_rewave`。
2. 统一模式：`rows = s.query(Task)...; merged = task_rows(run_id, rows)`，之后只用 `merged` 的 dict 字段。写路径（改库）留在原处，但写完要 `_write_status_back`（`backend/app/engine/runners/common.py` 已有）。
3. 每改一处就跑它自己的测试文件，别等全量。

## 验收

- 每处改动配一条"文档与库不一致时以文档为准"的用例；`cd backend; pytest -q` 通过且用例数只增不减。
- `ruff check app tests` 零条；`structure_audit --strict` 0 失败 / 1 警告。
- 改完后 `grep -rn "query(Task)" backend/app` 的剩余项必须全部是"写路径/存在性判断"，并在 PR 正文里逐条说明理由。

## 不做

- **不改 `analytics.py:104` 的聚合方式**（那是 `GROUP BY Task.status` 的 SQL 聚合，换成 Python 归并会改变大 run 的性能曲线）。它的正确解法是"执行态写回已经保证库与文档一致"（`SetStatus` 写回那条链），而不是把聚合搬到 Python。
- 不动 `api/tasks.py` 六处写路径的存在性判断——它们是"文档先写、库后写"的回滚依据。

## 风险

改 `roles/support.py:420`、`:480` 两处会影响快照回滚与下游失效范围，这两处已有 `test_doc_status_writeback` 覆盖，改完先跑它。

## 已有半成品（接手前先看）

`GET /runs/{run_id}/tasks` 这条读点（本单列表里的 `backend/app/api/tasks.py`）已经改完了，只是没提交，存在 `git stash` 里：

- 栈里那条记录：`git stash list` 找 `w4j: list_tasks 文档优先（4 例已过，待并入 W4-03）`，用 `git stash pop` 取回（若栈顶就是它，直接 `git stash pop`）。
- 取回后会有两个文件：`backend/app/api/tasks.py`（`list_tasks` 改成 `task_rows(run_id, rows)` 优先、库里没有就走库）与 `backend/tests/test_tasks_list_doc.py`（4 例）。
- 先跑 `cd backend; python -m pytest tests/test_tasks_list_doc.py -q` 确认 4 例仍过，再从 `runners/review.py` 开始改剩下的。
- 别重写这一处：`list_tasks` 的返回结构已经和文档列对齐，重复实现会引入第二套字段名。

## 工单附加（照 `docs/guides/04-single-task-workflow.md` 执行）

### 开工前必读

- `docs/guides/03-工程约定.md`（全局不变量）
- `docs/guides/04-single-task-workflow.md`（开场块、命令表、收尾清单）
- 本题相关文件：

  - 按表格分组读，不要一次全改：`backend/app/engine/roles/support.py` 一组、`backend/app/engine/runners/{review,common,node_actions}.py` 一组、`backend/app/api/{tasks,crud,group_meetings}.py` 一组
  - `backend/app/engine/orchestrator/failures.py`

只读这些。要读别处先说明理由（一行即可），读完立刻回到主题。

### 本题红线

- 不改 `backend/app/engine/analytics.py` 的 SQL 聚合（那是另一条链）
- 不动 `api/tasks.py` 里六处写路径的存在性判断
- 一轮只改一组文件；改完就跑该组的测试，别攒到最后

### 禁止

- 不通读项目、不重排无关代码、不"顺手修一个小问题"
- 不 push、不开 PR、不合并（交付到本地分支即可）
- 不改 `specs/openapi.json`（除非本题就是改对外契约）

### 交付时允许改的两处

这两处不受「只改开工前必读列出的文件」限制，收尾时必须一起改：

1. `specs/test-baseline.txt` —— 跑 `python tools/test_count_guard.py --update` 把数字抬到当前真实值（只增不减）。
2. **本工单文件自己的首行状态** —— 把 `状态：待办 ｜ 校准基线：<旧 sha>` 改成 `状态：已完成 ｜ 校准基线：<本轮合并后的短 sha>`。

改完这两处，再跑一次 `python tools/docs_check.py --strict`，确认 0 问题。

### 验收

| 命令 | 期望 |
|---|---|
| `cd backend; python -m pytest -q` | 全绿 |
| `git grep -n "query(Task)" -- backend/app` | 剩余项全部是写路径/存在性判断，并在回报里逐条说明 |

回报里要贴 `query(Task)` 的剩余清单与理由。
