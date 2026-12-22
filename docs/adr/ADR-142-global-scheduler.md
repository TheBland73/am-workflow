# ADR-142 · 全局多 run 调度与资源配额（单机外围模块）

- 状态：accepted
- 日期：2026-12-15
- 关联：Issue #142、D-007、D-013、D-015、D-019、D-021、D-107
- 范围：`src/se/scheduler/`（领域包 G-72，公开 API 仅在包根 `__init__.py`）、`src/se/cli/__init__.py` 的 `se schedule` 子命令、`tests/unit/test_scheduler.py`、`tests/e2e/test_schedule_cli.py`

## 1. 背景与约束

v1 的 D-021 规定“一个编排器进程只服务一个 run”；B 域 spec-runtime §6 明确把“一个进程管理多个 run 的全局调度器”列为 v1 范围外。Issue #142 要求在不侵入 v1 单 run 编排器内部状态机的前提下，交付一个**单机外围独立模块**：全局队列与优先级、并发与资源配额、预算闸门、崩溃恢复，并且全程离线可测。

硬约束：

- 不引入外部数据库、消息队列或付费 API；持久化只用本地 JSON 文件。
- 不改 v1 单 run 编排器（`src/se/orchestrator/`）的任何内部状态机；scheduler 只读写自己的状态目录。
- 单台机器、单写者：同一 `state_dir` 同一时刻只由一个调度进程写入（与 D-007 / D-015 的单写者约定一致）。
- 崩溃恢复语义对齐 D-013：JSON 检查点 + 启动对账；事件日志只做审计，不参与恢复。

## 2. 与 v1 单 run 模式（D-021）的接口边界

| 维度 | v1 单 run 编排器 | v2 全局调度器（本 ADR） |
|---|---|---|
| 进程模型 | 一进程一 run | 一进程管理多个 run 的队列条目（单机） |
| 状态文件 | `runs/<run-id>/state.json` | `<state_dir>/queue.json`（独立路径，默认 `.se/scheduler/`） |
| 审计日志 | `runs/<run-id>/events.jsonl` | `<state_dir>/events.jsonl`（JSON Lines，只追加） |
| 控制面 | `runs/<run-id>/control/` 文件通道 | `se schedule pause/resume` 修改队列状态 |
| 执行器 | `CliAgentExecutor` / `DirectModelExecutor` / `PlanningExecutor` | 可注入的 `TaskExecutor` 协议（`TaskExecution -> ExecutionResult`） |

边界规则：

1. scheduler 不读取、不修改 `runs/<run-id>/state.json`；v1 run 目录仍是 run 内状态的唯一真源。
2. scheduler 的“run”是调度层的 run 标识与任务项集合（`RunSpec`），不是对 v1 `state.json` 的镜像。v2 若要把 v1 run 接入，只需在调度层注册一个把它们映射成任务的适配器，不改 v1 编排器。
3. scheduler 不创建 worktree、不碰 git、不写 `artifacts/`；这些仍归 v1 编排器与 `GitAdapter`。
4. `se schedule run-queue` 在未注入外部执行器时使用内置 ack 执行器（不执行任何外部命令，只驱动队列状态），用于离线演练、配额与崩溃恢复测试；真实执行由调用方注入 `TaskExecutor` 实现（由后续 v2 接入票提供适配器）。

## 3. 与分布式多机（#140）的接口边界

#140 的多机协调（跨节点租约、远程队列、分布式锁）不在本模块内实现。本 ADR 只锁定单机语义，并预留三个替换点：

- **队列存储**：本模块用 `queue.json` 原子写；多机接入时以同一份状态结构换成共享协调实现，调度决策规则（优先级 + 老化 + 轮转）保持在 `Scheduler` 内。
- **执行器**：`TaskExecutor` 是纯调用协议，跨机执行只需换成远程调用实现，不改配额与预算判定。
- **事件/审计**：`events.jsonl` 的结构（`seq` + `ts` + `type` + 字段）可作为跨节点审计汇聚的统一记录格式。

本模块**不**做：跨机器全局并发控制、远程进程存活检测、网络分区容错、分布式时钟统一；这些归 #140。单机模块不凭空假定多机一致性。

## 4. 队列、优先级与公平调度策略

- **入队单位**：一次 `enqueue` 提交一个 `RunSpec`（`run_id`、任务项 `TaskSpec` 列表、`priority`、`max_concurrency`、可选 `budget`）。任务项携带 `model` / `kind`。
- **出队排序**：候选任务按 `(有效优先级降序, 上次服务轮次升序, run 入队顺序, run 内任务顺序)` 选出。
  - 有效优先级 = `run priority + 等待老化加成`；
  - 老化加成 = `(当前派发轮次 tick - last_served[run_id]) // aging_steps`；
  - 每次某 run 被派发任务后，`tick += 1` 且 `last_served[该 run] = tick`。
- **同优先级公平**：用 `last_served` 轮次打破平局，同优先级 run 轮转出队，不允许一个 run 无限占槽。
- **防饥饿**：老化加成让低优先级 run 在有限步内提升有效优先级并至少获得一次派发机会（`aging_steps` 默认 3；可配置）。
- **配额校验（派发前）**：全局并发 `max_concurrency`、per-run `max_concurrency`、`model_limits[model]`、`kind_limits[kind]` 四项同时满足才派发；任何一项满额则该任务跳过，继续尝试下一个候选，**不超卖**。`model_limits` / `kind_limits` 用于按模型或任务维度做资源配额校验。
- **持久化**：`queue.json` 采用同目录临时文件 + `flush` + `fsync` + `os.replace` 的原子替换（D-015 同款约定）。`state_dir` 内默认只保留 `queue.json` 与 `events.jsonl`。

