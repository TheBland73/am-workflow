---
id: CHG-0001
change_id: CHG-0001-spec-snapshots
doc_type: tasks
status: frozen
owner: TheBland73
created: 2026-12-09
updated: 2026-12-09
depends_on: []
wave: 12
---
# 变更任务：规格快照与变更包（S12）

状态：现行 ｜ 校准基线：`b0125a2`

`scope` 是任务允许改的路径；冻结后本表也进 SHA 锁（`tools/change_lock.py:1`）。

| task_id | parent | deps | scope | req | done_when |
| --- | --- | --- | --- | --- | --- |
| T1 | — | — | tools/events_snapshot.py、specs/events/ | REQ-01 | `--check` 退出 0 |
| T2 | — | — | tools/graph_spec_snapshot.py、specs/workflows/ | REQ-02 | `--check` 退出 0 |
| T3 | T1、T2 | T1、T2 | docs/changes/、tools/change_lock.py | REQ-03 | CHG-0001 `--verify` 退出 0 |
| T4 | — | — | tools/bench_check.py、specs/benchmarks/ | REQ-04 | `--check` 退出 0 且四条各有 ≥3 样本 |
| T5 | T1–T4 | T1–T4 | specs/test-baseline.txt、specs/structure-exceptions.txt、tools/structure_audit.py | REQ-05 | 基线零松弛、`exception-stale-reason` 有反例测试 |
| T6 | T1–T5 | T1–T5 | backend/tests/、docs/ | 全部 | pytest 通过且基线抬平 |
| T7 | T3、T6 | T3、T6 | evidence/ | REQ-03 | 生成证据并冻结 |

## 不在本包内

- `.github/workflows/ci.yml` 接线（A14，S20）；
- `docs/archive/` 归档层（D12）；
- `specs/fixtures/` 新用例（A9 已由 S11 完成命名规范）。
