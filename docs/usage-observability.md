# 用量观测（Usage Observability）：tool / token 契约与账本

> 状态：现行（2026-12-18，D-127 ~ D-132 / #157；2026-12-30 以 PR #178 集成，编号重映射并同步最终 run 模块）
> 实现：`src/se/usage/`（契约 · 聚合 · 账本 · 查询 · 保留）、`src/se/runtime/_internal/usage.py`（提取）、`src/se/orchestrator/_internal/orchestrator.py`（接线）、`src/se/cli/`（`se usage`）、`src/ui/`（只读面板）
> 上游：[F-observability.md](F-observability.md)（观测与 UI 边界）、[spec-runtime.md](spec-runtime.md) §4.14、[spec-ui.md](spec-ui.md) §8、[spec-infra.md](spec-infra.md) §1.3 / §2.1
> 术语：G-120 用量账本 · G-121 用量记录 · G-122 用量摘要 · G-123 用量上报 · G-124 上报降级 · G-125 工具调用统计 · G-126 用量保留 · G-127 成本观测

本文件回答：tool / token / 成本 / 延迟怎么**记**（契约与来源）、**写在哪**（账本与封存）、**怎么查**（CLI 与 UI）、**怎么脱敏与保留**、以及**失败时怎么降级**。

---

## 1. 定位与边界（D-127）

用量观测是**旁路账本**，不是第二条状态真源：

| 关注点 | 决定 |
|---|---|
| 落在哪 | `runs/<run-id>/usage.jsonl`（append-only，一条 `usage-record/1` / 次执行）＋ `runs/<run-id>/usage.json`（`usage-summary/1` 聚合快照，随账本原子重写） |
| 不改变什么 | 既有 `state.json` 顶层键（main 现 13 键）不新增；`events.jsonl` 仍是既有事件表（main 现 28 条，**不新增 `usage_*` 事件**）；`manifest.json` 字段集不变；tickets / attempts / outcome / 门 / 审查 / 合并 / 封存判定完全不引用 usage |
| 生命周期 | 每次执行（`_dispatch` 覆盖 planning / discussion / doc / coding 等票；`_run_review` 覆盖 reviewer）完成后写一条；在对应 `_persist` 与 `manifest.sealed_at` **之前**写完；封存后不再写 usage |
| 默认开关 | `[usage] enabled = true`（默认采集）；`false` 时完全不写 usage 文件，调度 / 封存照常，查询优雅提示“无 usage 记录” |
| 失败时 | 采集、解析、写账本的任何异常都被吞掉（best-effort）：不改变票状态、outcome、attempt 计数、run 状态或封存（D-131） |
| 与 #158 的边界 | 本票只提供 usage 侧车的过期清理能力（`se usage prune`，只动 `usage.jsonl` / `usage.json`）；run / artifact 的通用保留、自动清理、成本预算阈值与告警归 #158，不在本票实现 |
| 数据规模 | 每**次执行**一条聚合记录（不是逐 token / 逐事件明细）；不含 prompt、stdout/stderr、result、tool 参数/结果、凭据；不联网、不新增子进程 |

---

## 2. 指标契约（`usage-record/1` 与 `usage-summary/1`，D-129）

JSON Schema 常量由 `se.usage` 包根导出（单源）：`USAGE_RECORD_SCHEMA`、`USAGE_SUMMARY_SCHEMA`，`$id` 分别为 `usage-record/1`、`usage-summary/1`；`validate_usage_record(value)` / `validate_usage_summary(value)` 对非法值抛 `ValueError`（消息含字段路径），合法值通过。校验器覆盖本契约用到的 JSON-Schema 子集（`type` / `const` / `enum` / `required` / `properties` / `additionalProperties` / `minimum` / `items` / `anyOf`）。

`validate_usage_record` 先按 JSON Schema 校验字段、枚举与数值类型，再校验可判定的跨字段不变量：`recorded_at` 必须是可解析的 ISO-8601 UTC 时间（`YYYY-MM-DDTHH:MM:SS[.ffffff]Z` 或 `+00:00`）；`model` 为 `null`，或首字元为字母数字、其余仅 `[A-Za-z0-9._:/@+-]` 且总长 ≤80 的字符串；`tokens.total` 等于四桶之和；`tool_calls` 非空时 `by_name` 的工具名必须匹配 `[A-Za-z0-9_.:-]{1,64}`、最多 32 个桶，桶值之和等于 `total` 且 `errors ≤ total`；NaN / Infinity 被拒绝。

