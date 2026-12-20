# 运行产物保留与成本预算治理（#158）

> 决策：D-110 ~ D-117；术语：G-101 ~ G-109。范围：`se.retention` / `se.budget` / `se.ops`、`se gc` / `se retention…` / `se budget…` CLI 与 `se.run` 末尾自动清理。与 `spec-infra.md` §1.3/§1.4、`spec-runtime.md` §4.14、`F-observability.md` 配套。

## 1. 范围与不变量

**治理对象**：`runs/<run-id>/` 整目录（含 `artifacts/`、`logs/`、`quarantine/`、`control/`、`project/` 等）。治理**只做两种动作**：整 run 目录删除，或整 run 目录移动到归档区（再可恢复）。不按文件删除、不改 run 目录内的任何文件；封存只读（D-015 / D-086）保持成立。

**治理侧车**（全部位于 `runs_dir` 同级、**绝不写进 run 目录**）：

| 路径 | 内容 | 写入方 |
|---|---|---|
| `<runs_dir parent>/.se/audit.jsonl` | 全局治理审计（`ops-audit/1`，只追加） | `se.ops.append_audit` |
| `<runs_dir parent>/.se/pins.json` | 人工保留标记（`ops-pins/1`） | `se.retention.pin_run/unpin_run` |
| `<runs_dir parent>/.se/archive/<run-id>/` | 归档的整 run 目录（`archive=true` 时） | `se.retention.apply_retention` |
| `<runs_dir parent>/.se/budget/ledger.jsonl` | 预算账本（`budget-spend/1`，只追加） | `se.budget.record_spend` |

`ops_dir(runs_dir) = Path(runs_dir).resolve().parent / ".se"`（`se.ops.ops_dir`）。**同一父目录下的多个 `runs_dir` 共享同一个 `.se`**（pins / audit / ledger / archive 按父目录定位）；要让不同 runs 根拥有独立治理侧车，把 `runs_dir` 放在不同父目录（如 `projA/runs` 与 `projB/runs`）。

**不变量（#158 全程保持）**

1. **不新增事件名**：`events.jsonl` 不新增事件名（main 合并后既有事件表 28 条不变）；治理审计走 `.se/audit.jsonl` 旁路（D-113）。
2. **不新增 `state.json` 顶层键**（main 合并后 13 键，含 `evaluation`）、不改 `manifest.json` 字段集（main 后 9 键，含 `evaluation`）；`ticket_selected` / `ticket_dispatched` / `attempts` 语义不变。
3. **默认零行为变化**：`[retention] enabled=false`、`[budget] enabled=false` 时 `se.run` 与 main 完全一致（不写任何治理侧车、不清理、不闸门）；所有阈值默认 `0`/`false`（关闭）。
4. **不清理仍需人工裁决的数据**：任何 `task.status == NEEDS_HUMAN` 的 run、`state.status ∈ {running, paused, needs_human}` 的 run、未封存 run、人工 pin/protect 的 run，**永不**进入清理。
5. **不触碰**：`runs_dir` 本身、非 run 的直接子项（普通文件忽略）、`runs_dir` 之外的项目文件与用户自定义内容（`.se/worktrees/`、`.se/tmp/` 也不在本治理范围）。
6. **不静默丢状态**：预算越限只做 `warn`（继续）/`pause`（`state.status="paused"`，attempt 不耗，可 `resume`）/`reject`（task `NEEDS_HUMAN` + 既有 `config_error` 事件，attempt 不耗）；任何情况下已完成的 `attempts[]` / tickets / 任务状态保留。
7. **治理失败不影响主流程**：`se.run` 的自动清理、orchestrator 的账本写入 / 预算评估异常都被吞掉（降级为不清理 / 不闸门），不改变 run 判定与封存。

**明确不做（v1 #158 边界）**

- 不做按文件 / 按 artifact 类型的清理；不做 worktree / cache / `.se/tmp` 清理（整 run 之外不在本票；`se gc` 既有契约也只删整 run）。
- 不做 UI 面板（治理只有 CLI + 审计文件；F 只读页面契约不变）、不做邮件/webhook 等外部通知。
- 不做真实 provider 账单 API 的自动拉取（提供 JSONL/CSV statement 与可插拔 adapter；见 §14）。
- 不做运行中 token 流的实时截断（usage 只能在一次 dispatch 结束后得到 → 闸门只在派发边界生效，单票可能越过阈值）。
- 不做成本估算、采样、跨 run 预算周期；不做保留策略对治理侧车自身的自动清理（`audit.jsonl` / `ledger.jsonl` 只追加，人工轮转另议）。
- 预算闸门只挂在**编码 attempt 派发前**（`_run_coding_task.before_dispatch`）与 **`run_once` 种子路径**；规划 / 讨论 / review 的 usage 若上报仍记账，并在编码派发边界触发（默认 `PlanningExecutor` 不产生 usage）。

## 2. 保留策略 `[retention]`

`se.toml` 新节（`config.retention` 即 `se.retention.RetentionPolicy`，frozen）：

| 键 | 默认 | 语义 |
|---|---:|---|
| `enabled` | `false` | **仅**控制 `se.run` 末尾自动清理（§10）；显式 `se retention plan/apply` 始终按策略评估 |
| `max_age_days` | `0` | 已封存 `completed` run 的 TTL（天）；`0`=不按时间清理 |
| `failed_max_age_days` | `0` | `failed` run 的 TTL；`0` 时回退 `max_age_days` |
| `max_runs` | `0` | `runs_dir` 直接子 run 数上限；`0`=不限 |
| `max_bytes` | `0` | `runs_dir` 直接子 run 目录总字节上限；`0`=不限 |
| `keep_recent` | `0` | 始终保留最新 N 个可清理候选（按 `sealed_at` 新→旧） |
| `archive` | `false` | `false`=删除；`true`=归档到 `.se/archive/<run-id>`（可 restore） |

