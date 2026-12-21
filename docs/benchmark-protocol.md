# 基准评测协议（Issue #138）

> 状态：定稿｜依据：`docs/DECISIONS.md` D-110、`docs/glossary.md` G-101 ~ G-105
> 公开入口：`se.benchmark` 包根（`load_plan` / `score_run` / `run_benchmark` / `render_report_markdown`）；CLI：`se benchmark run --tasks <path> --configs <path> --out <dir>`
> 范围：v1 端到端验收通过之后的**度量层**，不替代 v1 验收，也不修改任何已有 `runs/<run-id>/`。

## 1. 适用边界

- **v1 端到端验收**回答“教务管理系统能否端到端跑完并交付可运行产物”，是是否交付的门槛；本协议**不替代**它。
- **基准评测**回答“同一任务在相同环境、不同 harness / 模型 / 角色配置 / 提示词与上下文策略下，结果是否可复现、可比较，成本与人工介入差多少”。它只读 run 数据，产出固定格式报告。
- 评测不会改写已封存 run，也不向任何已有 run 目录写入；新 run 只落在 `--out` 目录下的 `runs/`。
- 本协议不自动调参、不自动选冠军；报告只呈现可比事实。
- 本仓库的实现与测试全程离线：`SE_PROVIDER` 必须保持未设置；测试使用确定性 `PlanningExecutor`、假 CLI harness 与合成 run，不调用任何付费 API。

## 2. 协议输入

### 2.1 任务清单（`--tasks`）

```json
{
  "schema_version": "se-benchmark-protocol.v1",
  "tasks": [
    {
      "id": "calculator",
      "title": "计算器",
      "idea": "build a calculator",
      "version": "1.0.0",
      "tags": ["cli"]
    }
  ],
  "select": ["calculator"]
}
```

- `tasks` 非空；`id` 唯一且匹配 `^[a-z0-9][a-z0-9._-]*$`；`title` / `idea` / `version` 非空；`tags` 可选。
- 可选的 `select` 是任务 id 数组，用于固定本次评测的任务子集；选中结果为空或引用未知 id 时拒绝。
- `tasks` 必须是非空数组；任务项缺少 `id` / `title` / `idea` / `version` 或 id 不合法时拒绝。
- 任务清单本身只读；评测前后都会校验其哈希未变化。

### 2.2 配置清单（`--configs`）

```json
{
  "schema_version": "se-benchmark-protocol.v1",
  "configs": [
    {
      "name": "baseline",
      "version": "cfg-1",
      "path": "configs/baseline.toml",
      "labels": {"note": "offline"}
    }
  ],
  "repeats": 2,
  "budget": {
    "max_runs": 20,
    "max_seconds_per_run": 300,
    "max_tokens_per_run": 100000,
    "max_cost_per_run": 1.0
  },
  "retry": {"max_retries": 1, "on_failure": ["runner_error", "gate_failed"]},
  "pricing": {"input_per_million": 0.0, "output_per_million": 0.0},
  "export": ["json", "markdown"]
}
```

- 每个配置项必需 `name`、`version`、`path`；`path` 相对配置清单所在目录解析，指向一个 `se.toml` 形态的配置文件，由 `se.config.load_config` 加载。
- 结果快照写入**模型 / harness / 配置版本**：`config_hash` 是加载后完整配置的规范 JSON SHA-256；同时记录 `model`（`model.name` 或 `model.provider`）、`harness`（`harness.default`）与配置项 `version`。
- `repeats` 是每个“任务 × 配置”的重复次数（>= 1）。
- `budget` 全为可选，缺省为无上限；`max_runs` 限制总执行次数（含重试），`max_seconds_per_run` / `max_tokens_per_run` / `max_cost_per_run` 是单次 run 上限。
- `retry.max_retries` 是同一单元的额外重试次数；`retry.on_failure` 是允许重试的失败分类集合（见 §4.2），缺省仅在配置了重试时包含 `runner_error`。
- `pricing` 是可选的全局每百万 token 单价；缺省为 0。
- `export` 只能取 `json` / `markdown` 的子集，缺省两者都导出。

## 3. 执行与环境快照

1. 输出目录 `--out` 下建立 `runs/`；新 run 一律由 `se.run(task.idea, config=<配置>, runs_dir=<out>/runs)` 创建，run-id 继续使用既有“时间戳 + 短哈希”规则。
2. 报告头部记录执行环境（Python 版本、平台、`se` 版本）；每个 run 的 `manifest.config` 与报告 `protocol.configs[]` 记录配置哈希、模型、harness 与配置版本。
3. `se.run` 是否调用真实 provider 由配置与 `SE_PROVIDER` 决定。离线评测必须使用离线配置（假 harness / `PlanningExecutor`）。
4. 失败是数据：单次 run 抛错记为 `runner_error`，仍进入报告；是否重试由 `retry` 决定。
5. 预算：`max_runs` 耗尽后剩余任务单元记入 `skipped`；单次 run 超过 `max_seconds_per_run` / `max_tokens_per_run` / `max_cost_per_run` 时 `failure_class = "budget_exceeded"`，硬结果仍保留原始事实。

## 4. 只读指标与评分口径

`se.benchmark.score_run(run_dir, pricing=...)` 只读以下数据，不写回任何文件：