`validate_usage_summary` 同样在 JSON Schema 之上校验派生不变量：顶层 `reported_records + unavailable_records == records`，`totals` 及 `by_executor` / `by_harness` / `by_model` 各组记录数与此一致；每个统计桶满足 `reported + unavailable == records`、三项 `*_known_records ≤ reported`、`tokens.total == 四桶之和`、`tool_calls.by_name` 合计 `== total` 且 `errors ≤ total`、`cost_complete` 与 `records` / `unavailable` / `cost_known_records` 一致、`cost_usd` 仅在 `cost_known_records == 0` 时为 `null`，无 `reported` 记录时 token 四桶与 `requests` 为 0 且工具统计为空；`by_ticket` 行数及 `reported` / `unavailable` 行数与顶层计数一致，各行 `recorded_at` 是合法 ISO-8601 UTC，`degraded` 条数等于 `unavailable_records`，`retention.days ≤ 36500` 且 `expires_at` 等于最晚 `recorded_at + days`（无记录时为 `null`，溢出被拒绝）。

`unavailable` 的残留字段与 `cost.source`/`usd` 的一致性**不在** record validator 拒绝（`record_usage` 写入时已归一化为全 0 / null / none；聚合层只计 `reported`，注入的残留值不会进入任何合计）。`load_usage` 跳过不合契约的行。

> 关于 G-71（契约集 `schemas/` 由 pydantic 统一生成）：该生成器目前尚未落地（仓库根没有 `schemas/` 与生成脚本）。本契约因此把 JSON Schema 作为 `se.usage` 包内常量单源定义，**不**在 `schemas/` 手写第二份文件；将来生成器接管时以 `USAGE_RECORD_SCHEMA` / `USAGE_SUMMARY_SCHEMA` 为导出来源。

