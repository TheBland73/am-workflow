# 变更包（L3）

状态：现行 ｜ 校准基线：`a726704`

`docs/changes/` 是进行中的变更契约层。一个变更包 = 一个 `CHG-xxxx-slug/` 目录，里面是
五件套加冻结锁；`frozen` 之后任何字节改动都会被 `tools/change_lock.py --verify` 判为 `stale`。
章节与状态机的完整口径见 `docs/refactor/plans/04-过程资产.md` §3.7–§3.8。

## 目录命名

`CHG-<4 位序号>-<kebab-case-slug>`，例如 `CHG-0001-spec-snapshots`。序号从 0001 起单调递增、
不复用；slug 只含小写字母、数字与连字符，正则见 `tools/change_lock.py:38` 的 `CHANGE_ID_RE`。
`_template/` 是固定模板目录，不参与序号。

## 五件套

| 文件 | 必填章节 | frontmatter 额外字段 |
| --- | --- | --- |
| `proposal.md` | 问题（带现场证据）/ 目标 / 非目标 / 影响面（模块 + 契约面）/ 替代方案与被否原因 / 预估工时 | — |
| `spec.md` | `## ADDED` / `## MODIFIED` / `## REMOVED`，每条 `REQ-<n>` 映射到 `AC-<n>` | `spec_version`、`acceptance_ref` |
| `tasks.md` | `task_id / parent / deps / scope / req / done_when` 表 | `wave` |
| `test.md` | 部署命令 / 用例矩阵（AC × 命令 × 期望退出码）/ AC 覆盖表 | `baseline_ref` |
| `evidence.md` | `结论` / `复跑` / `signed_by` / `ac_results` 表 / 记录目录指针 | `evidence_dir`、`receipt_sha256`、`signed_by` |

公共 frontmatter：`id`、`change_id`、`doc_type`、`status`、`owner`、`created`、`updated`、
`depends_on`。`status` 七态封闭，定义见 `tools/change_lock.py:35` 的 `STATUSES`：
`draft / in_review / approved / rejected / frozen / stale / archived`。`signed_by` 只能写工具名，
人改即视为伪造。

## frozen 与 stale 口径

- `frozen`：五件全部文件的 SHA 落进 `lock.json`（`files[]` 加 `root_sha256`），且 `approval_ref`
  非空。冻结后不允许“小修”，改一个字节即 `stale`。
- `stale`：`--verify` 重算 SHA 与 `lock.json` 不一致，或 `acceptance_ref` 指向的 AC 清单变版本。
  `--verify` 只读，打印差异、不改文件；作者把包退回 `in_review`，受影响的件版本 +1 后重新冻结。
- `archived`：证据三闸绿后整体搬入 `docs/archive/`，本层不再保留。

## change_lock 用法

在仓库根执行（解释器用仓库根的 `.venv`）：

```
.\.venv\Scripts\python.exe tools\change_lock.py --status docs\changes\CHG-0001-spec-snapshots
.\.venv\Scripts\python.exe tools\change_lock.py --freeze docs\changes\CHG-0001-spec-snapshots --approval-ref "<批准记录>"
.\.venv\Scripts\python.exe tools\change_lock.py --verify docs\changes\CHG-0001-spec-snapshots
```

退出码：0 = 未漂移；1 = 校验失败或 `stale`；2 = 参数 / 目录 / 文件缺失。CI 的 `guards` job
固定跑 `--verify docs/changes/CHG-0001-spec-snapshots`。

## 01/04/05 收口标签

下表逐项收口 `docs/refactor/plans/` 01、04、05 的未决项。状态只有两种：**已修**（本轮已落地）
或**明确接受**（有负责人和日期，不再当作未决项）；没有第三种状态。

| 项 | 状态 | 证据（文件:行号/命令） | 负责人+日期 |
| --- | --- | --- | --- |
| `docs/archive` 归档层 | 已修 | `docs/archive/README.md` 已建立；`docs/README.md` 的 L5 行已由“尚未建立”改为“已建立” | TheBland73 2026-12-10 |
| `docs/changes/README` 变更包说明 | 已修 | 本文件 `docs/changes/README.md` 已建立并被 `docs/README.md` 的 L3 行引用 | TheBland73 2026-12-10 |
| `docs/acceptance` 路径冲突 | 明确接受 | 唯一事实源是 `specs/acceptance/sdlc_v1.json`（`docs/changes/CHG-0001-spec-snapshots/spec.md:11`）；不建 `docs/acceptance/`，避免同一份 AC 存两处 | TheBland73 2026-12-10 |
| `AGENTS.md` 64 行 ≤80 硬上限 | 明确接受 | `wc -l AGENTS.md` 输出 64；上限由 `tools/docs_check.py:50` 的 `L1_LINE_BUDGETS` 断言为 80 | TheBland73 2026-12-10 |
| 顶层目录 9 vs 文字 8 | 明确接受 | `tools/structure_audit.py --strict` 输出 `[PASS] top-level 9 个目录`；ADR-0016/09 已批准，9 是 `evidence/` 落地后的口径，文字 8 是落地前口径 | TheBland73 2026-12-10 |
| `PlanPage` 999 上限 | 明确接受 | `frontend/src/pages/PlanPage.tsx:999` 实测 999 行，例外见 `specs/structure-exceptions.txt:14`；理由：结构例外零松弛，拆分会触碰 30 多个 query/mutation 接线，合并前风险高于收益，后续专项处理 | TheBland73 2026-12-10 |
| 分支 11>4 | 已修 + 明确接受 | `git branch --merged HEAD` 确认后删除已合并的 `refactor/s1`、`s2`、`s3`（本地）；`git branch` 现 8 条，其余 6 条含独有未合并提交，明确接受不删 | TheBland73 2026-12-10 |
| 3 个 `shared.ts` WARN | 明确接受 | `tools/structure_audit.py --strict` 报 3 条 `forbidden-name-legacy` WARN（group / node-types / templates 的 `shared.ts`）；归命名专项统一改名 | TheBland73 2026-12-10 |
| `tools/tests` 缺失 | 明确接受 | 守卫测试按 01 D5 约定放 `backend/tests/test_guard_*.py`（现有 8 个：branch / ci / css / docs / import / openapi / structure / testcount），不建 `tools/tests/`；依据 `docs/refactor/plans/01-规范文档体系.md:189` | TheBland73 2026-12-10 |
| D6 naming WARN | 明确接受 | 实现已走更强的 FAIL 路线：`tools/structure_audit.py:251` 的 `check_forbidden_names` 对禁名默认判 FAIL，仅“待改名旧账”降为 WARN；不再降级为纯 WARN | TheBland73 2026-12-10 |
