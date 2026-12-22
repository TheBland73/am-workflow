# ADR-145 · 精确重跑单轮或单节点 / 可控重放

- 状态：已采纳（Issue #145，v2）
- 适用范围：编排器 `src/se/orchestrator/`、CLI `se replay`、离线回归 `tests/unit/test_replay.py`
- 相关术语：G-29 run、G-49 任务项、G-50 票、G-53 尝试、G-61 文档产物（`docs/glossary.md`）

## 1. 背景

v1 的 `rerun-ticket` 只接受任务项 ID，轮次由编排器按 `已有 attempts 数量 + 1` 自动计算，
不能指定某一轮尝试，也不能只重放某一张票（例如一次失败的文档票、编码票或 review 票）。
`docs/spec-runtime.md:150` 与 `docs/spec-orchestrator.md:341` 明确把「精确重跑某一轮」归入 v2。

本 ADR 定义 v2 的**精确重放**：在源 run 完全只读的前提下，把某一张终态票从指定 attempt
重跑一次，把新结果、来源链与下游失效标记落到独立的新 run 目录。

## 2. 粒度选择

- **最小单位 = 一张票（G-50）**：一次重放只重跑一张票；不复用源 run 的 worktree，不批量重跑整条票链。
- **尝试选择**：`--attempt <n>` / `attempt=N` 指定源尝试序号（`ticket.attempt_no`）。
  - 传入精确票 ID（`<task-id>-a<attempt>-<node-id>`）且未传 `--attempt` 时，取该票自身的 `attempt_no`；
  - 两者同时给出时必须一致，否则返回 `attempt_mismatch`；
  - 传入任务项 ID（如 `P-PROPOSAL`、`T1.1`）且给出 `--attempt` 时，取该任务项该轮的主票
    （同一轮存在 review 子票时优先非 reviewer 票）；未给出 `--attempt` 时取该任务项最新一轮。
- **指定文档票**：`P-DISCUSSION` / `P-PROPOSAL` / `P-REQUIREMENT` / `P-SPEC` / `P-DESIGN` /
  `P-TEST` / `P-TASK` 的 `doc` 票可直接按票 ID 或任务项 ID 重放；`review` 文档票同样按票 ID 重放。
- **只允许终态票**：`DONE` / `FAILED` / `FAILED_DRIFT` / `NEEDS_HUMAN`；`QUEUED` / `RUNNING`
  返回 `ticket_not_replayable`。

## 3. 原 run 绝对只读策略

源 run 目录在整个重放过程中只被**读取**：校验只读 manifest / state / artifacts / project git，
复制 artifact 与 project 到新目录；任何状态、事件、artifact、manifest 都不回写源目录。

- **落盘位置 = 新 run 目录**：通过 `RunStore.create_run()` 分配新的 `<timestamp>-<8hex>` run-id，
  目录布局沿用 D-015；新目录 `runs/<replay_id>/` 额外写入根级 `replay.json`（派生记录）。
- **来源链**：新 run 的 `manifest.json`、`replay.json`、新票、新尝试记录、事件均带
  `source_run_id`、`source_ticket_id`、`source_attempt`、`replay_id`（其中 `replay_id` = 新 run-id）。
- **worktree 隔离**：编码 / 测试代码重放把源 `project/` 只读复制到新 run 的 `project/`，
  `reset --hard` 到源票记录的 `git_base`（缺省回退到 manifest 记录的 base），再在新 run 的
  `.se/worktrees/<replay_id>/` 下切 worktree；源 run 的 `.git` 与 worktree 不被写入。
- **新结果封存**：新 run 的 manifest 写 `sealed_at` 与 `git_base`，新 run 自身不可再被追加；
  源 run 的 `state.json` / `manifest.json` / `events.jsonl` / `artifacts/` 字节级不变（测试逐文件 sha256 断言）。

## 4. 前置校验规则（任一项不一致即拒绝）