### 2.1 `usage-record/1` 字段（`additionalProperties: false`，未知键拒绝）

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema_version` | `"usage-record/1"` | 契约版本（`const`） |
| `run_id` | string | `= runs/<run-id>` 目录名 |
| `seq` | int ≥ 1 | 该 run 账本的单调序号（1,2,3…），每次执行 +1 |
| `recorded_at` | ISO-8601 UTC | 该次执行完成时刻（`…Z` 或 `+00:00`） |
| `ticket` / `task_id` / `attempt` / `node` / `kind` / `role` | string / string / int≥1 / string / string / string | 身份字段（关联 ticket / attempt） |
| `executor` | `"cli"` \| `"direct"` | 执行器类别 |
| `harness` | string \| null | harness 归属：CLI 报告按格式识别（`claude` / `pi` / `dsh`）；已注册 harness 无报告时取注册名；显式 argv / direct / 未知 → `null` |
| `status` | `"reported"` \| `"unavailable"` | 是否有可用的 usage 上报（见 §2.3） |
| `reporter` | `"claude"` \| `"pi"` \| `"dsh"` \| `"anthropic"` \| `"openai"` \| `"none"` | 报告由哪个解析器/提供方产生；无可识别报告 → `"none"` |
| `model` | string \| null | 主模型 id（首字元为字母数字，其后仅白名单字元 `[A-Za-z0-9._:/@+-]`、总长 ≤80；否则 `null`） |
| `tokens` | object | `{input, output, cache_read, cache_write, total}`，全部 int ≥ 0；`total` 恒等于四项之和 |
| `cost` | object | `{usd: number≥0 \| null, source: "reported" \| "none"}`；`usd=null` 表示未上报 |
| `requests` | int ≥ 0 \| null | 模型请求数（pi：带 usage 的 assistant `message_end` 数；DSH：`step_end` 数；claude：`num_turns`；direct：实际尝试次数）；未知 → `null` |
| `tool_calls` | object \| null | `{total, errors, by_name: {name: count}}`；该执行器不提供工具清单时为 `null`（`claude` / direct） |
| `duration_ms` | int ≥ 0 | 该次执行墙钟耗时（`started_at → finished_at`） |
| `error_code` | 封闭枚举 \| null | 见 §2.4；成功执行 → `null` |

**token 口径**：`input` = **非缓存**输入；`cache_read` / `cache_write` 为缓存读取/写入桶；`total` = 四个桶之和。各来源映射：

| 来源 | input | output | cache_read | cache_write |
|---|---|---|---|---|
| claude JSON `usage` | `input_tokens` | `output_tokens` | `cache_read_input_tokens` | `cache_creation_input_tokens` |
| pi JSONL `message.usage` | `input` | `output` | `cacheRead` | `cacheWrite` |
| DSH JSONL `status.usage` | `inputTokens` | `outputTokens` | `cacheReadTokens` | `cacheWriteTokens` |
| Anthropic response `usage` | `input_tokens` | `output_tokens` | `cache_read_input_tokens` | `cache_creation_input_tokens` |
| OpenAI response `usage` | `prompt_tokens − cached_tokens` | `completion_tokens` | `prompt_tokens_details.cached_tokens` | `0` |

**成本口径**：`cost.usd` **只记执行器 / harness 报告的值**（claude 的 `total_cost_usd`、pi 的 `usage.cost.total` 合计）；`source` 为 `"reported"`。没有报告值时 `usd=null, source="none"`（DSH 不报成本；direct provider 只报 tokens）。本票**不内置价目表、不做估算**；若 pi 的 `cost.totalFromProvider` 为 false 且 `cost.total=0`（本机 pin 的 deepseek-flash 如此），账本如实记录 reported `0`，不把它改写为估算值。需要估算时请外部基于 `tokens` 与自备价目表计算。

**错误码（`error_code` 封闭枚举）**：`null`（无执行层错误）｜`timeout`（`outcome.timed_out`）｜`interrupted`（`outcome.interrupted`）｜`exit_nonzero`（子进程退出码 ≠ 0）｜`executor_error`（执行器抛异常）｜`contract`（结果契约校验失败）｜`provider_retryable` / `provider_fatal` / `provider_timeout` / `provider_contract`（direct 的 `ProviderError.kind` 映射）。判定顺序：`executor_error` → `outcome.error.kind`（`provider_*`，direct）→ `timed_out`（`timeout`）→ `interrupted` → exit≠0 → `contract`（validators 报错，或 `derive` 判 `FAIL_CONTRACT`）→ `null`。**注意**：doc / discussion 的 C 验证失败按既有契约派生为 `FAIL_CONTRACT`（不是 `FAIL_GATE`）→ `error_code="contract"`；普通 `FAIL_GATE` / `FAIL_DRIFT` / `FAIL_REVIEW` / `MERGE_CONFLICT` 失败不是 usage 错误 → `null`。orchestrator 基础设施异常（如 drift 的 git 调用失败、控制消费异常）也不是执行层错误 → `error_code=null`，但该次执行仍写一条记录。

### 2.2 `usage-summary/1` 结构

```json
{
  "schema_version": "usage-summary/1",
  "run_id": "20261218T000000000000Z-aaaaaaaa",
  "generated_at": "2026-12-18T00:00:05Z",
  "records": 11,
  "reported_records": 1,
  "unavailable_records": 10,
  "totals": { "...see bucket..." },
  "by_executor": { "cli": { "...bucket..." }, "direct": { "...bucket..." } },
  "by_harness": { "claude": { "...bucket..." }, "none": { "...bucket..." } },
  "by_model": { "claude-opus-5-5": { "...bucket..." }, "unknown": { "...bucket..." } },
  "by_ticket": [ { "ticket": "...", "task_id": "T1.1", "attempt": 1, "...": "..." } ],
  "degraded": ["P-DISCUSSION-a1-pm-R1", "..."],
  "retention": { "days": 30, "expires_at": "2027-01-17T00:00:05Z" }
}
```

**bucket**（`totals` 与 `by_executor` / `by_harness` / `by_model` 的每个分组同形）：
`records`、`reported`、`unavailable`、`tokens{5 桶}`、`cost_usd`、`cost_known_records`、`cost_complete`、`requests`、`requests_known_records`、`tool_calls{total,errors,by_name}`、`tool_calls_known_records`、`duration_ms`。

聚合规则（`summarize_usage(records, *, run_id, generated_at, retention_days=30)`）：

- **只有 `status == "reported"` 的记录**进入 token / cost / requests / tool_calls 合计；`unavailable` 记录只计入 `records` / `unavailable` / `duration_ms`，并在 `degraded` 列出。**不把 unavailable 当 0 混入 reported 合计**。
- `cost_usd` 只累加非空 `cost.usd`；没有任何已知成本时 `cost_usd=null`。
- `cost_complete` **仅在** `records > 0 且 unavailable == 0 且 cost_known_records == reported` 时为 `true`（存在任何降级记录或 reported 记录缺成本 → `false`）。
- `by_harness` 的 `harness=null` → 键 `"none"`；`by_model` 的 `model=null` → 键 `"unknown"`。
- `by_ticket` 按 `seq` 升序，每行：`ticket,task_id,attempt,node,kind,role,executor,harness,reporter,status,model,tokens,cost_usd,cost_source,requests,tool_calls,tool_call_errors,duration_ms,error_code,recorded_at`。
- `degraded` = 所有 `status=="unavailable"` 的 `ticket` 列表（按 seq）。
- `retention.expires_at` = 记录中最大 `recorded_at` + `retention_days` 天（ISO UTC）；无记录 → `null`。

**示例 record**（真实形状）：

```json
{"schema_version":"usage-record/1","run_id":"20261218T000000000000Z-aaaaaaaa","seq":10,
 "recorded_at":"2026-12-18T00:00:04.123456Z","ticket":"T1.1-a1-N_code","task_id":"T1.1","attempt":1,
 "node":"N_code","kind":"coding","role":"coder","executor":"cli","harness":"pi","status":"reported",
 "reporter":"pi","model":"deepseek-flash",
 "tokens":{"input":100,"output":20,"cache_read":5,"cache_write":0,"total":125},
 "cost":{"usd":0.012345,"source":"reported"},"requests":2,
 "tool_calls":{"total":3,"errors":1,"by_name":{"bash":1,"read":2}},
 "duration_ms":1234,"error_code":null}
