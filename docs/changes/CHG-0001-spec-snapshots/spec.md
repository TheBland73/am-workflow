---
id: CHG-0001
change_id: CHG-0001-spec-snapshots
doc_type: spec
status: frozen
owner: TheBland73
created: 2026-12-09
updated: 2026-12-09
depends_on: []
spec_version: 1
acceptance_ref: specs/acceptance/sdlc_v1.json
---
# 变更规格：规格快照与变更包（S12）

状态：现行 ｜ 校准基线：`b0125a2`

`acceptance_ref` 指向仓库现有验收清单：本变更不新增产品 AC，只要求它继续通过；
本包自己的 AC 用于约束四个新校验器。

## ADDED

| 需求 | 行为 | AC |
| --- | --- | --- |
| REQ-01 | `tools/events_snapshot.py --check` 双向比对 `emit` / transport 事件名与 `specs/events/events.json` | AC-01 |
| REQ-02 | `tools/graph_spec_snapshot.py --check` 比对 `templates/*.json` 与 `specs/workflows/*.graph.json` 的 `graph_hash` | AC-02 |
| REQ-03 | `tools/change_lock.py --freeze` 只在 approved 五件套齐全时写 `lock.json`；`--verify` 改一字节即 1 | AC-03 |
| REQ-04 | `tools/bench_check.py --check` 用最近三次 p50 与基线比，超 `tolerance_pct` 即 1 | AC-04 |
| REQ-05 | 结构例外理由必须含「实测 <当前行数> 行」，余量 > 5 行报 `exception-slack` | AC-05 |

## MODIFIED

| 需求 | 原行为 → 新行为 | AC |
| --- | --- | --- |
| REQ-06 | `specs/test-baseline.txt` 从 1160 抬到当次收集数 → 新增用例后零松弛 | AC-05 |

## REMOVED

| 需求 | 删掉什么 | AC |
| --- | --- | --- |
| REQ-07 | 删除"specs 目录声明了但不存在"的旧状态：README 只列已落地条目 | AC-05 |

## 兼容性影响

事件名、模板、路由、配置项均不改；`events.json` 与 `*.graph.json` 是新增只读投影。
`docs/changes/` 是新增目录，不影响既有文档扫描（索引同 PR 更新）。`specs/test-baseline.txt`
只升不降。
