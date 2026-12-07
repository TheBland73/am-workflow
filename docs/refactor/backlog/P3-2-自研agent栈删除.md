# P3-2 自研 agent 栈删除（阶段账本）

状态：待办 ｜ 校准基线：`4a79969`（P3-2a 已落；P3-2b/c 待施工）
判据来源：`AGENTS.md` §2 D1 / 红线 5、§6 第 3 条；`docs/refactor/03-漂移纠偏作业书.md` §5.6（P1-5 四条）与 §7 判据表 P3-2。

## 1 判据

1. `backend/app` 里不再有**自研 agent 循环**（工具调用循环、JSON 工具协议降级）与**工具执行**；agent 的"怎么干活"由 `HARNESS_PROVIDER=pi|mock` 的外部 CLI 负责。
2. `drift_audit` 的 `agent_loop_lines`（`agent_loop.py` + `toolkit/` + `llm/providers/`）**只降不升**；当前 1481 → 1477（本轮）。
3. 引擎只表达"要谁、带什么任务、去哪干活"：唯一入口 `engine/agent_engine.py`（`AGENT_ENGINE=external` 缺省），节点侧不 import 循环。

## 2 为什么现在删不干净（证据）

| 依赖 | 事实 | 后果 |
|---|---|---|
| `judge.py` / `meeting/calls.py` 直接 `from app.engine.agent_loop import run_agent` | 两处都以 `toolbox=None, max_steps=1` 复用循环的**单步 chat**（流式、用量、`extra_messages`） | 删循环 = 会议发言与门判定没有模型调用路径；`agent_engine` 的 external 分支不认 `extra_messages` |
| `test_e2e_front_half.py` 显式 `AGENT_ENGINE=local` | 端到端靠 `scripts/mock_provider.py` 在进程内假装模型 | 删循环 = 旗舰端到端用例失效；`specs/test-baseline.txt` 需同步，属另一个提交 |
| `test_context_hook.py`（约 10 例）/ `test_agent_budget_guard.py`（4 例） | 直接 patch `agent_loop._call_stream` / `make_summarizer` | 被测符号消失 → 只能删用例 |
| `llm/providers` 是供应商管理的唯一实现 | `api/providers.py` + `frontend/src/pages/providers/*` + `specs/openapi.json` 的 112 path | 半删会让前端协议下拉出现 500 项；前端本阶段禁碰 |
| `toolkit` 的 shell 执行是**门禁**实现 | `roles/support.py` 的 `run_command` 被 6 个门调用；`runners/verify.py` 直接建 `Toolbox` | 删执行器 = 门失去验证能力，须先改成"产出 TaskSpec 交给外部 CLI" |
| `memory/` 的表在 `db/models/memory.py` | `/memories` 路由 + 表 | `db/**` 本阶段禁碰，删 store 会留悬空路由与无主表 |

另：任务书设想的 `backend/app/harness/{base,pi,cli,registry}` **不存在**。P1-5 实际落在 `packages/py/harness/src/am_harness/providers/{pi,mock}`（外部 CLI provider）+ `backend/app/engine/agent_engine.py`（唯一适配器）。`am_harness.registry` 是**图内核注册表**，不含模型调用，因此"薄壳转调 registry"对 chat 场景不成立。

## 3 已做（零行为变化）

1. `backend/app/engine/agent_loop.py`：删掉 `AgentExceeded` 旧别名（全仓零引用）。
2. `backend/app/engine/agent_engine.py`：修正 docstring——缺省引擎已是 `external`，`local` 只剩回滚开关。

## 4 后续三步

**P3-2b（前置：e2e 迁 mock provider）**
- 去 `test_e2e_front_half.py` 的 `AGENT_ENGINE=local`，dev 节点改走 `HARNESS_PROVIDER=mock`；删 `test_context_hook.py` / `test_agent_budget_guard.py`（被测符号消失），同步 `specs/test-baseline.txt`。
- `agent_loop.py` 收敛为 `run_chat`（保留 `_call_stream` + 用量 + `extra_messages`，约 90 行）；`judge.py` / `meeting/calls.py` 改 import；`_extract_json` 落到独立模块（4 个调用方）；`AgentExceededError` 并入 `agent_engine.py`；`ENGINES` 只剩 `external`，`AGENT_ENGINE=local` 报错不回落。
- `toolkit` 只留 `run_command` 执行器给门禁；文件工具（`write_file/read_file/list_files`）与 `TOOL_SCHEMAS` 随循环一起删。

