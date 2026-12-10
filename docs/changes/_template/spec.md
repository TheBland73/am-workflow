---
id: CHG-0000
change_id: CHG-0000-slug
doc_type: spec
status: draft
owner: <owner>
created: 2026-12-09
updated: 2026-12-09
depends_on: []
spec_version: 1
acceptance_ref: specs/acceptance/sdlc_v1.json
---
# 变更规格：<标题>

状态：现行 ｜ 校准基线：`b0125a2`

每条 REQ 必须在同一行带至少一个 AC；`tools/change_lock.py --freeze` 会逐行检查，
`test.md` 必须覆盖这里的全部 AC。

## ADDED

| 需求 | 行为 | AC |
| --- | --- | --- |
| REQ-01 | <新增行为> | AC-01 |

## MODIFIED

| 需求 | 原行为 → 新行为 | AC |
| --- | --- | --- |
| REQ-02 | <旧> → <新> | AC-02 |

## REMOVED

| 需求 | 删掉什么 | AC |
| --- | --- | --- |
| REQ-03 | <删除项> | AC-03 |

## 兼容性影响

接口 / 事件 / 配置 / 数据各自是否兼容；需要升版本或双写过渡的写在这里。
