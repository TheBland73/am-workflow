---
id: CHG-0000
change_id: CHG-0000-slug
doc_type: test
status: draft
owner: <owner>
created: 2026-12-09
updated: 2026-12-09
depends_on: []
baseline_ref: specs/test-baseline.txt
---
# 变更测试：<标题>

状态：现行 ｜ 校准基线：`b0125a2`

## 部署命令

在仓库根按顺序执行；解释器写全路径，基线见 `specs/test-baseline.txt:1`。

## 用例矩阵

| AC | 命令 | 期望退出码 |
| --- | --- | --- |
| AC-01 | `<命令>` | 0 |
| AC-02 | `<命令>` | 0 |

## AC 覆盖表

| AC | 自动化用例 / 记录 |
| --- | --- |
| AC-01 | `backend/tests/<file>.py::<test>` |

## 未覆盖项与理由

没有自动化覆盖的 AC 只能落 `not_run`，在这里写清为什么。
