---
id: CHG-0001
change_id: CHG-0001-spec-snapshots
doc_type: proposal
status: frozen
owner: TheBland73
created: 2026-12-09
updated: 2026-12-09
depends_on: []
---
# 变更提案：规格快照与变更包（S12）

状态：现行 ｜ 校准基线：`b0125a2`

## 问题

`specs/README.md:6` 只列了 `openapi.json`、`test-baseline.txt`、`structure-exceptions.txt`、
`acceptance/` 与 `fixtures/`；而代码里已经有 48 个 `emit` 事件名、两套工作流模板和
可测量的回归时长，却没有对应的机器可校验快照。变更也没有状态机：改动只靠 PR 描述，
"评审通过"与"冻结后改一版"无法从仓库本身看出来。

## 目标

- `specs/events/events.json` 与 `specs/workflows/*.graph.json` 由脚本生成，`--check` 不一致即红；
- `docs/changes/` 提供五件套模板与 `tools/change_lock.py`，首个真实包 CHG-0001 走到 frozen；
- `specs/benchmarks/` 收四条真实指标，`tools/bench_check.py --check` 超容差即红；
- `specs/test-baseline.txt` 抬到当次收集数，`specs/structure-exceptions.txt` 的理由必须带
  当前实测行数（`tools/structure_audit.py` 新增 `exception-stale-reason`）。

## 非目标

- 不接 CI（A14 属 S20），本期只提供本地命令；
- 不改任何事件名、模板正文或前端 reducer；
- 不为凑数造证据：CHG 证据来自本次真实门禁与 pytest 运行。

## 影响面

- 模块：`tools/` 新增四个脚本；`specs/{events,workflows,benchmarks}/`；`docs/changes/`。
- 契约面：事件清单新增（只读投影）、路由与配置项不动、节点类型不动；模板正文仍是唯一源，
  投影只读（见 `docs/CONSTRAINTS.md`）。

## 替代方案与被否原因

- **只写文档、不写快照**：无法阻止事件名与模板漂移，门禁仍是人工记忆；
- **把投影放进 docs/**：文档扫描面会背生成物的债，且 `docs_check` 不校验哈希。

## 预估工时

9 人日，对应 `docs/refactor/plans/AGENT-BRIEF.md:58` 的 S12；关键路径为
模板/事件提取 → 测试 → 基准实测 → 证据与冻结。