校验在创建新 run 之前完成；失败抛 `ReplayError`（CLI 返回退出码 1 + JSON `{"ok": false, "error": {code, message, details}}`），
`details` 带 `expected` / `actual` 等可复核字段。

| 检查项 | 计算方式 | 失败 code |
|---|---|---|
| 输入哈希 | 从源票重建派发前的票对象（去掉 `status`/`evidence`/`error`/`verdict`/`rubric`，`evidence={}`、`input_hash=""`、还原 `QUEUED` 或 `RUNNING` 状态），按 `sort_keys` 规范化 JSON 后 SHA-256，与票记录 `input_hash` 对比 | `input_hash_mismatch` |
| 上游文档版本 | 读取 `artifacts/*.md` 的 frontmatter；按 D-069 计算 `version = sha256(去 version 行、逐行 rstrip、LF 连接)[:8]`，必须等于 frontmatter `version`；所有 `depends_on` 的 `doc@version` 必须存在且等于目标文档当前 version；规划票按固定上游表、编码 / review 票要求 `task`/`design`/`test` 存在 | `upstream_version_mismatch` |
| 配置快照 | 先核对源 `manifest.config == state.config`，再核对当前 `Config`（`dataclasses.asdict`）与源快照的规范化 JSON 哈希一致 | `config_snapshot_mismatch` |
| git base | 源 `project` 的 `main` HEAD 必须等于 `manifest.git_base`（新 run 封存时记录）；源票若带 `git_base`，该 commit 必须存在于源仓库 | `git_base_mismatch` |
| 目标票 | 必须存在且为终态（见 §2） | `ticket_not_found` / `attempt_mismatch` / `ticket_not_replayable` |

补充：旧 run 的 `manifest.git_base` / 票级 `git_base` 缺失时按兼容策略回退（不拒绝，并在新 replays
记录中写入本次实测 `git_base`）；源 run 无法解析返回 `source_run_invalid`，源 run 不存在返回 `source_run_not_found`。

## 5. 下游失效标记与对比摘要

- **受影响范围**：源 `state.tasks[].deps` 的传递下游（不含目标任务本身）；`mark_downstream_stale=False`
  可关闭标记。
- **标记方式**：只写新 run 的派生 `state.json`（源 run 不动）：
  - `stale: true`
  - `stale_reason: "upstream task <target> replayed"`
  - `stale_source_task_id: <target>`
  - `status: "TODO"`（待重派；不新增状态枚举值，沿用任务状态封闭集合）
- **下游不自动执行**：本票只负责显式标记 stale / 待重派与输出摘要；实际重派留给后续调度或人工。
- **新旧对比摘要**（`replay.json.comparison` 与 CLI 返回 JSON 同一份）：
  `summary`、`source_status` / `replay_status`、`source_outcome` / `replay_outcome`、
  `status_changed` / `outcome_changed`；文档票附 `artifact`（`old_sha256` / `new_sha256` /
  `old_version` / `new_version` / `changed`）；编码票附 `changed_paths`；`replay.json.stale_tasks`
  列出全部失效下游任务项。
- `graph.json` 作为冻结模板字节级复制到新 run，不因 stale 标记改写。

## 6. CLI 与公开入口

- 公开入口：`se.orchestrator.replay_ticket` / `se.orchestrator.ReplayError`（同时从包根 `se` 暴露），
  返回结构化 dict（`ok`、`replay_id`、`replay_dir`、`source_run_id`、`source_ticket_id`、
  `source_attempt`、`status`、`outcome`、`comparison`、`validation`、`stale_tasks` 等）。
- CLI：`se replay <run-id> --ticket <id> [--attempt <n>] [--runs-dir <path>]`，成功打印 JSON 并返回 0，
  校验拒绝打印结构化 JSON 并返回 1。
- 默认执行器离线确定性：`direct` 票用 `PlanningExecutor`，`cli` 票按 `[harness]` 配置构建；
  不主动配置或调用外部付费 API（`SE_PROVIDER=1` 仍是显式 opt-in，离线测试不设置）。