**P3-2c（前置：P2 会议降级 + 供应商产品面去留决策）**
- `conversation/*` 随会议降级删除；`llm/providers` 若保留，必须在 ADR 里点名它是"模型客户端"而非 agent 栈；`memory/` 随 `db/**` 收口一起删。

## 5 回滚

本轮：`git revert` 即可（两处不涉及数据）。
P3-2b：恢复 `agent_loop.py` 与 `AGENT_ENGINE=local` 即回滚；不涉及数据库与产物。

## 决策裁决（lead，2026-12）

docstack 在 §6 提的两个决策点，按下面执行；这两条同时是 P3-2b 的施工前提。

1. **`llm/providers` 不算自研 agent 栈，保留。** 它不含循环、不含工具执行、不含路由策略，
   是「模型客户端」；红线 5 管的是 harness 里不许长出 agent 循环，不是不许有模型客户端。
   真要换掉它属于「换模型网关」，那是另一条决策，与本阶段无关。判据随之改写：
   `agent_loop_lines` 只统计 `engine/agent_loop.py` 与 `toolkit/**` 里**循环与工具执行**那部分，
   `llm/providers/**` 从该指标中剔除（改 `tools/drift_audit.py:56-68` 的口径必须同步改
   `specs/drift-baseline.json`，由 lead 在合流时一次做完）。
2. **judge / meeting 的单步 chat 迁到 `agent_engine.run_chat`，不随会议降级删。** 理由是
   「单步模型调用」是判定与发言的公共能力，会议降级（D6）之后 discussion 节点仍然要发言，
   `judge` 也仍然要判门；把它留在 `agent_loop` 里等于让 P2-2 的宿主体内继续养着旧循环。
   P3-2b 的形状固定为：`agent_engine.run_chat(...)`（单步、无工具、无循环）→
   `judge.py:288,332` 与 `meeting/calls.py:131,185` 改调它 → `agent_loop.run_agent` 只剩
   `_extract_json` 与外部 CLI 适配（`HARNESS_PROVIDER`），最后 `ENGINES` 只剩 `external`。
3. **`toolkit` 的 shell 执行不搬。** 它是 `engine/roles/support.py:75-90` 的实现细节（6 个门
   验命令），属于「门禁怎么跑命令」，不是「agent 怎么用工具」；红线 5 不覆盖这里。删的是
   `agent_loop` 里的工具编排，不是 `run_command` 本身。

## 已落地（P3-2b 第一刀，2026-12-07）

裁决第 2 条的"形状"先落成代码，删除动作仍留给 P3-2b：这一步只把依赖方向掰过来，不改行为。

- 新增 `backend/app/engine/json_text.py::extract_json`：从 `agent_loop._extract_json` 搬出的纯函数，
  现在 `judge.py`、`meeting/calls.py`、`meeting/calls_output.py` 都从这里取，不再为了一个切片
  函数去 import 工具循环。
- `backend/app/engine/agent_engine.py::run_chat(**kwargs)`：单步、无工具、不走外部 CLI
  （显式拒绝 `toolbox` 与 `max_steps > 1`）。`judge.py`（写要点、下判词）与
  `meeting/calls.py`（每一轮发言、重发一次）改调它，`meeting/{calls_context,calls_continuation}` 的
  门面调用跟着改名。
- 用例补丁点同步：`tests/meeting_fakes.py`、`tests/test_meeting_calls.py`、`tests/test_meeting_truncation.py`
  把 `monkeypatch.setattr(..., "run_agent", ...)` 改成 `"run_chat"`。
- 结果：`backend/app` 里 import `agent_loop` 的只剩 `agent_engine.py` 两行
  （`AgentResult` 与 `run_agent as _run_local`）。P3-2b 删循环时，改动面从"五个模块"缩到"一个文件"。
- 顺带修正一个隐性 bug：在此之前 `judge` / `meeting` 无论 `AGENT_ENGINE` 设成什么都直连本地循环，
  等于外部引擎开关对"问答"无效。现在是明确的：干活走引擎，问答走客户端。
- 验证：`pytest -k "meeting or judge or review or docs_agent or gate"` → 339 passed。

## 已落地（P3-2b 第二刀，2026-12-07）

第一刀把问答搬走了，这一刀把**节点执行**从本地循环上摘下来：前半段端到端不再借
`AGENT_ENGINE=local` 跑 dev/需求/设计，而是走 `HARNESS_PROVIDER=mock` 那条外部适配器路径。

