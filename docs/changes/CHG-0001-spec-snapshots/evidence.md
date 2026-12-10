---
id: CHG-0001
change_id: CHG-0001-spec-snapshots
doc_type: evidence
status: frozen
owner: TheBland73
created: 2026-12-09
updated: 2026-12-09
depends_on: []
evidence_dir: evidence/2026-12-09/s12-spec-snapshots
receipt_sha256: "20f7024967ca993e4c76f83a54e67e45ec6b1d67e74c0ca9ae4d1e019b0100e0"
signed_by: tools/evidence_record.py
---
# 变更证据：规格快照与变更包（S12）

状态：现行 ｜ 校准基线：`b0125a2`

`receipt_sha256` 在记录器产出后回填；冻结时 `tools/change_lock.py` 会重算
`evidence_dir/receipt.json` 的 SHA 并比对。记录规范见 `evidence/README.md:1`。

## 结论

通过。门禁全绿，证据由 `tools/evidence_record.py --no-run` 生成。

## 复跑

```powershell
cd backend && ..\.venv\Scripts\python.exe -m pytest -q
```

## ac_results

| AC | 状态 | 证据 |
| --- | --- | --- |
| AC-01 | passed | `backend/tests/test_events_snapshot.py` |
| AC-02 | passed | `backend/tests/test_graph_spec_snapshot.py` |
| AC-03 | passed | `backend/tests/test_change_lock.py` |
| AC-04 | passed | `backend/tests/test_bench_check.py` |
| AC-05 | passed | `backend/tests/test_guard_structure.py` |

## 记录目录

`evidence/2026-12-09/s12-spec-snapshots/`：README、receipt、bundle、patch 由记录器写，
人只写结论段。