校验：`enabled`/`archive` 只接受 bool；整数项为非负整数（`0` 表示关闭），负值 / 字符串 / 浮点 / bool 拒绝；未知键拒绝；错误信息含 `retention.<key>`。

## 3. 扫描与保护（`plan_retention`）

`se.retention.plan_retention(runs_dir, *, policy=None, now=None, protect=()) -> dict`：**只读**（不改文件、不建目录、不写审计）。

- 只扫描 `runs_dir` 的**直接子目录**；普通文件忽略；不跟随 symlink / junction；隐藏目录（`.` 开头）→ `hidden`；symlink/junction（指向目录）→ `symlink`。`scanned` = 计入的直接子目录数（含 hidden/symlink）。
- 每个 scanned run 的固定顺序保护（命中即跳过，不再参与 TTL/上限）：

| skip reason | 条件 |
|---|---|
| `manifest-unreadable` | `manifest.json` 缺失 / 非 JSON / 非对象 |
| `unsealed` | `sealed_at` 缺失 / `null` / 空字符串 |
| `sealed-at-invalid` | `sealed_at` 非字符串（int / bool / list / object）或非合法 ISO-8601（#62 口径：损坏） |
| `state-unreadable` | `state.json` 不可读 / 非对象 |
| `status-not-terminal` | `state.status ∉ {completed, failed}`（已封存却不是终态 = 损坏） |
| `needs-human` | 任一 `state.tasks[].status == "NEEDS_HUMAN"` |
| `pinned` | run_id 在 `pins.json` |
| `protected` | run_id 在调用方 `protect` 列表（如自动清理传入当前 run） |
| `kept-recent` | 可清理候选中按 `(sealed_at, run_id)` 最新 `keep_recent` 个 |
| `within-ttl` | 命中 TTL 规则但 `age < ttl`（或 `sealed_at` 在未来） |
| `retained` | 其余未入选项（未命中任何清理规则） |
| `symlink` / `hidden` | 见上 |

- **Windows run_id 别名**：`pin_run` / `unpin_run` / `restore_archive` 先用 `os.scandir` 把输入规范成真实目录名（精确名优先；Windows 上大小写不敏感 / 尾点空格别名唯一匹配时取 `entry.name`；不做 8.3 短名解析）；pins 键、审计与返回值一律用规范名。`protect` 与 legacy 的 mis-cased pins 键在 plan / gc 中按 Windows 大小写不敏感匹配，避免「pin 成功但 run 仍被删」。
- `age = now − sealed_at`（UTC 秒）。`completed` 用 `max_age_days`；`failed` 用 `failed_max_age_days`（为 0 回退 `max_age_days`）。`ttl > 0 且 age >= ttl × 86400` → TTL 入选（reason `ttl`；边界 `>=`）。
- `keep_recent`：对「已通过固定保护、未被 pin/protect 的候选」按 `(sealed_at, run_id)` 从新到旧取 `keep_recent` 个 → `kept-recent`。
- 上限（`max_runs` / `max_bytes`）：
  1. **实际选择**从「TTL 已选走之后」的剩余 totals 起算（`scanned − |ttl|`、`total_bytes − ttl_bytes`），对剩余候选从旧到新逐个选中，直到 `runs ≤ max_runs` 且 `bytes ≤ max_bytes`（条件在选中时刻决定 reason：`max-runs`、`max-bytes`，可同时出现）；避免 TTL 已删后还多删。
  2. **原因归属**额外做一次反事实：从全量 totals 出发按旧→新纯按上限模拟；若某个 TTL 已选项也会被该模拟选到，则给它补上对应 `max-runs` / `max-bytes` reason。
  3. eligible 的 `reasons` 去重、固定顺序：`ttl` → `max-runs` → `max-bytes`。
- `over_capacity`：实际并集删后仍超 `max_runs` / `max_bytes`（例如保护项本身已超过上限）→ `true`；此时已选尽全部可清理候选。
- `eligible` 按 `(sealed_at, run_id)` 从旧到新；`skipped` 按 `run_id` 排序；`scanned == len(eligible) + len(skipped)`。
- 非法输入：`runs_dir` 不存在 → `FileNotFoundError`；不是目录 → `NotADirectoryError`；`now` 非法 → `ValueError`/`TypeError`；`pins.json` 损坏 → `ValueError`（fail-safe：**不得当空 pins 继续清理**，D-113）。

### 3.1 报告 `retention-plan/1`

```json
{
  "schema_version": "retention-plan/1",
  "generated_at": "2026-03-01T00:00:00Z",
  "runs_dir": "C:/proj/runs",
  "ops_dir": "C:/proj/.se",
  "dry_run": true,
  "policy": {"enabled": false, "max_age_days": 30, "failed_max_age_days": 0, "max_runs": 0, "max_bytes": 0, "keep_recent": 0, "archive": false},
  "scanned": 3,
  "eligible": [{"run_id": "20260101T000000000000Z-aaaa", "status": "completed", "sealed_at": "2026-01-01T00:00:00Z", "age_days": 59.0, "bytes": 256, "reasons": ["ttl"], "action": "delete"}],
  "skipped": [{"run_id": "20260228T000000000000Z-bbbb", "reason": "within-ttl"}],
  "totals": {"runs": 3, "bytes": 700, "eligible_runs": 1, "eligible_bytes": 256, "kept_runs": 2, "kept_bytes": 444, "after_runs": 2, "after_bytes": 444, "over_capacity": false}
}
```

