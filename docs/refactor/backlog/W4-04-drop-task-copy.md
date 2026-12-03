状态：待办 ｜ 校准基线：`99269bc`

# W4-04 删 `plan_commit` 的 `PlanTask → Task` 复制

## 现在卡在哪

提交计划时把 `PlanTask` 的每一行复制成一条 `Task`，连 `Node.config_json` 里也复制了一份：

- `backend/app/engine/plan_commit.py:269-286`：`for row in rows: s.add(Task(...))`，把 `task_uid`/`title`/`deps_json`/`design_section`/`test_cases_json`/`assignee_json`/`node_key`/`wave`/`status` 各抄一遍；
- `backend/app/engine/plan_commit.py:289` 起：`dev_{uid}` 节点的 `config_json` 里再放 `task_uid`/`task_title`/`design_section`。

于是同一条任务有四处说法：`PlanTask` 行、`Task` 行、`task.md`、节点 `config_json`。四者靠复制保持一致，任何一处改动都要人肉同步。

## 为什么非做不可

这是 W4「文档即事实源」的终点。不删复制，前面三个任务（`W4-01`…`W4-03`）就只是"多了一层优先读"，复制仍在，漂移仍会产生。

## 怎么做

按顺序，缺一不可：

1. `W4-01` 完成（展开读文档）；
2. `W4-02` 完成（波次/指派能写进文档）；
3. `W4-03` 完成（除聚合外的读点都文档优先）；
4. 再把 `plan_commit.py:269-286` 的 `Task` 复制删掉，只留 `Node` 行与文档写入（`materialize_task_doc` 已经在 design 之后、`orchestrator.start` 之前调用）；
5. 节点 `config_json` 里的 `task_title`/`design_section` 去留另议——它们是"节点自带的任务摘要"，属于运行期快照，可以留，但要在 docstring 里写清"这是快照不是事实源"。

## 验收

- `pytest -q` 通过，且**任务相关用例一个都不许删**；`test_golden_path.py` 的四条黄金用例全绿。
- `test_task_doc_consistency.py`（提交后三方零漂移）必须仍为绿——它现在断言 `plan_acceptance == 0 and doc_acceptance > 0`，删完复制后这条断言要跟着改。
- 端到端实跑一次（mock provider + `scripts/e2e_demo.py --auto`），`tools/doc_drift.py --run <id>` 漂移 0。

## 不做

- 不删 `PlanTask` 表本身（计划阶段没有 run，文档无从落地；它是计划期的事实源）。
- 不把 `PlanTask` 与 `Task` 合成一张表——那要迁移历史数据，收益不值。

## 风险

删复制后，任何仍从 `Task` 行取数的路径会**静默少数据**（不是报错）。验收里必须有一条"全仓 `query(Task)` 只剩写路径"的检查，否则会漏。

## 工单附加（照 `docs/guides/04-single-task-workflow.md` 执行）

### 开工前必读

- `docs/guides/03-工程约定.md`（全局不变量）
- `docs/guides/04-single-task-workflow.md`（开场块、命令表、收尾清单）
- 本题相关文件：

  - `backend/app/engine/plan_commit.py`
  - `backend/tests/test_task_doc_consistency.py`
  - `backend/tests/test_golden_path.py`

只读这些。要读别处先说明理由（一行即可），读完立刻回到主题。

### 本题红线

- 不许删任何任务相关用例；删断言要单独说明为什么
- 不许在 `W4-01`~`W4-03` 未完成时动这一步
- 不要顺手改 `PlanTask` 表结构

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
| `cd backend; python -m pytest -q` | 全绿，`test_golden_path.py` 四条全过 |
| `python tools/doc_drift.py --limit 20` | 提交后三方零漂移 |

回报里要写：删掉的复制行号、`test_task_doc_consistency.py` 的断言怎么改的。