- `backend/app/engine/chat.py` 承接 `call_stream`（流式一次调用）与 `complete`（单步：拼消息 +
  上下文预算 + 用量记账 + 落消息）；`agent_loop.py` 323 → 268 行，只剩节点执行。
- `backend/tests/test_e2e_front_half.py`：`_install` 改成 `AGENT_ENGINE=external` +
  `HARNESS_PROVIDER=mock`，并注册 `ScriptedProvider`（`am_harness.providers.register` 的替身）。
  替身把 `TaskSpec.prompt` 当系统提示喂给同一张 `scripts/mock_provider._pick` 路由表，
  所以「本地引擎」与「外部 provider」两条路读到的是同一份脚本——差异只剩执行者是谁。
- 意义：`ENGINES` 收敛到 `external` 的阻塞项从"端到端依赖本地循环"变成"节点级用例依赖本地循环"
  （`test_agent_engine.py`、`test_context_hook.py` 等）,范围从端到端缩到单模块。
- 验证：`pytest tests/test_e2e_front_half.py tests/test_harness_kernel_entry.py` → 10 passed；
  `pytest -k "agent_engine or context_hook or budget or meeting"` → 67 passed。

## 已落地（P3-2b 第三刀，2026-12-07）：删掉工具循环

前置两刀把「问答」与「节点执行」都从 `agent_loop` 上摘下来之后，这个文件不再有生产调用方，
本刀删掉它本身：

- `backend/app/engine/agent_loop.py` 删除（268 行）；`ENGINES = ("external",)`，
  `AGENT_ENGINE=local` 现在是**非法值**，`engine_name()` 抛 `AgentEngineError`，不回落。
- `agent_engine.run_agent` 只剩外部一条路；`_run_local` 与其 import 一并消失。
- 节点侧两个 import 改到新家：`nodes/base.py` 的 `AgentExceededError` → `app.engine.chat`，
  `nodes/review.py` 的 `_extract_json` → `app.engine.json_text.extract_json`。
- 用例迁移：`tests/test_context_hook.py`（十七例里十三例在测循环内部的压缩钩子/日志/冷却）、
  `tests/test_agent_budget_guard.py`（五例全在测循环的步数提醒）整文件删除——被测符号消失；
  `tests/test_agent_engine.py` 的「local 仍走本仓循环」改成「local 已经不认」；
  新增 `tests/test_chat.py` 四例钉住留下来的那层（模型输出上限、token 附加字段、拒绝 toolbox、
  预算耗尽仍抛 `BudgetExceeded`）。
- `specs/test-baseline.txt` 随之下调（用例数变化见文件本身）。
- 文档：`docs/architecture/02`（预算扣减点改指 `chat.py:112`、失败分类表 `AgentExceededError` 改指 `chat`）、
  `README.md` 目录树、`ProjMap.md` 三行、`docs/guides/02` 的打桩点、`docs/changes-p0.md` 的历史行。

**代价（必须写下来）**：随循环一起消失的还有三样原本长在循环里的能力——会话压缩钩子
（`conversation.compact` 在节点执行里的应用）、只读步数提醒、循环内 token 事件。它们不再有
生产调用方：外部 CLI 自己管上下文，这些提醒也只对自研循环有意义。`conversation/*` 仍被会议
与 `engine/params.py` 使用，所以整包不删（P3-2c 只删其中随会议降级失效的部分）。

## 现场勘测（2026-12-07）：P3-2c 现在没有可删的孤儿

第三刀删掉循环之后，我把 `conversation/`（574 行：`builder`/`compact`/`policy`/`store`/
`telemetry`）与 `memory/`（97 行）里每个公开符号都数了一遍引用（定义处之外）：

- 零引用的：0 个；
- 只有一次引用的：`compact.MAX_SUMMARY_CALLS`、`store.get_or_create_conversation`、
  `store.append_message`、`memory.store.add_memory` —— 都是"测试 + 一处实现"的正常形态。

也就是说 **P3-2c 没有"顺手删死代码"这条路**：剩下的删除全部取决于别的阶段——
`conversation.builder` 被会议渲染与三种协议使用（要等会议再降一层），
`conversation.policy` 被 `engine/params.py` 与 `api/runs/config.py` 使用（要等 `db/**` 解禁），
`memory.store` 被 dev / docs_agent / base 三个节点与 `api/memories.py` 使用。
按 backlog §4 的顺序卡在下游，不是"没做"，是"做了会先打红别的门"。