eligible 项：`run_id`、`status`、`sealed_at`、`age_days`（2 位小数，可为负=未来）、`bytes`（递归文件字节和，不跟随 symlink）、`reasons[]`、`action`（`delete` / `archive`）。`totals.bytes` = 全部 scanned run 的字节和。

## 4. 执行：删除 / 归档 / 恢复（`apply_retention` / `restore_archive`）

`apply_retention(runs_dir, *, policy=None, now=None, dry_run=True, protect=(), actor="cli") -> dict`

- `dry_run=True`（默认）：**等价于 `plan_retention(...)`**，不改盘、不写审计、不建 `.se`。
- `dry_run=False`：按上述 `eligible`（旧→新）逐项执行：`action=delete` → 整 run 目录 `shutil.rmtree`；`action=archive` → 移动到 `<ops_dir>/archive/<run-id>`（同卷优先 `os.replace`，跨卷回退 `shutil.move`）。返回报告 = plan 字段 + `dry_run=false`、`deleted[]`、`archived[]`、`failed[{run_id, error}]`、`audit_written`（bool）、`audit_errors[{run_id, event, error}]`。
- 安全：只处理 plan 的 eligible 直接子目录；执行前再次校验（直接子目录、非 link、is_dir）；不覆盖已有归档目标（→ `failed`，原 run 保留）；不跟随 symlink/junction；单项失败（权限 / 占用 / 目标冲突等）记 `failed` 并继续其余，整体不抛；`runs_dir` 本身不被删；非 eligible / pins / 普通文件不动。
- 幂等：重复 apply 只处理仍 eligible 的 run；已删 / 已归档不再出现；没有 eligible 时不建目录、不写审计（`audit_written=false`）。
- 审计：每个成功项 `retention.delete` / `retention.archive`；失败项 `retention.failed`；均经 `se.ops.append_audit`，**只写 `.se/audit.jsonl`**。`actor="auto"` 用于 `se.run` 自动清理；`"cli"` 用于命令行；自定义 API 调用可传其它 actor。审计写入失败不反悔已完成的删除/移动：记入 `audit_errors`、`audit_written` 如实反映，CLI 视为失败（exit 1）。

`restore_archive(runs_dir, run_id) -> dict`：

- 把 `<ops_dir>/archive/<run_id>` 移回 `<runs_dir>/<run_id>`；成功返回 `{"run_id", "restored": true, "destination": "<abs path>"}` 并审计 `retention.restore`（actor `cli`）。
- 归档不存在 → `FileNotFoundError`；目标已存在（含 symlink）→ `FileExistsError`（不覆盖）；非法 run_id（空 / 含 `/` `\\` / `..` / 隐藏名）→ `ValueError`。恢复后目录内容逐字节不变，`sealed_at` 不变，可被 `plan_retention` 重新扫描。

**恢复手册（摘要）**

- `delete` 不可撤销（没有回收站）；要求可恢复请用 `archive=true`（或先 `pin` /  `protect`）。
- 归档恢复：`se retention restore <run-id>`；目标已存在时先人工处置同名 run。
- 部分失败：读报告 `failed[]` / `audit_errors[]` 与 `se retention audit`；处理权限 / 占用 / 同名归档后重跑 `se retention apply --yes`（幂等，失败项仍会 eligible）。
- 误 pin / pin 保护：`se retention pins`、`se retention unpin <run-id>`。
- 损坏 `pins.json`：fail-safe → 所有清理（plan/apply/gc）拒绝执行；修为合法 `{"schema_version":"ops-pins/1","pins":{...}}` 或删除该文件（= 无 pin，需确认没有依赖它保护的数据）。
- 预算暂停：`se budget status --run <id>` 看 breach；`resume` 控制命令授予**一次**宽限派发；要持续更高预算需改 `[budget]` 后新建 run（配置在 run 启动时快照进 `manifest`，运行中不变）。
- 预算拒绝：任务已 `NEEDS_HUMAN`（`config_error` `code=budget_exceeded`，attempt 未耗）；调整预算后新 run，或按既有 `adjudicate` / `retry` / `rerun-ticket` 处置（同一配置下 retry 会再次被拒）。
- 对账差异：`se budget reconcile --statement ...` 的报告（`token_delta` / `cost_delta` / `ledger_only_providers` / `statement_only_providers` / `ledger_cost_unknown_records`）+ `se budget ledger --run <id>` 逐条核对；对账**不修改**账本。

## 5. `se gc` 契约（#62 基线，已合入 main；#158 增强）

> 合并 main 后，`se gc` 的**基线 CLI 契约以 main 的 #62 为准**（`spec-infra.md` §1.4）：`--older-than` 严格 `<正整数><d|h|m>`（上限 36500d；非法 / 超限 → argparse exit 2）、`--all-sealed` 与 `--older-than` 互斥必填、`--runs-dir` 不得含 `..`、`--dry-run` 优先于 `--yes`、缺 `--yes` 时打印计划并 exit 2、`--json` 恰为三字段 `{"dry_run":bool,"deleted":[...],"skipped":[{"run_id":...,"reason":...}]}`（preview 的 `deleted` 为将删列表；实际删除时为已删列表）。退出码 `0` 成功 / dry-run；`1` 删除失败或发现损坏 run（或审计失败）；`2` 缺 `--yes` / argparse 用法错误。runs-dir 不存在或不是目录 → stderr 单行 `错误：…`、exit 1。

