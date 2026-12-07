状态：待办 ｜ 校准基线：`99269bc`

# W5-05 双写一致性窗口（检查点 vs 待决表）

## 现在卡在哪

门挂起时有两份落盘，且是**两个独立连接**写的：

- 检查点：`packages/py/harness/src/am_harness/langgraph.py` 里的 `AsyncSqliteSaver.from_conn_string(...)`，每个方法调用各开一次；
- 待决索引：当时的 `packages/py/harness/src/am_harness/pending_store.py` 第 142 行的 `_connect()`（该文件已在 P1-4 删除），同样用完即关。

顺序是先写检查点（`interrupt` 时由 saver 落盘）、再 `PendingStore.save`。极端崩溃窗口（写完检查点、还没写待决表）会留下"检查点里有挂起的 thread、索引里没有这条门"的状态。

## 为什么非做不可

跨进程续跑的入口就是待决索引（`resume` 先查内存、再 `load(gate_id)`）。索引缺行 = 门永远停在 `waiting_human`，人工裁决无法送达，只能重建 run。

## 怎么做

按代价从低到高，三选一：

1. **补偿扫描（最省）**：`recover(run_id)` 时若检查点里有挂起 thread、索引里没有对应行，就重建索引行（gate_id 可从 payload 还原）。
2. **同连接写**：把待决表的写入并进 saver 的连接（同一个 sqlite 文件、同一事务）。代价是要接管 `from_conn_string` 的连接生命周期。
3. **先索引后检查点**：调换顺序，让索引先落，检查点后落；崩溃窗口变成"索引有行、检查点没有"，此时 `resume` 会因为找不到 thread 而报错——但报错比静默挂起好排查。

## 验收

- 加一条故障注入用例：在 `PendingStore.save` 之前抛异常，`recover()` 之后必须能自愈（方案 1）或明确报错（方案 2/3），不能静默留下悬空门。
- `pytest packages/py/harness/tests -q` 通过；`backend/tests/test_harness_resume.py` 通过。

## 不做

- 不引入分布式事务或 WAL 之外的一致性机制（单机 sqlite，代价不值）。
- 不改 `AsyncSqliteSaver` 的内部实现。

## 风险

方案 1 的"重建"若 gate_id 生成口径变了（`_gate_id` 在 `langgraph.py:214` 有"配置优先、否则稳定键"两条路径），重建出的 id 会与人工裁决时传的不一致，等于重建了个新门。选方案 1 时必须先把 gate_id 口径固定成"配置里有就用配置"这一条。

## 工单附加（照 `docs/guides/04-single-task-workflow.md` 执行）

### 开工前必读

- `docs/guides/03-工程约定.md`（全局不变量）
- `docs/guides/04-single-task-workflow.md`（开场块、命令表、收尾清单）
- 本题相关文件：

  - `packages/py/harness/src/am_harness/pending_store.py`
  - `packages/py/harness/src/am_harness/langgraph.py`
  - `packages/py/harness/tests/`（故障注入用例）

只读这些。要读别处先说明理由（一行即可），读完立刻回到主题。

### 本题红线

- 不引入分布式事务或 WAL 之外的一致性机制
- 不改 `AsyncSqliteSaver` 的内部实现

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
| `pytest packages/py/harness/tests -q` | 全绿 |
| `python -m mypy packages/py` | Success（tests 目录已排除） |
| `python -m ruff check packages/py` | All checks passed |
| `lint-imports` | 3 kept / 0 broken |
| `cd backend; python -m pytest tests/test_harness_resume.py -q` | 全绿 |

回报里要写：选了三种方案里的哪一种、为什么、gate_id 口径是否已固定。
