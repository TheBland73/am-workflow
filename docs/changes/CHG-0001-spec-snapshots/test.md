---
id: CHG-0001
change_id: CHG-0001-spec-snapshots
doc_type: test
status: frozen
owner: TheBland73
created: 2026-12-09
updated: 2026-12-09
depends_on: []
baseline_ref: specs/test-baseline.txt
---
# 变更测试：规格快照与变更包（S12）

状态：现行 ｜ 校准基线：`b0125a2`

## 部署命令

在仓库根执行；基线文件见 `specs/test-baseline.txt:1`。

```powershell
.\.venv\Scripts\python.exe tools\events_snapshot.py --check
.\.venv\Scripts\python.exe tools\graph_spec_snapshot.py --check
.\.venv\Scripts\python.exe tools\change_lock.py --verify docs\changes\CHG-0001-spec-snapshots
.\.venv\Scripts\python.exe tools\bench_check.py --check
```

## 用例矩阵

| AC | 命令 | 期望退出码 |
| --- | --- | --- |
| AC-01 | `python tools/events_snapshot.py --check` | 0 |
| AC-02 | `python tools/graph_spec_snapshot.py --check` | 0 |
| AC-03 | `python tools/change_lock.py --verify docs/changes/CHG-0001-spec-snapshots` | 0 |
| AC-04 | `python tools/bench_check.py --check` | 0 |
| AC-05 | `python tools/structure_audit.py --strict` | 0 |

反例（必须红）：

| AC | 命令 | 期望退出码 |
| --- | --- | --- |
| AC-01 | 快照后新增一条 `emit("x", "new_event")` 再 `--check` | 1 |
| AC-02 | 改模板节点数后不重生成再 `--check` | 1 |
| AC-03 | 冻结后改 proposal.md 任一字节再 `--verify` | 1 |
| AC-04 | 历史 p50 超过基线上限 | 1 |

## AC 覆盖表

| AC | 自动化用例 |
| --- | --- |
| AC-01 | `backend/tests/test_events_snapshot.py` |
| AC-02 | `backend/tests/test_graph_spec_snapshot.py` |
| AC-03 | `backend/tests/test_change_lock.py` |
| AC-04 | `backend/tests/test_bench_check.py` |
| AC-05 | `backend/tests/test_guard_structure.py` |

## 未覆盖项与理由

`e2e_demo_wall_ms` 的测量需要本地 uvicorn 与 Mock 供应商；自动化用例只测
`bench_check` 的判定与写入，不启动服务。