**#158 增强（在 #62 条件上更严，不放松既有删除条件）**：

- **额外保护**：`pins` / `protect` / `NEEDS_HUMAN` / hidden / symlink → `skipped`（reason `pinned` / `protected` / `needs-human` / `hidden` / `symlink`，永不被删）；`--older-than` 未命中 → `too-recent`；未封存 → `unsealed`。
- **损坏口径（#62）**：`manifest.json` / `state.json` 不可读或非对象、`sealed_at` 非字符串或非法 ISO、已 sealed 但 `state.status` 非终态 → 计入 `skipped`（reason `manifest-unreadable` / `state-unreadable` / `sealed-at-invalid` / `status-not-terminal`）并 exit 1（不删除；dry-run 同样 exit 1）。`corrupt[]` = skipped 中这四类 reason 的 run。
- **审计**：`gc.delete`（details `run_id` / `sealed_at` / `status` / `bytes` / `actor`）与 `gc.failed` 写 `.se/audit.jsonl`（`ops-audit/1`）；审计失败 → stderr `错误：gc 审计写入失败…` + exit 1（`deleted` 非空但 `audit_written=false` 同）；dry-run 不写审计。
- **Windows 健壮性**：runs 子树用 `\\?\` 扩展路径（>MAX_PATH 可正确计量 / 删除）；`pin` / `protect` / `restore` 对大小写 / 尾点别名取规范名。
- **`--older-than` 边界**：引擎按 `sealed_at <= now − duration` 入选；`--older-than` 上限 36500d。

**引擎 API（`se.retention.gc_runs`）**：`gc_runs(runs_dir, *, older_than=None, all_sealed=False, dry_run=True, now=None, protect=(), actor="cli") -> dict`（`older_than` 可传 `timedelta`）。返回更丰富报告：`{dry_run, runs_dir, deleted[], would_delete[], skipped[{run_id, reason}], failed[{run_id, error}], corrupt[], audit_written, audit_errors[{run_id, event, error}]}`。CLI 适配层 `se.cli._internal.gc` 把它映射为 #62 三字段 JSON：`deleted` 在 preview 取 `would_delete`，实际执行取 `deleted`；`failed` 项以 `delete failed: …` 追加到 `skipped`；`corrupt` 的 run 本身已在 `skipped`（具体 reason）。skip reason 闭集：`manifest-unreadable`、`unsealed`、`sealed-at-invalid`、`state-unreadable`、`status-not-terminal`、`needs-human`、`pinned`、`protected`、`too-recent`、`symlink`、`hidden`（`retained` 保留在文档闭集，gc 未用）。`dry_run=True` 只读、不写审计；执行成功 `deleted[]` + `gc.delete`，失败 `failed[]` + `gc.failed`（原目录尽力保留）；`audit_errors[]` 记录审计失败；幂等。

与 `se retention` 的区别：`gc` 用显式 `--older-than/--all-sealed`（不看 `[retention]` 配置、不归档、无 keep_recent/上限）；`se retention` 按 `[retention]` 策略（TTL + 上限 + keep_recent + archive）。两者共享「只整 run、封存+终态、保护 unsealed/needs-human/pinned/symlink」的安全边界与 `.se/audit.jsonl`。

## 6. CLI 命令面

选项：`--config PATH`（`se.toml`；可放在 `se` 后或叶命令后）；`--runs-dir DIR` 是**叶命令选项**（必须写在子命令之后，如 `se gc --runs-dir runs …`；默认 `config.paths.runs_dir`）。`--json` 时 **stdout 仅输出一个 JSON 值**（`se gc` 为 #62 三字段；`se retention` / `se budget` 为各自报告；runs-dir 不存在等早期错误除外：stdout 为空）；人类可读摘要走 stdout（`--json` 之外的场景）。错误统一 stderr 单行 `错误：<message>`、退出码 1、无 traceback（`--older-than` 溢出等也是单行 ValueError）。argparse 用法错误退出码 2。

```text
se gc [--runs-dir DIR] (--older-than D | --all-sealed) [--dry-run] [--yes] [--json]

se retention plan   [--runs-dir DIR] [--json]                 # dry-run 计划（只读）
se retention apply  [--runs-dir DIR] [--yes] [--json]         # 缺 --yes → 打印计划并 exit 2
se retention pin    <run-id> [--reason TEXT] [--runs-dir DIR]
se retention unpin  <run-id> [--runs-dir DIR]
se retention pins   [--runs-dir DIR] [--json]
se retention restore <run-id> [--runs-dir DIR]
se retention audit  [--runs-dir DIR] [--limit N] [--json]