| 数据来源 | 用途 |
|---|---|
| `manifest.json` | run-id、`created_at` / `sealed_at`、idea、配置快照、版本、角色 |
| `state.json` | run 状态、任务与尝试（`tasks[].attempts[].outcome` / 起止时间）、`evaluation` 字段 |
| `artifacts/` | 产物目录（只读存在性检查） |
| `logs/**/*.json` | 可选的结构化 `usage` 记录，用于 token 与成本 |
| `control/done/*.json`、`evaluations/*/human-decisions/*.json` | 人工介入证据 |

报告的每条 `runs[]` 记录以 `run_id` 关联回 `<out>/runs/<run-id>/` 下的 manifest、artifacts、changelog 与项目 git log（这些文件由 run 本身持有，评测不改写）。

### 4.1 指标定义

| 指标 | 口径 |
|---|---|
| **硬结果**（hard result） | `pass` 当且仅当 `state.status == "completed"`、`manifest.sealed_at` 非空且 `state.tasks[]` 全部 `DONE`；否则 `fail` |
| **任务完成率** | 每个 run 的 `DONE` 任务项数 / 任务项总数；汇总为各最终 run 的算术平均 |
| **质量门通过率** | 每个 run 中 `outcome == "PASS"` 的尝试次数 / 尝试总数；汇总为算术平均 |
| **返工率** | 每个 run 中尝试次数 > 1 的任务项数 / 有尝试记录的任务项数；汇总为算术平均 |
| **人工介入率** | 命中任一人为信号（`control/done/` 命令、`evaluations/*/human-decisions/`、`state.evaluation.waiting_human` / `human_decision_ids`、run 处于 `needs_human` / `paused`）的最终 run 数 / 已执行 run 数 |
| **总耗时** | 每个 run 的 `manifest.created_at` 到 `sealed_at` 的墙钟秒数（缺失时退化为任务尝试耗时之和），所有执行次数求和 |
| **token** | `logs/**/*.json` 中结构化 `usage` 的 `input_tokens` / `output_tokens` / `total_tokens` 求和；无记录时为 0 |
| **成本** | 按 `pricing` 对 token 计费并四舍五入到 6 位小数；无 usage 或单价为 0 时为 0 |
| **失败分类** | 见 §4.2；每行一个封闭值 |

> 说明：当前 v1 run 契约不把 token 级 usage 写入事件或状态；本协议从 `logs/**/*.json` 旁路读取，缺失时记为 0，绝不编造数字。

### 4.2 失败分类（封闭集合）

`budget_exceeded`、`contract_failed`、`drift`、`gate_failed`、`interrupted`、`needs_human`、`none`、`not_completed`、`paused`、`runner_error`、`unknown`。

- 硬结果为 `pass` 时最终分类为 `none`；否则优先取尝试结果映射（`FAIL_GATE` → `gate_failed`、`FAIL_CONTRACT` → `contract_failed`、`FAIL_INTERRUPTED` → `interrupted`、`NEEDS_HUMAN` → `needs_human`、`FAILED_DRIFT` → `drift`）；无匹配时按 run 状态给出 `needs_human` / `paused` / `not_completed`。
- 单次 run 超过预算时 `failure_class = "budget_exceeded"`；`max_runs` 耗尽后的单元记入 `skipped`，不虚报执行结果。
- 执行器抛错记为 `runner_error` 并附 `runner_error` 原因。

### 4.3 报告与稳定对比

- `--out/report.json` 是完整固定格式报告；`--out/report.md` 是同一事实的人读导出。两者覆盖同一 output 的旧报告，不触碰 `runs/`。
- `report.json` 顶层包含：`schema_version`（`se-benchmark-report.v1`）、`generated_at`、`protocol`、`summary`、`runs`、`skipped`、`stable`、`readonly`。
- `runs[]` 每条含：`task_id`、`config`、`repeat`、`attempt`、`run_id`、`hard_result`、`failure_class`、`task_completion_rate`、`gate_pass_rate`、`rework_rate`、`human_intervention`、`duration_s`、`total_tokens`、`cost_usd`。
- `stable` 是去除 run-id、路径、时间戳与墙钟耗时的确定性投影（配置快照、任务清单与每条最终结果的指标）；`stable.signature` 是它的规范 JSON SHA-256。相同配置重复运行只要指标一致，签名就一致，可用于稳定对比；run-id 与耗时仍保留在 `runs` 中供追溯。
- **只读校验**：执行前对 `<out>/runs` 中已有文件记录 SHA-256 与 `mtime_ns`，执行后逐一比对；任何既有文件变化或任务/配置输入变化都抛 `BenchmarkReadonlyError`，不产出“看似成功”的报告。

## 5. 复现与结果解读

```bash
se benchmark run --tasks tasks.json --configs configs.json --out benchmark-out
```

- 输出：标准输出打印报告路径（`benchmark-out/report.json`）；退出码 0 表示协议执行完成（单次 run 失败仍是数据，不使命令失败）；协议/输入/只读违规返回 1。
- 复现一个历史 run 的指标：直接调用 `se.benchmark.score_run(path)`；它不创建或修改任何文件。
- 解读顺序：先看 `summary.runs_succeeded` / `summary.runs_failed` 与 `failure_categories`，再看 `rework_rate`、`human_intervention_rate`、`total_tokens` / `total_cost_usd`，最后按 `runs[].run_id` 回到 `runs/<run-id>/` 核对 manifest、artifacts、changelog 与 git log。
- 对比时固定 `protocol.tasks`、`protocol.configs[].config_hash`、`protocol.repeats` 与 `pricing`；不要跨不同 task 集合比较合计值。
- 已知边界：token/成本依赖日志中的 usage，v1 契约未强制记录；因此离线假执行的 0 token 表示“未观测到”，不是“免费”。
