# 事件契约变更记录

本目录是事件名与 payload 的**契约投影**，唯一源仍是 `backend/app/` 里的调用点。

## 生成与校验

- `events.json` 由 `tools/events_snapshot.py --write` 生成，覆盖两类：
  - `events`：`emit(...)` / `rc.emit(...)`，事件总线落库事件；
  - `transport_events`：`emit_token(...)`（`node_token`）与 `plan_bus.publish(...)`
    （`plan_token` / `plan_generated` / `plan_failed`），只在内存或计划 SSE 上传输。
- 常量事件名（如 `EVENT_RUN_PAUSED`）按跨模块常量解析：定义在
  `backend/app/engine/events.py:30-31`，调用点在 `backend/app/api/runs/control.py:42`。
- `--check` 双向比对：代码里有调用点而快照缺失、或快照里有而代码里找不到，都退出 1。
  改事件名或新增事件时，同一个 PR 里跑 `--write` 并提交。
- `payloads/<event_name>.schema.json` 手写，只覆盖前端 reducer 真正读字段的事件；
  名字必须出现在上面的清单里，否则 `--check` 报错。当前覆盖 8 个：
  `run_finished`、`run_error`、`run_stopped`、`node_token`、`plan_token`、
  `plan_generated`、`plan_failed`、`gate_requested`。
- 清单条数与 `docs/refactor/plans/04-过程资产.md:235` 的「46 个」不同：S12 落地时
  代码实有 48 个 emit 事件名，差异来自按跨模块常量解析出的 `run_paused` / `run_resumed`，
  以实测为准。

## 2026-12-09 · S18 CLI 与预算

新增 `budget_extended`（JSON 清单由 `--write` 重生成，emit 总数 51 → 52）：

- `budget_extended`：美元预算扩展门被批准，payload
  `{gate_id, used_tokens, limit_tokens, used_usd, limit_usd, requested_extra, budget_usd}`。

它是诊断/账本事件，前端暂不消费，因此不补 `payloads/*.schema.json`。

## 2026-12-09 · S15 执行面

新增两个事件（JSON 清单由 `--write` 重生成，emit 总数 49 → 51）：

- `tool_denied`：工具被边界拒绝，payload `{tool, code, message}`，只在
  `Toolbox` 绑定了 run 时发出；
- `proc_tree_killed`：命令超时后回收整棵进程树，payload
  `{command, reason, timeout_s}`。

两者都是诊断事件，前端暂不消费，因此不补 `payloads/*.schema.json`。

## 兼容性规则

| 变更 | 版本动作 | 同一个 PR 必须同改 |
| --- | --- | --- |
| payload 增字段 | minor（不升 major） | schema 的 `properties`；前端不读新字段可不动 reducer |
| payload 删字段 / 改字段名 / 改类型 | major | schema、前端事件文案（`frontend/src/pages/run/format.ts:54~eventText`）、`docs/CONSTRAINTS.md` 的契约面清单 |
| 事件改名 / 删除 | major | 清单重生成、payload schema 改名、前端订阅清单（`frontend/src/api/client/streams.ts`）与 reducer |
| 新增事件 | minor | 清单重生成；若前端要消费，补 schema 与订阅 |

`node_token` / `plan_token` 是高频流式事件：**只许加字段，不许改名字**，改名等于让前端
静默丢流。`transport_events` 不落库，不能拿事件表回溯，因此 schema 是它们唯一的契约。
