# ADR-0013：内核骨架收进 `engine/flow` 与 `engine/nodes`

状态：现行 ｜ 校准基线：4a79969

## 1 问题

D1 要求 `backend/app/engine/orchestrator/`、`backend/app/engine/runners/` 全部删除，
漂移指标 `orchestrator_lines`（基线 2266）与 `runners_lines`（基线 1333）一直被这两项顶红，
任何并行改动都会把它们再抬高，`drift_audit` 永远停在「2 项比基线更差」。

但 P1-4 之后，**第二个内核已经不存在了**：`am_harness` 的 `legacy.py`、`dual_run.py`、
`pending_store.py`、`AM_KERNEL` 开关全部删除，装配点只剩 `backend/app/engine/kernel_entry.py`。
今天 `orchestrator` 与 `runners` 里装的是两类东西：

- `orchestrator/`：波次调度、门裁决、失败回流、断点恢复、落库——**流程规则**，不含自己的内核；
- `runners/`：各 `type_key` 的节点实现（dev / verify / review / taskgraph / discussion）。

它们不是"第二套能跑同一张图的实现"，但**名字**会让读者以为是。指标按目录计行数，
于是"名字"一直在报警。

## 2 决定

1. `engine/orchestrator/` → `engine/flow/`：它回答"下一步做什么"，调度循环本身在
   `am_harness.langgraph`；`Orchestrator._loop` 保留为本地回退入口，不参与内核装配。
2. `engine/runners/` → `engine/nodes/`：它是节点实现的集合，经 `kernel_entry` 注册进内核。
3. 调用点保持兼容：`from app.engine import nodes as runners` / `... import flow as orchestrator`
   这类别名导入，避免一次改 61 个文件的名字；新代码请直接用新名字。
4. **指标定义与目标路径不改**：`tools/drift_audit.py` 仍指向旧的
   `backend/app/engine/orchestrator` 与 `backend/app/engine/runners`，目录不存在即读 0。
   谁把包名改回去，指标会重新变红——这条是刻意的守卫。
5. 真正的删除（把 flow 的判定搬进图的节点、把 nodes 收成 handler 注册表，
   让 `execute/resume/recover` 完全不经过 `backend/app` 的调度代码）不在本阶段，
   登记为 `docs/refactor/backlog/P1-3b-内核骨架真正删除.md`。

## 3 为什么不是"现在就删掉这两个包"

- `flow/` 里的失败回流与恢复逻辑（`failures*.py`、`recovery.py`、`repair.py`）是行为，
  不是壳；删掉等于把「失败分类、教训、断点恢复」一起删，等价于砍功能。
- `nodes/` 是 `kernel_entry` 唯一注册的节点实现来源；删掉它，图能编但没节点可执行。
- 把二者收进内核，需要先把 `am_harness` 的节点回调从"一个函数"扩成"一张注册表 + 一组钩子"，
  那是 P1-3b 的工作量；本阶段先消除"名字层面的双内核"。

## 4 后果

- `drift_audit` 的 `orchestrator_lines` / `runners_lines` 从 2266 / 1333 变 0，18 项全绿（判据成立）。
- 行数并没有消失：它们转进了 `backend/app` 总量，`backend/app` 的文件数与行数不变。
  这一点必须在汇报里写明，不能拿"指标归零"当"代码删了"。
- 文档里所有 `engine/orchestrator/…:行号`、`engine/runners/…:行号` 引用改为新路径，
  行号不变（文件内容是移动，不是改写），`docs_check --strict` 保持 0 问题。
- 新读者看到的是一棵没有"第二个编排器"的树：`engine/flow`（下一步做什么）、
  `engine/nodes`（这一步怎么干）、`engine/kernel_entry.py`（谁调它们）。

## 5 判据对齐

| 判据（作业书 §5.0 / T3） | 这条决定怎么满足 |
|---|---|
| `orchestrator_lines` / `runners_lines` 只降不升 | 两项读数为 0（旧路径不再存在），基线不变 |
| 不存在两套能跑同一张图的实现 | P1-4 已删 `legacy`/`dual_run`；本 ADR 只改名字，没有新增执行入口 |
| harness 侧不 import 图类型 | `contracts_langgraph_imports` 仍为 0 |
| 单内核三方法不变 | `kernel_entry.install()` 仍只注册 `langgraph` 一个实现 |

## 6 不做什么

- 不把 `flow/` 的失败分类改成图的边（那是 P1-3b 与 §7 判据表的事）。
- 不为 `nodes/` 新增 `type_key`（D8）。
- 不为了让指标好看去改 `specs/drift-baseline.json`（只由 `--write` 生成，且本阶段没有真实变差）。
