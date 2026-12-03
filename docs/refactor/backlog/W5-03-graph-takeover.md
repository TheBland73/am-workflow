状态：待办 ｜ 校准基线：`99269bc`

# W5-03 整图接管（`run_graph` + 整图恢复）

## 现在卡在哪

两件事只做了一半：

- **并发**：`packages/py/harness/src/am_harness/langgraph_graph.py` 的 `run_graph(spec, node_impl, max_parallel=4)` 已经能按依赖扇出（`Send` + reducer），但它只被 `tools/dual_run.py` 的双跑对账用到，**后端调度没走它**；
- **恢复**：`packages/py/harness/src/am_harness/langgraph.py` 的 `resume` 只恢复"门节点所在的 thread"，多节点图的整体重放仍归 `backend/app/engine/orchestrator/` 的 `_loop`。

后果：`AM_HARNESS=langgraph` 打开后，图执行仍是后端逐节点驱动，LangGraph 只承担"单节点 + 门"的角色。LangGraph 的 super-step、检查点回放能力没有真正用上。

## 为什么非做不可

这是换芯的第 5 步、也是唯一还没动的大块。不接管整图，"内核可替换"始终是半句话——真正的调度语义仍绑在自研循环上。

## 怎么做

1. 先在读侧对齐：`backend/app/engine/run_spec.py` 已经产出与契约 `GraphSpec` 同构的 dict，`harness.execute` 的入参可以直接用它。
2. 加一个"整图执行"入口（建议 `LangGraphHarness.execute_graph(spec, node_impl)`），内部复用 `run_graph`；`GraphRunResult` 的 `order`/`halted`/`results` 映射回后端的节点状态与事件。
3. 后端加开关 `AM_HARNESS_GRAPH=1`：打开时 `orchestrator` 把整个 run 交给 harness，关闭时走今天的逐节点路径（两条路必须能共存，灰度可回滚）。
4. 恢复语义：整图模式下 `resume` 用检查点回放整图，而不是只重编译门子图；`W5-02` 的身份还原是这条的前置。

## 验收

- `tools/dual_run.py` 的对账从"两条内核"扩展到"整图 vs 逐节点"，同一 run 的节点顺序、波次成员、每节点结果哈希全部一致。
- 黄金用例四条（`backend/tests/test_golden_path.py`）在 `AM_HARNESS_GRAPH=1` 下也全绿。
- `pytest packages/py/harness/tests -q`、`cd backend; pytest -q` 全绿；`openapi_snapshot --check` 112 path。

## 不做

- 不在这一步改后端的事件模型（`EventType` 与 45 个事件名）——整图模式要发同样的事件，只换驱动方式。
- 不引入 `Checkpointer` 之外的 LangGraph 生态包（`langgraph-checkpoint-postgres` 之类），先把 sqlite 走通。

## 风险

最大风险是**两套恢复语义打架**：整图模式的检查点与后端的 `node_attempts` 收据会各记一份"跑到哪了"。上线前必须先定义"谁是权威"（建议：整图模式下以检查点为准，`node_attempts` 降为审计日志），否则重启后会重复执行已完成的节点。

## 工单附加（照 `docs/guides/04-single-task-workflow.md` 执行）

### 开工前必读

- `docs/guides/03-工程约定.md`（全局不变量）
- `docs/guides/04-single-task-workflow.md`（开场块、命令表、收尾清单）
- 本题相关文件：

  - `packages/py/harness/src/am_harness/langgraph_graph.py`
  - `packages/py/harness/src/am_harness/langgraph.py`
  - `backend/app/engine/harness_bridge.py`
  - `backend/app/engine/orchestrator/scheduling.py`

只读这些。要读别处先说明理由（一行即可），读完立刻回到主题。

### 本题红线

- 不改事件模型（整图模式要发同样的事件，只换驱动方式）
- 不引入 `langgraph-checkpoint-*` 之外的生态包
- 不要在没定义「谁是恢复权威」之前动恢复路径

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
| `python tools/dual_run.py --limit 5` | 整图与逐节点对账一致 |
| `cd backend; python -m pytest tests/test_golden_path.py -q` | `AM_HARNESS_GRAPH=1` 下四条全绿 |

回报里要写：开关名、两套恢复语义怎么共存、对账比了哪几个哈希。
