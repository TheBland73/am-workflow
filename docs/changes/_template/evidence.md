---
id: CHG-0000
change_id: CHG-0000-slug
doc_type: evidence
status: draft
owner: <owner>
created: 2026-12-09
updated: 2026-12-09
depends_on: []
evidence_dir: evidence/2026-12-09/<topic>
receipt_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
signed_by: tools/evidence_record.py
---
# 变更证据：<标题>

状态：现行 ｜ 校准基线：`b0125a2`

`signed_by` 由记录器填，人改即视为伪造；`receipt_sha256` 必须等于
`evidence_dir/receipt.json` 的实际 SHA，冻结时 `tools/change_lock.py` 会复算。
记录规范见 `evidence/README.md:1`。

## 结论

通过 / 失败（预期红）。只能由 `receipt.result.exit_code` 复现。

## 复跑

一条命令，必须与 receipt 的 `command.argv` 归一化后相等。

## ac_results

| AC | 状态 | 证据 |
| --- | --- | --- |
| AC-01 | passed | `evidence/<date>/<topic>/README.md` |

## 记录目录

`evidence/<date>/<topic>/`（receipt、bundle、patch 由 `tools/evidence_record.py` 写）。