se budget status    [--runs-dir DIR] [--run RUN] [--json]
se budget ledger    [--runs-dir DIR] [--run RUN] [--json]
se budget reconcile --statement FILE [--format jsonl|csv] [--runs-dir DIR] [--json]
```

- `se retention plan/apply` 用 `config.retention`（`--config` 指定；默认当前目录 `se.toml`）；`enabled` 不影响显式 CLI。
- `se gc` 不需要 `[retention]` 配置；只 `--runs-dir`（契约见 §5）。main 既有 `se check` / `se seal` / `se run` 命令保持；`se --help` 列出 run / check / seal / gc / retention / budget。
- `se budget status` 用 `config.budget`；`--run` 给定时评估该 run 的 run/ticket/role/global，否则只 global。
- `se budget reconcile`：`reconciled=true` → exit 0；`reconciled=false` → 仍打印/输出报告，exit 1；非法 statement → stderr 单行、exit 1、不写审计。
- `se budget ledger --run <未知>` → 合法空数组 `[]` / 空摘要，exit 0。
- `se run --idea ...` 行为不变（默认打印 run-id；不改参数面）。

## 7. 审计 `ops-audit/1`（`se.ops`）

- 文件：`audit_path(runs_dir) = <ops_dir>/audit.jsonl`（只追加 JSONL，flush + fsync；父目录自动创建）。
- 记录：`{schema_version:"ops-audit/1", seq, ts, event, actor, run_id, details}`。`seq` = 现有**合法**行最大 seq + 1；合法 = JSON 对象 + `int seq≥1` + 非空字符串 `event`；坏行跳过、不重写、不影响后续 seq。`ts` = UTC ISO（`Z`）。`event` 匹配 `^[a-z][a-z0-9_.-]*$`；`actor` 非空（约定 `cli` / `auto` / `orchestrator`）；`details` 为 JSON 对象。
- `read_audit(runs_dir, *, limit=None)`：缺失→`[]`；坏行跳过；按 seq 升序；`limit` 取最后 N 条；只读。`write_json_atomic(path, payload)`：同目录临时文件 + fsync + `os.replace`。
- 事件目录（实现产生）：

| event | actor | 触发 | details（关键键） |
|---|---|---|---|
| `retention.pin` | cli | pin | `run_id`、`reason` |
| `retention.unpin` | cli | unpin | `run_id` |
| `retention.delete` / `retention.archive` | cli / auto | apply 成功项 | `run_id`、`bytes`、`status`、`sealed_at`、`reasons`、`actor`（archive 另加 `archive_path`） |
| `retention.failed` | cli / auto | apply 失败项 | 同上 + `error` |
| `retention.restore` | cli | restore 成功 | `run_id`、`source`、`destination` |
| `gc.delete` | cli | gc 删除成功 | `run_id`、`sealed_at`、`status`、`bytes`、`actor` |
| `gc.failed` | cli | gc 删除失败 | `run_id`、`sealed_at`、`status`、`error` |
| `budget.warn` / `budget.exceeded` | orchestrator（默认；`record_spend(actor=…)` 可改） | 某 scope/metric 首次进入 warn / exceeded | `scope`、`key`、`metric`、`limit`、`spent`、`ratio`、`state`、`actor` |
| `budget.pause` / `budget.reject` | orchestrator | 闸门触发 | `run_id`、`task_id`、`action`、`breaches` |
| `budget.grace` | orchestrator | resume 后一次宽限被消费 | `run_id`、`task_id`、`breaches` |
| `budget.reconcile` | cli | 对账完成（含不一致） | `statement_path`、`reconciled`、`providers`、`ledger_only_providers`、`statement_only_providers` |

- 审计**不参与**任何判定；写审计失败不静默：`apply_retention` 与 `gc_runs` 都把失败记入 `audit_errors[]`，CLI 以 exit 1 反映（`deleted` 非空但 `audit_written=false` 也 1；`se gc` 另在 stderr 提示）；orchestrator 的 `budget.*` 审计失败被吞掉、不影响调度。
- 审计只追加、不自动轮转；需要清理/轮转由人另行处理（不要在运行中的写入方不知情时截断）。
- 与 `events.jsonl` 的关系：`events.jsonl` 仍是 run 级时间线（既有事件表，封存只读；main 现 28 条）；治理审计是全局旁路，**不写 run 目录**、不新增事件名。

## 8. 自动清理（`se.run` 末尾，`[retention] enabled=true`）

- `se.run(...)` 在 `run_to_completion(...)` **正常返回后**（完成 / 暂停 / 需人工 / 失败返回都算）调用一次 `se.retention.apply_retention(run_dir.parent, policy=config.retention, dry_run=False, protect=[run_dir.name], actor="auto")`。
- 当前 run 永远受 `protect` 保护，不会在自身收尾时被清理；`enabled=false`（默认）不执行；`wait_for_control` 两种路径一致。
- 清理异常被吞掉，**不影响** `se.run` 返回值与 run 封存；审计 `retention.delete` / `retention.archive` 的 `actor="auto"`。
- 若要「只预演」：用 `se retention plan`；若要「手动执行」：`se retention apply --yes`（不受 `enabled` 限制）。

## 9. 预算策略 `[budget]`

`config.budget` 即 `se.budget.BudgetPolicy`（frozen）：

| 键 | 默认 | 语义 |
|---|---:|---|
| `enabled` | `false` | 总开关：`false` 时不记账、不评估 breach、不闸门 |
| `on_exceed` | `"pause"` | 超限动作：`warn` \| `pause` \| `reject`（见 §12） |
| `warn_percent` | `80` | 1..100；`spent*100 >= limit*warn_percent` 且未达 limit → `warn` |
| `run_tokens` / `run_cost_usd` | `0` / `0.0` | 单 run 阈值（该 run 的 ledger 合计） |
| `ticket_tokens` / `ticket_cost_usd` | `0` / `0.0` | 单票阈值（`ticket_id` 维度） |
| `role_tokens` / `role_cost_usd` | `0` / `0.0` | 单角色阈值（`role` 维度，run 内） |
| `global_tokens` / `global_cost_usd` | `0` / `0.0` | 全局阈值（**整本账本**，跨 run） |

- `0` / `0.0` = 该阈值关闭；token 为非负 int；USD 为非负有限 int/float（`0.0` 关闭；输入 int 归一化成 float）；`on_exceed` 非法 / `warn_percent` 越界 / 负值 / NaN / Inf → `ValueError`/`TypeError`，消息含 `budget.<key>`。
- 直接构造 `BudgetPolicy` 的 Python API 假定字段合法（`config` / CLI 路径做完整校验）；`evaluate_budget` 的 `ratio` 对天文数字 tokens 安全封顶为有限浮点（不抛 `OverflowError`）。
- **口径**：`tokens` = 账本 `tokens` 字段之和（`outcome["usage"]["tokens"]["total"]`，即该 provider 报告的总 token 数）；`cost_usd` = 账本已知 `cost_usd` 之和（`None` 跳过，不估算、不当 0 计入已知成本）。未上报 usage 的执行不产生 spend 记录 → 不被当成 0 成本「验证通过」，只是没有可计量的消耗。

### 9.1 评估 `evaluate_budget(runs_dir, *, policy=None, run_id=None, now=None) -> dict`

报告 `budget-status/1`：

```json
{
  "schema_version": "budget-status/1",
  "generated_at": "2026-03-01T00:00:00Z",
  "enabled": true,
  "policy": {"enabled": true, "on_exceed": "pause", "warn_percent": 80, "run_tokens": 1000, "run_cost_usd": 0.0, "ticket_tokens": 500, "ticket_cost_usd": 0.0, "role_tokens": 500, "role_cost_usd": 0.0, "global_tokens": 0, "global_cost_usd": 0.0},
  "run": {"run_id": "r1", "tokens": 900, "cost_usd": 1.2, "records": 2},
  "by_ticket": {"t1": {"tokens": 600, "cost_usd": 1.2, "role": "coder", "records": 1}},
  "by_role": {"coder": {"tokens": 600, "cost_usd": 1.2, "records": 1}},
  "global": {"tokens": 1000, "cost_usd": 1.7, "runs": 2, "records": 3},
  "breaches": [{"scope": "run", "key": null, "metric": "tokens", "limit": 1000, "spent": 900, "ratio": 0.9, "state": "warn"}],
  "exceeded": false
}
```

- 给了 `run_id`：`run`、`by_ticket`、`by_role` 只统计该 run 的账本记录，并对 run/ticket/role/global 四 scope 评估；不给 `run_id`：`run=null`、`by_ticket={}`、`by_role={}`，只评估 global。`by_role` 的 role 为空时归 `"unknown"`。
- breach：`limit > 0` 时 `spent >= limit` → `exceeded`；否则 `spent*100 >= limit*warn_percent` → `warn`；`ratio = spent/limit`。同一 `(scope,key,metric)` 至多一条；`breaches` 排序 `run → ticket → role → global`（同 scope 内 key 升序、metric 顺序 `tokens`、`cost_usd`）。
- `enabled=false` → `breaches=[]`、`exceeded=false`（totals 仍可看）。`exceeded = any(b.state == "exceeded")`。
- `render_budget_status(status) -> str`：人类摘要（global/run/by_ticket/by_role/breach 列表/无告警提示）。

### 9.2 账本 `budget-spend/1` 与 `record_spend`

文件：`ledger_path(runs_dir) = <ops_dir>/budget/ledger.jsonl`（`budget_dir(runs_dir)`），只追加、fsync、父目录自动建。

事件：`{schema_version:"budget-spend/1", seq, recorded_at, run_id, ticket_id, task_id, role, tokens, cost_usd, provider, model}`；`seq` = 现有合法最大 + 1（坏行跳过），`recorded_at` UTC ISO。`load_ledger(runs_dir)`：缺失→`[]`；坏行（非对象 / seq 非正整数 / 缺 run_id 或 ticket_id / tokens 非负 int / cost 非法）跳过；按 seq 升序。

`record_spend(runs_dir, *, run_id, ticket_id, task_id=None, role=None, tokens=0, cost_usd=None, provider=None, model=None, recorded_at=None, policy=None, actor="orchestrator") -> dict`：

- 校验：run_id/ticket_id 非空 str；task_id/role/provider/model 为 None 或非空 str；tokens 非负 int；cost_usd 为 None 或非负有限 number；`actor` 非空。
- `policy` 给出且 `enabled=true`：在追加前后各 `evaluate_budget(..., run_id=...)`；某 `(scope,key,metric)` **首次进入** warn 带 → 审计 `budget.warn`；**首次达到/超过** limit（从非 exceeded）→ 审计 `budget.exceeded`（已是同态不重复告警；一个事件跨过 warn 直接 exceeded 只发 `budget.exceeded`）。`policy=None` / disabled → 不审计。
- 不写 run 目录；审计 `run_id`=该 spend 的 run_id，`actor` 默认 `orchestrator`。

**orchestrator 的写入（D-116）**：`config.budget.enabled=true` 时，每次 `_dispatch`（全部票型）与 `_run_review` 取得 outcome 后，若 `outcome["usage"]` 为 mapping 且 `tokens.total` 为 ≥0 int → `record_spend(...)`：`run_id=run_dir.name`、`ticket_id=ticket.id`、`task_id`、`role`、`tokens=total`、`cost_usd=usage.cost.usd`（finite ≥0 或 None）、`provider=usage.reporter`、`model=usage.model`、`policy=config.budget`。无 `usage`、畸形 usage（缺 tokens/负值/字符串等）、`record_spend` 抛异常 → 忽略/吞掉，不改变判定。`enabled=false` 完全不写 ledger/audit。

> 与 #157 的关系：#157 的 `outcome["usage"]` 是本账本的**可选**数据来源（同一形状：`reporter/harness/model/tokens/cost/requests/tool_calls`）；#158 不解析 harness stdout、不估算 tokens、不依赖 `usage.jsonl`。main 上默认 `PlanningExecutor` 不产生 usage；假 executor / 未来 #157 接入的 executors 上报即可。两套账本（`usage.jsonl` 与预算 ledger）各自独立、不互相改写。

## 10. 预算闸门（D-116）

**位置**：① 编码 attempt 派发前（`_run_coding_task.before_dispatch`，在 control gate 之后）；② `run_once()` 种子路径（选出 ticket 后、`_dispatch` 前）。讨论/规划票的上报仍记账，但闸门只在下一个编码派发边界（或下一次 `run_once`）评估。**唯一**的评估入口是 `evaluate_budget(runs_dir, policy=config.budget, run_id=run_dir.name)` 的 `exceeded`。

| `on_exceed` | 行为 | 状态 / 事件 / 审计 | attempt |
|---|---|---|---|
| `warn` | 继续派发（告警已由 `record_spend` 的 `budget.warn`/`budget.exceeded` 审计给出） | 无状态改变 | 照常 |
| `pause` | 不派发；`state.status="paused"`；`run_status_changed`（`to="paused"`，`reason="budget exceeded: <breaches>"`） | 审计 `budget.pause`（`actor=orchestrator`，details 含 `run_id`/`task_id`/`action`/`breaches`） | 不耗（`task.attempts`/`attempt` 不变） |
| `reject` | 不派发；当前 task → `NEEDS_HUMAN`；发既有 `config_error` 事件（`phase="dispatch"`、`code="budget_exceeded"`、`message` 含 breach 摘要、`task_id`）；run 状态按既有规则（`needs_human`，≥2 NEEDS_HUMAN → `paused`） | 审计 `budget.reject` | 不耗 |

- **pause 的可控恢复**：`pause` 时记录 `_budget_paused`；之后经既有 control `resume` 成功恢复（`_apply_resume`）会授予**一次**宽限派发（`_budget_grace=True`）；下一次闸门若仍 `exceeded` → 消费宽限并审计 `budget.grace`，放行该次派发；再下一次仍超限且无新 resume → 再次 `pause`。若恢复后评估不再 exceeded，宽限作废。宽限只对该次 resume 生效、只用一次。
- **配置冻结**：`[budget]` 在 run 启动时随 `config` 快照；运行中修改 `se.toml` 不影响当前 run。要持续提高预算 → 新 run；`resume` 宽限是「人工确认继续一次」。
- **不中断运行中的子进程**：usage 在一次 dispatch 结束后才可得；单票可能越过阈值（尤其 `reject` 时阈值是上一次累计触发）。闸门只在派发边界生效。
- **失败降级（fail-open）**：`evaluate_budget` 抛异常 → 闸门放行（不阻塞调度）；`record_spend` / 审计异常 → 吞掉；账本坏行跳过（可能少计）。
- **状态不变量**：不改既有 `state.json` 顶层键（main 合并后 13 键，含 `evaluation`）、不新增事件名（既有事件表 28 条；只用既有 `run_status_changed` / `config_error` / `outcome_derived` / `ticket_*`）、不改 manifest；已完成 `attempts[]` 保留；`reject` 的 task 仍保留其历史 attempts。
- 暂停后 run 未封存（`manifest.sealed_at` 为空），`resume` 后继续；`reject` 的 run 停在 `needs_human`/`paused`（`se.run` 非常驻立即返回；常驻 `wait_for_control` 走既有 needs-human / 控制等待）。
- **种子路径的 retry 语义**：`run_once` 中拒绝时 `state.status="needs_human"`，未派发的 seed ticket 保持 `QUEUED` 并留在 `state.queue`；既有 `rerun-ticket` / `adjudicate retry` 把 task 置回 READY 后，下一次 `run_once` **重新进入闸门**（同一配置下仍被拒：task 再次 `NEEDS_HUMAN`、attempt 不耗、`budget.reject` 审计再写），不会卡在 `running` 而无票可派。**多票种子**：首个 reject 后 run 停在 `needs_human`，后续 `run_once` 不会自动继续派发其它票（未派 ticket 仍在 queue）；人工 `rerun-ticket` / `adjudicate retry` 后下一次 `run_once` 仍优先取队首 `QUEUED` 票重入闸门（同配置再次被拒）。编码 attempt 路径由 `_run_coding_phase` 重入闸门。
- **派生状态备注**：种子路径沿用 `8104565` 旧语义——`state.status="needs_human"` 而 `queue` 非空时 `attempts.run_status_for` 可能派生 `running`；`run_once` 路径不调用 `run_status_for`，以 `state.status` 为准（`se.run` 的派生走完整流程）。

## 11. 对账 `budget-reconcile/1`（D-117）

`se.budget.reconcile_statement(runs_dir, statement_path, *, adapter=None, format=None, now=None, actor="cli") -> dict`；`jsonl_statement_adapter(path)`、`csv_statement_adapter(path)`。

- **statement 行**：`provider`（非空 str，必填）、`tokens`（非负 int，缺省 0）、`cost_usd`（非负有限 number，缺省 0）。`jsonl`：每行一个 JSON 对象（空行忽略）；`csv`：表头至少 `provider` 列 + `tokens` 或 `cost_usd`（CSV 也接受 `cost`/`amount_usd` 别名；缺 tokens 视为 0，缺 cost 视为 0）。
- **`adapter`**：可插拔 `Callable[[Path], Sequence[Mapping]]`；给出时优先于 `format`，**不要求 statement 文件存在**（可从任意来源返回行）；行仍按同一规则校验。`format ∈ {jsonl,csv,None}`（None 按扩展名 `.jsonl`/`.csv` 推断）。
- 聚合：ledger 按 `provider`（`None`→`"unknown"`）累加 tokens 与已知 cost；statement 按 `provider` 累加。`token_delta = statement_tokens − ledger_tokens`；`cost_delta = statement_cost_usd − ledger_cost_usd`（leadger 只加已知）；`matched = token_delta == 0 且 |cost_delta| < 1e-9 且 该 provider 的 ledger_cost_unknown_records == 0`；`ledger_only_providers` / `statement_only_providers` 为两侧差集；`reconciled = 无 only 集合 且 所有 provider matched`。
- 报告：`{schema_version:"budget-reconcile/1", generated_at, statement_path, providers:[{provider, ledger_tokens, ledger_cost_usd, ledger_records, ledger_cost_unknown_records, statement_tokens, statement_cost_usd, token_delta, cost_delta, matched}], ledger_only_providers[], statement_only_providers[], ledger_cost_unknown_records, reconciled}`（`ledger_cost_unknown_records` 为全账本未知成本记录总数）。
- 非法 statement（缺 provider / 负值 / 坏 JSON/CSV / 空）→ `ValueError`（含行号/字段），**不写审计**；`statement_path` 不存在（无 adapter 时）→ `FileNotFoundError`。有效 statement（无论是否一致）→ 审计 `budget.reconcile`（`actor`，`details` 含 `reconciled`、`statement_path`、`providers`、only 列表）。对账**不改账本**。
- CLI：`reconciled=true` exit 0；`false` 仍输出报告、exit 1；非法 → stderr 单行、exit 1、无 traceback。

## 12. 验收对照（issue #158）

| 验收标准 | 实现 / 证据 |
|---|---|
| 策略可配置并有 dry-run 报告；命中清理条件的 run/artifact 被准确删除或归档 | `[retention]` + `RetentionPolicy`；`plan_retention` → `retention-plan/1`（只读）；`apply_retention` → delete / `.se/archive/<id>`（+ restore）；`se gc` sealed-only；`se.run` 自动清理。测试：`test_retention_policy/plan/apply/gc`、`test_governance_cli`、`test_retention_auto`；verify `ticket_158b–f` |
| 预算阈值可触发告警与可控暂停/拒绝，不会静默丢失任务状态 | `BudgetPolicy` 四 scope token/USD；`evaluate_budget` warn/exceeded；`record_spend` 审计 crossing；`warn`/`pause`(+resume 一次宽限)/`reject`(NEEDS_HUMAN + config_error，不耗 attempt)；状态 12 键/20 事件/attachments 保留。测试：`test_budget_ledger`、`test_budget_gate`；verify `ticket_158g/h` |
| 清理与预算操作有审计事件、测试与恢复说明 | `.se/audit.jsonl` `ops-audit/1`（§7 事件目录）；`read_audit` / `se retention audit`；`test_ops_audit` 及各治理测试；恢复手册 §4；`docs` 本节 + D-110~D-117 |
| 封存只读与 v1 现有目录契约保持兼容；涉及边界决策产出 ADR | 只整 run 目录删/移；不写 run 目录；不改既有 state 顶层键 / 事件表 / manifest；默认全关；`se run` 默认行为不变；ADR D-110~D-117；`doc_check` 0 ERROR |

## 13. 已知限制与后续

- 无 UI 面板 / 无外部通知 / 无自动清理 sidecar；`audit.jsonl`、`ledger.jsonl` 只追加、无轮转（人工处理）。
- 无 worktree / cache / `.se/tmp` 清理；无按 artifact 类型 / 单文件清理。
- 无真实 provider 账单 API 连接器（仅 JSONL/CSV + adapter）；无跨 run 预算周期（global=全账本）；无成本估算；无采样。
- 闸门不做运行中截断；`reject` 后同一配置的 retry 会再次被拒（需新 run 调整预算）；预算暂停时「宽限」需人工 resume 一次。
- 并发：治理侧车按单写者设计（与 `se.run` 单写 `state.json` 一致）；多进程同时 apply/pin 无锁。
- Windows：>MAX_PATH 的 runs 子树用 extended-length 路径支持（枚举/大小/删除/移动）；不解析 8.3 短名；`LongPathsEnabled=1` 的环境同样工作。`--older-than` 上限 36500d。`--runs-dir` 必须放在叶命令之后。
- **合并 main（2026-12-20）**：`se gc` 基线已是 main #62（三字段 JSON / 0-1-2 退出码 / corrupt 口径）；本票以 `se.retention.gc_runs` 为引擎 + `se.cli._internal.gc` 适配层，保留 #62 CLI 契约并叠加 pins/protect/needs-human/审计/长路径/别名/上限；`state` 13 键、事件表 28 条、manifest 9 键为 main 现状。
- 与 #157 的 D/G 编号可能冲突（#157 D-110~D-115 / G-101~G-108；本票 D-110~D-117 / G-101~G-109 —— 合并时按先合者重排）。