## 5. 预算闸门与退出码

预算作用域为 run（`RunSpec.budget`），累计口径是该 run 全部任务项的 token / 金额 / 耗时 / 尝试次数。每个 `Budget` 支持四个阈值：

| 阈值字段 | 触发判定 | 记录值 |
|---|---|---|
| `max_tokens` | 累计 `tokens > max_tokens` | 实际累计与阈值 |
| `max_cost` | 累计 `cost > max_cost` | 实际累计与阈值 |
| `max_duration_s` | 累计 `duration_s > max_duration_s` | 实际累计与阈值 |
| `max_attempts` | 下一次派发会使累计 `attempts + 1 > max_attempts` | 预计尝试数与阈值 |

- **策略**：`on_exceed` 取 `pause` 或 `terminate`，并记录在超限 run 的 `budget_exceeded`。
  - `pause`：暂停整个调度器（队列状态 `paused=true`），已运行任务允许收尾；未派发任务保留在队列，`resume` 后可继续。
  - `terminate`：该 run 置 `terminated` 且其排队任务置 `terminated`，未派发任务不再执行。
- **可审计事件**：每次闸门触发追加一条 `budget_exceeded` 事件，字段含 `run_id`、`task_id`、`resource`、`used`、`limit`、`policy`、`action`（`paused` / `terminated`）、`pre_dispatch`。
- **锁存与恢复**：同一 run 已有 `budget_exceeded` 时不重复触发。`resume` 清除调度器暂停标志与各 run 的 `budget_exceeded`（人工覆盖）；由于预算累计值不重置，后续任务完成若仍超阈值会再次触发。
- **明确退出码**（`run_until_idle` 与 `se schedule run-queue` 的进程退出码）：

| 退出码 | 常量 | 含义 |
|---|---|---|
| 0 | `EXIT_OK` | 全部任务完成且无失败、无预算/暂停 |
| 1 | `EXIT_TASK_FAILED` | 有任务失败或执行器抛异常 |
| 2 | `EXIT_USAGE` | 命令行/参数用法错误（argparse 与本模块约定的保留码） |
| 3 | `EXIT_BUDGET_PAUSED` | 预算超限且策略为 pause |
| 4 | `EXIT_BUDGET_TERMINATED` | 预算超限且策略为 terminate |
| 5 | `EXIT_PAUSED` | 人工暂停导致仍有待派任务 |

## 6. 崩溃恢复语义

- **检查点**：每次状态变化先原子替换 `queue.json`；审计事件（`budget_exceeded`、`queue_recovered`）在状态写盘后追加到 `events.jsonl`。状态真源始终是 `queue.json`，事件日志不参与恢复（D-013）。
- **启动对账**：构造 `Scheduler` 时若发现任务状态为 `running`（上次进程崩溃/被杀时在途），把该任务改回 `queued`，保留其已消耗的 `attempts`（对齐 v1 “中断的尝试计一次”），并追加 `queue_recovered` 事件（列出被恢复的任务）。
- **已完成不重跑**：`done` / `failed` / `terminated` 任务保持终态，恢复后不会被再次派发。
- **不丢队列**：`queued` 任务原样保留；因崩溃未写入的完成结果按在途任务重新排队处理（至少一次语义，不承诺“恰好一次”外部副作用）。单写者假设下，同一 `state_dir` 不允许两个调度进程并发写入。

## 7. 备选方案与放弃理由

1. **直接改 v1 编排器支持多 run**：侵入单 run 状态机，回归面大，违背 D-021 / Issue #142 的外围约束。
2. **SQLite / Redis / 消息队列**：违反“本地 JSON、无外部依赖、离线测试”硬约束，也偏离 v1 D-007 的状态真源约定。
3. **严格优先级（无老化）**：高优先级 run 持续入队会饿死低优先级 run。
4. **只做全局并发、不做 per-run/模型/任务维度配额**：单 run 可以占满全部槽，模型或任务维度无上限，无法避免超卖。
5. **预算超限仅记录不阻断**：无法满足“超限暂停/终止 + 审计事件 + 明确退出码”的验收要求。

## 8. 验收与测试映射

| 验收项 | 离线测试 |
|---|---|
| 多 run 入队、优先级 + 公平/防饥饿出队、队列 JSON 原子持久化 | `tests/unit/test_scheduler.py`（公平、老化、轮转、重启加载、原子文件校验） |
| 全局并发 / per-run / model / kind 配额不超卖 | `tests/unit/test_scheduler.py`（手动 dispatch 计数 + `run_until_idle` 多线程屏障实测并发峰值） |
| 预算 token/金额/耗时/尝试次数闸门，pause/terminate 与退出码、审计事件 | `tests/unit/test_scheduler.py`（参数化各阈值与策略）、`tests/e2e/test_schedule_cli.py`（CLI 退出码 3/4） |
| 模拟进程崩溃恢复：不丢队列、不重复执行已完成任务 | `tests/unit/test_scheduler.py`（子进程 `os._exit` 真实崩溃 + 重启对账） |
| v1 单 run 全量回归零退化 | 全量 `uv run pytest`（含既有 e2e）与门禁命令 |
| CLI 子命令 enqueue/status/pause/resume/run-queue | `tests/e2e/test_schedule_cli.py` |
