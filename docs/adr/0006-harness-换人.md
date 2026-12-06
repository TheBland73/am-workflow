# ADR-0006：harness 换人——执行内核留下，agent 交给外部 CLI

状态：现行 ｜ 校准基线：`eb55af7`

## 1 背景

到 P0-1 收尾时，「谁跑图」已经收敛：`packages/py/harness` 的 langgraph 侧是唯一的执行内核，
backend 通过 `backend/app/engine/kernel_entry.py` 把 `node_impl` 缝进内核。

但「谁真的去干活」还留在仓库里：`backend/app/engine/agent_loop.py`、`backend/app/toolkit/`、
`backend/app/llm/providers/` 三处合起来是一整套自研的 agent 运行时（含工具循环、审批、上下文裁剪、
供应商适配）。它是这次纠偏里最不该由我们自己养的一块：它不与产品形态绑定，却吃掉维护成本的大部分，
而且每次模型换代都要跟着改。

## 2 决定

1. **执行内核不外换**：图怎么编译、checkpoint 怎么落、门怎么挂起，仍由 `am_harness` 的 langgraph 侧负责。
2. **agent 执行外换**：真正改文件、跑命令的那一层，交给现成 CLI（先 Pi，后 Claude Code）。
   本机 Pi 已装在 `D:\PiAgent\data\bin\pi.CMD`，版本 1.8.0。
3. **契约收窄到最小集**：`am_contracts.harness` 里新增 `TaskSpec`（`prompt`/`cwd`/`allowed_tools`/
   `timeout_s`/`env`/`expect`）与 `HarnessResult`（`ok`/`changed_files`/`summary`/`usage`/
   `raw_log_path`/`reason`），事件归一化成 `HarnessEvent`。图、节点、状态 key、门**一律不进这组契约**。
4. **适配器只做三件事**：起子进程、把 NDJSON 归一化成事件、超时与取消时杀进程组。
   提示词编排、工具实现、模型路由、DB 访问**都不在适配器里**（AGENTS.md 红线 5）。
5. **provider 是契约不是开关**：`HARNESS_PROVIDER` 缺省 `pi`，`mock` 常驻供门 A 做确定性用例；
   选不到就抛 `HarnessError`，**不回落**。与 `AM_KERNEL` 同一立场。
6. **改动文件靠快照比对，不信自报**：适配器在运行前后各拍一张目录快照，`changed_files` 是两张快照的差。
7. **取消不吞**：`CancelledError` 杀完进程树后原样上抛（P0-1 S3 已经因为「把取消改写成普通结果」
   让取消收据与「节点回 pending」半途失效过，这里不再犯第二次）。
8. **不改产物写入口**：`raw_log_path` 落系统临时目录（可被 `AM_HARNESS_LOG_DIR` 覆盖），
   不进 workspace、不走 `artifacts/`（红线 7 的目标态是 `ArtifactService`，agent 原始日志不是产物）。

## 3 落地判据

| # | 判据 | 证据 |
|---|---|---|
| 1 | `agent_loop_lines` 只降不升（先加指标再动手） | `tools/drift_audit.py` 的 `agent_loop_lines`，基线 1481 |
| 2 | 契约窄到只剩六项任务字段 | `test_task_spec_is_minimal` |
| 3 | 换 provider 不改调用方 | `test_get_provider_by_name` + `MockProvider`/`PiProvider` 同签名 |
| 4 | 选不到 provider 就报错，不回落 | `test_unknown_provider_raises_instead_of_falling_back` |
| 5 | 超时/取消杀进程组并如实回报 | `test_pi_run_timeout_kills_and_reports`、`test_pi_run_cancel_propagates_after_killing` |
| 6 | 失败收据必须带原因（纯文本兜底） | `test_pi_run_failure_keeps_plain_text_reason` |

## 4 现在的样子（P1-5 五步已收口）

- 契约：`packages/py/contracts/src/am_contracts/harness.py` 末尾的「外部 harness 契约」一节。
- 适配器：`packages/py/harness/src/am_harness/providers/`（`base.py` 公共零件、`pi.py`、`mock.py`、`__init__.py` 注册表）。
- 注册表互不干扰：`am_harness.register/get_kernel` 管**执行内核**，`am_harness.providers.get_provider` 管**执行者**。
- 反转（第 4 步）：`backend/app/engine/agent_engine.py` 是 agent 执行的唯一选路点，`AGENT_ENGINE` 缺省
  `external`、`local` 只剩显式回滚；`app.engine.runners` 的 `run_agent` 绑的就是它，调用方零分支。
- 门 A 离线：`backend/tests/conftest.py` 的 autouse 夹具把 `HARNESS_PROVIDER` 钉成 `mock`，
  并把 `AM_HARNESS_LOG_DIR` 收进临时目录。
- 真机证据：`resolve_exe()` 在本机解析到 `cmd /c D:\PiAgent\data\bin\pi.CMD`，`--version` 返回 `1.8.0`；
  未登录时 `PiProvider.run()` 如实返回 `ok=False / reason=failed`，`summary` 带真实原因；
  把 Pi 的 `settings.json`/`auth.json`/`models-store.json`/`trust.json`/`mcp.json` 复制到可写影子目录、
  经 `AM_HARNESS_PI_AGENT_DIR` 透传 `PI_CODING_AGENT_DIR` 之后，单节点实测
  `ok=True`、`summary=OK`、`usage input 7231 / output 3`、`events=15`、`changed_files=()`。
- 双 provider 对照（第 5 步）：`.tmp/p1-5/probe_providers.py` 同一 prompt、同一 workspace 各跑一次，
  `mock` → `changed_files=["mock-output.md"]`，`pi`（未登录）→ `reason=failed` 的空改动收据。

## 5 还没做（下一步）

1. **整张图的外部引擎覆盖**：`mock` provider 只会写固定的 `mock-output.md`，下游评审找不到期望产物，
   全图级用例仍由 `AGENT_ENGINE=local` 承担；补法是让 mock provider 支持「按节点产物名写文件」，
   与 P1-3（业务回流转 routes）同批做。
2. **删除 `agent_loop.py`/`toolkit/`/`llm/providers/`**：`agent_loop_lines`（当前 1481）的数量级下降
   只在删除后计入；在那之前不许把这三处搬进 `packages/py/harness/` 当「归位」——那是把自研运行时换个门牌。
3. `pending_store`/`dual_run`/`legacy` 的退出仍归 P1-2/P1-3（见 ADR-0005 的表）。

## 6 后果

- 好处：模型换代只需换 CLI 或其登录态；仓库不再维护工具循环与供应商适配。
- 代价：每次节点执行多一层子进程边界；事件流是「尽力解析」，未知行落 `log` 不丢数据。
- 风险：外部 CLI 的 NDJSON 词表会随版本变；适配器的 `translate_line` 因此只做**宽容归一化**，
  不建立严格 schema——严格 schema 会在 CLI 升级那天炸掉整条链。