```

### 2.3 `status` 的语义（reported vs unavailable）

- `reported`：最低证据是 `outcome["usage"]` 为 mapping、`reporter` 为合法非 `none` 上报者（`claude` / `pi` / `dsh` / `anthropic` / `openai`），且 `tokens` 为 mapping 并至少含一个已知 token 桶（`input` / `output` / `cache_read` / `cache_write` 之一；只有 `total` 或其他键不算）。缺失的四桶按 0 归一，`total` 按四桶重算；`cost` / `requests` / `tool_calls` 仍可各自未知（如 claude 无工具清单 → `tool_calls=null`；DSH 无成本 → `cost.usd=null`）。
- `unavailable`：没有可识别报告（旧式假 claude / 显式 argv 非已知格式 / 未知 harness / 执行失败无输出 / `PlanningExecutor` 等），或报告证据不足（`outcome["usage"]` 缺失/非 mapping、`reporter` 不合法、`tokens` 为空/缺失/非 mapping/不含任何已知桶）。记录仍写：`tokens` 全 0、`cost={usd:null,source:"none"}`、`requests=null`、`tool_calls=null`、`reporter="none"`；**由 `status` 区分“0 消费”与“没观测到”，空/缺失/非 mapping 的 token 证据不伪装成 `reported` 零消耗**。

---

## 3. 数据来源与提取（D-128）

提取只读执行器已经产生的东西并归一成 `outcome["usage"]` 报告；**不新增 outcome 的既有键，不改变 returncode / result / stdout / stderr / timed_out / interrupted 语义**。CLI 按 **stdout 内容/事件形状**识别，不依赖 harness 名或版本（因此显式 argv 的 pi/DSH 形态输出也能识别；#153 的 harness 注册表不是前置条件）。

| 来源 | 识别特征 | 取什么 |
|---|---|---|
| claude `--output-format json` | 整段 JSON 对象，含 `usage`（已知 token 字段） | `usage.*` → tokens；`total_cost_usd` → cost；`num_turns` → requests；顶层 `model`（或唯一 `modelUsage` key）→ model；`reporter=claude`、`harness=claude`；无工具清单 → `tool_calls=null` |
| pi `--mode json` | JSONL：`message_end` / `tool_execution_start` 等 | 只取 **assistant `message_end`** 的 `message.usage`（`input/output/cacheRead/cacheWrite/totalTokens`、`cost.total`）；`requests` = 带 usage 的 assistant `message_end` 条数；`message.model` → model；`tool_execution_start` 按 `toolName` 计 `by_name`/`total`；`tool_execution_end` 的 `isError` 或 `result.isError` 计 `errors` |
| DSH `--json` | JSONL：`status` / `tool_call` / `final` 等 | 只取 `status` 且 `phase=="step_end"` 的 `usage`（`inputTokens/.../totalTokens`）；`requests` = step_end 条数；`tool_call` 按 `tool` 计；`tool_result.status != "completed"` 计 `errors`；事件顶层 `model`（若有）→ model；无成本 → `cost.usd=null` |
| Anthropic direct | `response.usage` | `input_tokens/output_tokens/cache_read_input_tokens/cache_creation_input_tokens`；`requests`=实际尝试次数（`attempt`）；`model`=response.model/所选模型；`reporter=anthropic`；cost null |
| OpenAI-compatible direct | `response.usage` | `prompt_tokens/completion_tokens/prompt_tokens_details.cached_tokens`；`input = prompt − cached`、`cache_read = cached`、`total = prompt + completion`；`reporter=openai`；cost null |

**不重复计数**：pi 的 `turn_end` / `agent_end` 会重复携带同一 usage——只读 assistant `message_end`；DSH 只读 `step_end`（每个模型请求一次）；claude 只读整段 result 的 `usage`。工具错误只按 end/result 计数，不按 start 重复。

**统一报告形状**（`outcome["usage"]`，也是文档化接口的一部分）：

```json
{"reporter":"pi","harness":"pi","model":"deepseek-flash",
 "tokens":{"input":100,"output":20,"cache_read":5,"cache_write":0,"total":125},
 "cost":{"usd":0.012345,"source":"reported"},"requests":2,
 "tool_calls":{"total":3,"errors":1,"by_name":{"bash":1,"read":2}}}
