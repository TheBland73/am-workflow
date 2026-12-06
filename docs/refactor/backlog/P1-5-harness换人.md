# P1-5｜harness 换人：agent 执行交给 Pi

状态：现行 ｜ 校准基线：`eb55af7`

> 进度：第 1–3 步已完成（契约收窄、provider 定为 Pi、适配器与用例落地），第 4–5 步未做。

## 1 要解决什么

`backend/app/engine/agent_loop.py` + `backend/app/toolkit/` + `backend/app/llm/providers/`
这套自研 agent 运行时（漂移指标 `agent_loop_lines` 基线 **1481** 行）不该由我们长期维护：
它不与产品形态绑定，却随每次模型换代一起改。执行内核（图怎么跑）已经收敛到 langgraph 侧，
这一条只解决「谁真的去改文件」。

## 2 判据（逐条可验）

| # | 判据 | 怎么验 | 现状 |
|---|---|---|---|
| 1 | 指标先加：`agent_loop_lines` 只降不升 | `tools/drift_audit.py` 的 `agent_loop_lines` 行 | ✅ 已加，基线 1481 |
| 2 | 契约窄：`TaskSpec` 只有 `prompt/cwd/allowed_tools/timeout_s/env/expect` | `test_task_spec_is_minimal` | ✅ |
| 3 | 换 provider 不改调用方 | `MockProvider`/`PiProvider` 同签名，`get_provider()` 取 | ✅ |
| 4 | 选不到 provider 就报错不回落 | `test_unknown_provider_raises_instead_of_falling_back` | ✅ |
| 5 | 超时/取消杀进程组，取消语义不被吞 | `test_pi_run_timeout_kills_and_reports` / `test_pi_run_cancel_propagates_after_killing` | ✅ |
| 6 | 失败收据带原因 | `test_pi_run_failure_keeps_plain_text_reason` | ✅ |
| 7 | 同一张图跑两次，两次改动可见 | 第 5 步未做 | ⬜ |
| 8 | `agent_loop.py`/`toolkit/` 冻结并在后续删除 | 第 4 步未做 | ⬜ |

## 3 五步与进度

| 步 | 内容 | 状态 |
|---|---|---|
| 1 | 契约收窄（`TaskSpec`/`HarnessResult`/`HarnessEvent`/`TaskHarness`） | ✅ |
| 2 | 定 provider：`HARNESS_PROVIDER=pi`（缺省）/ `mock`（门 A）；本机 Pi 1.8.0 | ✅ |
| 3 | 写适配器：`providers/{base,pi,mock}.py` + 注册表 | ✅ |
| 4 | 反转：agent 节点改走 provider，`agent_loop`/`toolkit` 冻成 legacy | ✅ `backend/app/engine/agent_engine.py`；缺省 `external`（4b 已翻），`AGENT_ENGINE=local` 是回滚开关 |
| 5 | 证明：同 provider 契约跑两次，贴 `changed_files` 与实际 diff | ✅ `.tmp/p1-5/probe_providers.py`（mock 写出文件 / pi 失败收据），真机单节点 `ok=True` 见 §5 |

## 4 回滚

- 运行时：`HARNESS_PROVIDER=mock`（确定性替身）或回到改前的 `agent_loop` 分支（第 4 步之前它仍是唯一路径）。
- 代码：本条只新增文件与「末尾追加」的契约段，`git revert` 单条提交即可还原。

## 5 已落的证据

- 单测：`packages/py/harness/tests/test_task_provider.py`（26 例）+ 既有 73 例，合计 `100 passed`。
- 静态：`ruff check packages/py/harness packages/py/contracts` → `All checks passed`；
  `mypy --strict` → `Success: no issues found in 16 source files`。
- 真机：`.tmp/p1-5/probe_pi.py` 实测 `resolve_exe()` → `cmd /c D:\PiAgent\data\bin\pi.CMD`、`--version` → `1.8.0`；
  `PiProvider.run()` 在未登录环境下返回 `ok=False / reason=failed`，
  `summary` 带走真实原因「No API key found for the selected model.」，`raw_log_path` 落在 `.tmp/p1-5/logs/`。
- 真机（登录态）：把 `settings.json`/`auth.json`/`models-store.json`/`trust.json`/`mcp.json` 复制到可写影子目录、
  用 `AM_HARNESS_PI_AGENT_DIR` 透传 `PI_CODING_AGENT_DIR` 之后，单节点实测
  `ok=True`、`summary=OK`、`usage input 7231 / output 3`、`events=15`、`changed_files=()`；
  同时修了事件抽取（Pi 的 `message_*`、`assistantMessageEvent.delta` 之前落进 `log` 导致 summary 为空）。
  `packages/py/harness/tests` → `100 passed`，`ruff` 通过。
- 双 provider 对照：`.tmp/p1-5/probe_providers.py` 同一 prompt、同一 workspace 各跑一次——
  `mock` → `stopped_by=finish`、`changed_files=["mock-output.md"]`、工作区 `[] → ["mock-output.md"]`；
  `pi`（未登录）→ `stopped_by=failed`、`changed_files=[]`、`summary` 带真实原因。收据在 `.tmp/p1-5/probe-providers.out.txt`。

## 6 风险与已知限制

- 本机 Pi 直连 data 目录会抢锁（`*.lock` EPERM）：默认 argv 加了 `--offline`（`AM_HARNESS_PI_ONLINE=1` 关掉），
  并在有 `AM_HARNESS_PI_AGENT_DIR` 时透传 `PI_CODING_AGENT_DIR` 指向可写影子目录。
- 外部 CLI 的 NDJSON 词表会随版本变，`translate_line` 故意只做宽容归一化，未知行落 `log` 不丢数据。
- Windows 上杀进程组只能用 `taskkill /T /F`；`CTRL_BREAK_EVENT` 会广播到控制台进程组（实测把 pytest 打死）。
- 端到端「整张图跑外部引擎」仍缺：`mock` provider 只会写固定的 `mock-output.md`，下游评审找不到期望产物，
  所以全图级覆盖继续由 `AGENT_ENGINE=local` 的用例承担；这一条进 P1-3（业务回流转 routes）时连同 fixture 一起补。

## 7 第 4 步为什么先落机制、再翻缺省（4 与 4b）

第 4 步拆两步的原因不是怕改测试，而是先测量再动手：把缺省翻成 `external` 之后跑
`test_dispatch/test_golden_path/test_review/test_role_graph/test_node_actions/test_e2e_front_half/test_run_pause`，
**只红了 2 例**（`test_e2e_front_half` 两条），不是原估的 40+ 处——因为多数用例补丁打的是
`runners.run_agent` 这个包属性，换绑不影响它们；真正依赖「本地工具循环读脚本化模型回复」的只有那两个
e2e。于是 4b 的实际范围是：

1. `backend/app/engine/agent_engine.py` 缺省改 `external`，`AGENT_ENGINE=local` 留作回滚开关；
2. `backend/tests/test_e2e_front_half.py` 的 `_install()` 显式钉 `AGENT_ENGINE=local`（它替换的是**模型**，
   不是引擎），并写清理由；
3. `backend/tests/conftest.py` 增两个 autouse 夹具：`HARNESS_PROVIDER=mock`（门 A 离线可跑）与
   `AM_HARNESS_LOG_DIR` 收进 `.pytest-tmp/`（否则外部 provider 的原始日志会在 `backend/` 下攒出 `am-harness/`）；
4. `test_agent_engine.py` 的默认断言改成 `external`，另补一例「显式 local 仍可回滚」。