```

无 usage 的输出（旧式假 claude、非 JSON 文本、未知 JSON、`usage:{}`、`{"hello":"world","usage":{"foo":1}}` 之类）→ **不附 `usage`**，由账本记 `unavailable`。`CliAgentExecutor.harness` 属性：注册 harness 名（`claude`）或显式 argv 的 `None`；报告里的 `harness` 是格式识别结果（显式 argv 的 pi 流 → `"pi"`）。

---

## 4. 账本写入与封存一致性

- **写入时机**：`Orchestrator._dispatch`（planning / discussion / doc / coding 等全部 ticket 类型）与 `Orchestrator._run_review`（reviewer）在每次执行结束后调用 `se.usage.record_usage(...)`；每次**实际执行**恰好一条记录（含失败 / 超时 / 中断 / executor 异常），由 `_dispatch` 内的 one-shot `flush_usage` 落账：正常路径在 `derive` 之后写；**执行已发生后的早退路径**（`drift_check` 抛 git 基础设施错误、`_consume_control` 或 on_poll 把 run 置 `failed` / `completed` 触发 `_RunTerminated`）也在抛异常 / 封存之前先写一条（前者 `error_code=null`，后者按 outcome 的 `interrupted` 等映射）。其中 pending `adjudicate reject` 会在 `_consume_control` 内部 `_seal` → **调用 `_consume_control` 之前**先 flush；`_consume_control` 自身抛异常也在 re-raise 前 flush。未进入执行的路径（如派发前配置错误）无记录。`duration_ms` = `finished_at − started_at` 的墙钟毫秒；`recorded_at` = `finished_at`；`error_code` 按 §2.4 映射。
- **写入顺序**：`record_usage` 追加 `usage.jsonl`（`flush` + `os.fsync`）→ 原子重写 `usage.json`（同目录 temp + fsync + `os.replace`，Windows 短暂 `PermissionError` 有界重试）→ 编排器随后 `_persist`（事件 + state）→ … → 最后 `manifest.sealed_at`。**封存后不再写 usage**。
- **并发/序号**：运行前提为单编排器单写者。同进程内按 run（规范化并解析的目录）共享可重入 `RLock`，跨进程再以 `_interprocess_lock` 的 OS 级 advisory lock（Windows `msvcrt.locking` / POSIX `fcntl.flock`）按 run 串行化；两层锁覆盖同 run 的跨进程与线程写入。lock file 位于 OS 临时目录 `se-usage-locks/<hash>.lock`（零字节，不落 run 目录且有意保留）；非阻塞获取约每 5ms 重试，等待超过 10s 抛 `TimeoutError`，描述符关闭或进程退出时由 OS 释放锁。`record_usage` 在锁内完成“读取最大 `seq` → 追加账本 → 重建摘要”，保证同 run 并发写入的 `seq` 唯一且聚合不丢记录。`seq` = 现有账本最大 `seq` + 1（`load_usage` 跳过损坏行）；`record_usage` 缺 `usage.jsonl` 会自动创建。若末行没有换行符（崩溃或手工编辑留下的损坏残片），下一写入先补一个换行隔离，再追加新记录，避免新 JSON 粘连到残片；`usage.json` 缺失/损坏/落后于账本时，`summary_for_run` 只读地从 `usage.jsonl` 重算（不写回）。
- **降级**：`[usage] enabled=false` 时 orchestrator 不调用 `record_usage`（不写任何 usage 文件）；`record_usage` 抛出的任何异常被 `_record_usage` 吞掉。`[usage] retention_days` 正整数（默认 30）写入 `usage.json.retention.days` 并决定 `expires_at`。
- **公开写入入口**：`se.usage.record_usage(run_dir, *, ticket, outcome, duration_ms, error_code=None, recorded_at=None, retention_days=30, harness=None) -> dict`。

---

## 5. 查询、导出与保留清理（`se usage`）

| 命令 | 行为 | 退出码 |
|---|---|---|
| `se usage show --run <run-dir\|run-id> [--runs-dir DIR] [--json]` | 默认打印人类摘要（tokens 5 桶、cost 及是否完整/未上报、requests、tool_calls、records/reported/unavailable、degraded、retention、by_executor / by_harness / by_ticket）；`--json` 输出与 `usage.json` 等价的单对象 JSON | 0；找不到 run → 1；run 存在但无 usage 文件 → 0 + 明确提示 |
| `se usage export --run <...> [--runs-dir DIR] [--records]` | 默认输出 summary 单行 JSON；`--records` 逐行输出账本记录；stdout 只含数据（提示走 stderr） | 同上 |
| `se usage prune --runs-dir DIR [--days N] [--apply] [--json]` | 默认 **dry-run**；命中条件 = 已封存且 usage 侧车过期（`expires_at` < now；`expires_at` 取 `usage.json.retention`，缺则最后 `recorded_at` + days / manifest 配置 / 30）；`--apply` 只删 `usage.jsonl` 与 `usage.json`；未封存 / 未过期 / 无 usage 的 run 跳过；幂等 | 0；runs 目录不存在或非法 `--days` → 1 / 2 |

`--run` 是可解析为目录的路径时直接使用；否则按 `--runs-dir`（缺省 `config.paths.runs_dir`，默认 `runs`）拼 run-id。`show --json` 且无 usage 记录时：stdout 保持为空、提示走 stderr（保持 JSON-only 消费约定）；`--json` 的 prune 报告：`{dry_run, scanned, eligible, removed, skipped:[{run,reason}], retention_days}`，`reason ∈ manifest-unreadable / unsealed / no-usage / no-timestamp / not-expired / delete-failed`；dry-run 时 `removed=[]`。**没有 usage 记录**（旧 run / `enabled=false`）时 `show`/`export` 输出明确提示且 exit 0，不 traceback。

**导出到外部可观测系统**：`se usage export --records` 的 JSONL 直接可被采集器消费；建议映射（本票不实现网络 exporter）：

| usage 字段 | 建议目标（OTel 语义约定风格） |
|---|---|
| `tokens.input` / `tokens.output` | `gen_ai.usage.input_tokens` / `gen_ai.usage.output_tokens`（metric 或 span attr） |
| `tokens.cache_read` / `tokens.cache_write` | `gen_ai.usage.cache_read_input_tokens` / `gen_ai.usage.cache_creation_input_tokens` |
| `model` / `reporter` / `harness` | `gen_ai.request.model` / `gen_ai.provider.name` / 自定义 `se.harness` |
| `ticket` / `task_id` / `attempt` / `role` / `kind` | span/metric attrs：`se.ticket` / `se.task_id` / `se.attempt` / `se.role` / `se.kind` |
| `tool_calls.total` / `by_name` / `errors` | 自定义指标 `se.usage.tool_calls{name=...}`、`se.usage.tool_errors` |
| `cost.usd` / `cost.source`、`duration_ms`、`requests` | `se.usage.cost.usd`（仅 `source=reported`）、`se.usage.duration_ms`、`se.usage.requests` |
| `status` / `degraded` | `se.usage.status` / 指标 `se.usage.unavailable_records` |

---

## 6. UI 用量与成本面板（D-132）

- **装配边界**：新增独立 run 作用域模块 `src/ui/src/modules/usage/`（manifest `id=usage`、标题「用量与成本」、view `usage.cost`、`order=40`、`requires=["run:read"]`），注册到 `src/ui/src/modules/index.ts` 的 `workbenchRunModules`；`runModules` 仍是 run-overview / evaluation / evidence 三模块契约。当前 `RunWorkbench` / `AppShell` 懒加载该模块，`src/ui/src/main.tsx` 只保持 main 壳入口，不再承载旧 `/data/usage.json` 单文件页路由。
- **前端读取**：面板由当前 `HttpRunDataPort`（`src/ui/src/core/run/http-port.ts`）调用 `GET /api/runs/<runId>/data/usage.json`，校验 `{ok:true,data:{kind:"file",...}}` envelope 后解析文件内容；只把 `usage-summary/1` 作为唯一聚合来源，不在前端读取或聚合 `usage.jsonl`。`usage.json` / `usage.jsonl` 同步加入服务端 `src/ui/server/run-access.ts` 的 `DATA_FILES` 与前端 `src/ui/src/core/run/paths.ts` 的 `RUN_DATA_TOP_FILES`，两侧共享同一只读白名单语义。
- **兼容读取**：页面服务原有只读 `/data/usage.json`、`/data/usage.jsonl` 路由继续保留供旧客户端 / 外部导出使用，新 run 模块不依赖它们；既有路径穿越、点文件、未授权与封存门规则不变，缺失 → 404（逐文件降级）。run-data 端点的普通文件响应是 `Content-Type` 对应的文件信封 `kind:"file"`，不是摘要对象本身。
- **展示**：总 tokens（`input` / `output` / `cache_read` / `cache_write` / `total`）、成本 USD 与完整性（**`cost.usd=null` 显示「未上报」，`cost_complete=false` 显示「不完整」**，不得显示成 0）、`requests`、`tool_calls.total/errors`、`duration_ms`、`records` / `reported_records` / `unavailable_records`、`degraded` 票、`retention.days` / `expires_at`、`by_executor` 与 `by_ticket` 简表；不估算价格。
- **降级**：`usage.json` 缺失（旧 run / `usage.enabled=false` / 未执行）→ 面板显示「无 usage 记录」，**不影响** run 状态 / 图 / 左树 / 日志显示；JSON 损坏、envelope 形状错误、字段缺失 / 类型错误、读取失败或非法 run ID → 面板内降级提示与重试，其余视图照常。形状守卫与装载状态来自 `src/ui/src/usage.js`（`isUsageSummary` / `usageLoadState`），渲染异常由 usage 模块内的 `UsageBoundary` 隔离，前端不会因 usage 数据抛错卸载 root。
- **只读边界**：面板只读、不写 `state.json`、不参与调度或判定、不新增事件 / 时间线条目；`usage.json` 不是状态真源（状态仍只认 `state.json`）。模块装配与数据读取也都只是读取/展示，不改变运行层封存语义。

## 7. 脱敏与保留策略（D-130）

**脱敏（allow-list，而不是黑名单）**：

- 账本记录由 `record_usage` 从白名单字段**逐个构造**后交 `validate_usage_record` 校验（`additionalProperties:false`，未知键直接拒绝）；报告里多余的键（`api_key` / `prompt` / `stdout` / `args` / `result` / 任意未知字段）**不会**被复制进账本。
- **绝不写入**：prompt / system 文本、`input.json`、stdout / stderr、`result.json`、`self_report`、tool 参数、tool 结果、环境变量、API key、文件内容。
- tool 名：只接受 `[A-Za-z0-9_.:-]{1,64}`，其余归一为 `other`；`by_name` 最多 32 个桶（按计数降序保留 31 个具名 + `other` 合并余数；`total` 保持与 `by_name` 总和一致，`errors` clamp 到 `[0,total]`）。
- **信任边界**：`model` 与 tool 名按上述**字符白名单**记录 provider 自报的标识符，不做内容语义审查——若 provider 把绝对路径 / 密钥形态的值塞进模型名且只含白名单字元，仍会入账（provider 自报标识符被信任为可观测元数据；prompt / 输出 / 参数 / 凭据不在账本中）。
- `model`：只接受 `[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,79}`，否则 `null`；`ticket/task_id/node/kind/role` 截断到 200 字符；`harness` 只接受 `[A-Za-z0-9_.-]{1,32}`；`error_code`/`status`/`reporter`/`executor` 为封闭枚举。
- 自动化测试：`tests/unit/test_usage_ledger.py`（哨兵密钥/prompt/stdout/result/tool 参数/结果不入账；未知键拒收；tool/model 归一与上限；坏 error_code 丢弃）、`tests/unit/test_usage_contract.py`（每层 additionalProperties 拒绝）；verify `ticket_157g.py` 另有端到端哨兵扫描。

**保留（retention）**：

- 配置 `[usage] retention_days`（正整数，默认 **30**，上限 **36500**）；`usage.json.retention = {days, expires_at}`，`expires_at = 最后 recorded_at + days`。
- **保留期与 run 同生命周期**：usage 文件位于 run 目录内、封存后只读；通用 run/artifact 保留与自动清理归 #158。
- 本票提供**仅针对 usage 侧车**的过期清理：`se usage prune --runs-dir DIR [--days N] [--apply] [--json]`。默认 dry-run 不改任何文件；`--apply` 只删除**已封存且已过期** run 的 `usage.jsonl` 与 `usage.json`（绝不动 `state.json` / `events.jsonl` / `artifacts/` / `logs/` / `manifest.json` / `graph.json` / `project/`）；未封存 run 一律跳过；重复执行幂等（第二次 `eligible=[]`）。
- 自动化测试：`tests/unit/test_usage_ledger.py`（retention 元数据 / 非法配置）、`tests/unit/test_usage_cli.py`（dry-run 不改文件；apply 只删过期且已封存的 usage 侧车；未封存/未过期跳过；其他文件原样；幂等；`--days` 覆盖）、`tests/e2e/test_usage_ledger_e2e.py`（`retention_days=14` 语义与 `expires_at`）。

---

## 8. 性能开销与降级矩阵（D-131）

- 提取只对每次执行已读入内存的 stdout / 响应做一次线性解析（无额外子进程、无网络、无文件重读）；账本每执行一条聚合记录（无逐 token / 逐事件明细），`usage.json` 体积随执行次数线性、极小；`record_usage` 为追加 + 原子重写快照（每执行一次）。
- `[usage] enabled=false`：不写账本（stdout / response 的 usage 提取仍做一次线性解析，但无账本 IO、无额外子进程 / 网络）；未知/旧格式：不附报告，仅写一条 unavailable 记录；写账本失败：吞掉。
- **调度正确性不变**：ticket 状态、outcome、attempts、run 状态、events、state、manifest 字段集、封存由既有逻辑决定；usage 仅在旁路。

| 场景 | 行为 | 调度 / 判定 |
|---|---|---|
| 正常上报（claude / pi / DSH / direct） | `status="reported"`，计入合计 | 不变 |
| 旧式假 claude / 显式 argv 非已知格式 / 未知 harness / `PlanningExecutor` | `status="unavailable"`，`degraded` 列出，不计入 token/cost 合计 | 不变 |
| claude / direct 无工具清单 | `tool_calls=null`（不是 0） | 不变 |
| DSH 无成本 / direct 无成本 | `cost.usd=null, source="none"`；`cost_complete=false` | 不变 |
| `[usage] enabled=false` | 不写 usage 文件；查询提示无 usage 记录（exit 0） | run 照常 completed / 封存 |
| `record_usage` 抛异常（I/O / 契约 / 注入） | 吞掉；run 结果与基线一致 | 不变 |
| 旧 run（无 usage 文件）/ 快照缺失或损坏 | `show`/`export` 优雅提示；`summary_for_run` 从 `usage.jsonl` 重算 | 不变 |
| `se usage prune` | 只删过期且已封存 run 的 usage 侧车；dry-run 默认 | 不改判定数据 |
| 执行失败（timeout / exit≠0 / provider 错误 / 契约失败） | 记录 `error_code` 封闭值；仍写一条记录（unavailable 或带已消费 usage 的 reported） | 既有失败/重试语义不变 |

---

## 9. issue #157 验收对照

| 验收标准 | 落点 | 证据 |
|---|---|---|
| 定义 JSON Schema 或指标契约，至少覆盖 CLI 与 direct 两类执行器 | §2 `usage-record/1`/`usage-summary/1`；`se.usage.USAGE_RECORD_SCHEMA`/`USAGE_SUMMARY_SCHEMA`；`executor ∈ {cli,direct}` | `tests/unit/test_usage_contract.py`（schema/validate）；`test_usage_extraction.py`（两类执行器上报）；verify `ticket_157a/157h/157b/157g` |
| 一次真实或假 provider run 的 tool/token 聚合可查询，成本与执行器报告一致 | §3–§5：假 CLI harness run → `usage.jsonl`/`usage.json` → `se usage show/export`；假 provider（direct）经 `DirectModelExecutor`/`OpenAICompatibleExecutor` 的 fake `response.usage` 入账；cost 只取报告值 | `tests/e2e/test_usage_ledger_e2e.py`；verify `ticket_157g.py`（假 provider run 的 tokens/cost/tools 与报告逐项一致） |
| 未启用或不支持上报的 harness 自动降级，不影响调度正确性 | §8 降级矩阵：`unavailable` 记录 + `degraded`；`enabled=false` 不写；异常吞掉；旧 run 提示 | `tests/e2e/test_usage_ledger_e2e.py`（enabled=false / 注入异常 / exit_nonzero 仍按既有语义）；verify `ticket_157c/157g` |
| 脱敏与保留策略有文档和自动化测试；如涉及契约边界需产出 ADR | §7；D-127 ~ D-132（ADR）；`tests/unit/test_usage_ledger.py`（脱敏、retention）、`test_usage_cli.py`（prune） | verify `ticket_157f`（docs/doc_check/编号连续）、`ticket_157g`（哨兵扫描 / prune 行为） |

---

## 10. 已知限制与后续

- **不估算价格**：`cost.usd` 只记执行器报告值；DSH / direct 没有报告值 → `null`；pi 的 `cost.total=0` 可能是 `totalFromProvider=false`（模型未配价），本票如实记录、不改写。
- **不采样**：全量记录（每次执行一条聚合记录）；如未来数据量变大可在旁路加采样，不影响判定。
- **不做跨 run 聚合 / 实时推送 / 网络 exporter**：查询在单 run 目录上；导出为 JSON/JSONL，OTLP 映射见 §5（供外部采集器消费）。
- **MCP**：v1 不接 MCP（`mcp:*` 能力恒空），无 MCP usage 来源；契约的 `reporter`/`tool_calls` 可承载未来 MCP adapter。
- **`se usage prune` 只处理 usage 侧车**：不是通用的 run 清理器；run/artifact 保留与成本预算治理见 #158。
- **`role.model.cli` 等既有配置/身份规则**不变；usage 不引入新的事件/状态字段。
- 若未来 `schemas/`（G-71 的 pydantic 生成器）落地：把 `USAGE_RECORD_SCHEMA` / `USAGE_SUMMARY_SCHEMA` 迁为生成源即可，字段与版本不变。

---

## 11. 相关文档

- [F-observability.md](F-observability.md)（观测边界、读取清单、不做清单）
- [spec-runtime.md](spec-runtime.md) §4.14（用量上报）、§6 Out of Scope
- [spec-ui.md](spec-ui.md) §8（用量与成本面板）、§2.1（允许读取路径）
- [spec-infra.md](spec-infra.md) §1.3（`[usage]` 配置）、§2.1（`se.usage` 公开 API）
- [DECISIONS.md](DECISIONS.md) D-127 ~ D-132；[glossary.md](glossary.md) G-120 ~ G-127
- 验收脚本：`tools/verify/ticket_157a.py` ~ `ticket_157h.py`（157a 契约/校验；157h 聚合/读取；157b 提取；157c 账本；157d 查询/保留；157e UI；157f 文档；157g 端到端）

---

## 12. PR #178 集成与历史编号说明

- 2026-12-30 集成保留主线最新规范；主线已占用 D-111 ~ D-126 与 G-102 ~ G-119，故原 usage 提案的 D-111 ~ D-116、G-102 ~ G-109 分别统一重编号为 **D-127 ~ D-132、G-120 ~ G-127**。映射只在当前规范、引用与术语表中生效；`DEVLOG.md` / `PROGRESS.md` 中 #157 历史验收行保留当时编号与证据，不回写历史。
- #157 的契约、提取、降级、保留与端到端历史验收记录继续保留；最终 #178 代码构建、独立 verify 与全量回归门禁由集成 lead 收尾并补录实测结果。本节只确认文档整合、编号一致以及第 6 节的最终 UI 接线说明已同步。
