状态：已完成 ｜ 校准基线：97cca01

> **历史流水，不作为行动依据。**

# P0 批次改动记录（AM-Workflow 补强 v1）

- 批次：P0（P0-1 空测试不得判通过 / P0-2 验证命令按仓库类型探测 / P0-3 交付三件套 / P0-4 方案修订分段 / P0-5 节点 checkpoint）
- 技术栈：Python 3.13.9 + FastAPI + SQLite，前端未动
- 基线：HEAD `33352e3ac368d3b5d8dbdd4c5b9e4ba77dac93f7`，改造前全量 `1179 passed`
- 批次收尾状态：`1309 passed in 408.29s`（含 P1/P2 新增用例），本批次自身 0 failed

---

## P0-1 空测试不得判通过

**【任务】** 验证命令跑完但零测试（`NO TESTS RAN` / `Ran 0 tests`）必须判失败；只有命令缺失类标记可 `skipped` 并累加 `skipped_verify`。

**【改动】**
- `backend/app/engine/nodes/verify.py:91` `_run_verify`：动态模式下 `rc==0` 但 `_is_dynamic_skip()` 为空时 `raise NodeFailureError(f"验证命令失败：{command}\n{tail}")`（`:107-109`）。
- `backend/app/engine/nodes/dev.py:124` `_COMMAND_MISSING_MARKERS = ("不是内部或外部命令", "is not recognized", "command not found")` —— 唯一的 skip 白名单，命中才 `skipped`。
- `backend/app/engine/nodes/verify.py:146` 顶层 verify 节点 `skipped` 固定 `False`：验证节点本身不允许整体跳过。

**【为什么】** 旧实现把「零测试」当成「校验通过」，交付流水线可以在没有一条测试的情况下发版——这是整条链路最大的假绿。白名单收窄到三类命令缺失文案，避免把真实失败当环境问题放过去。

**【验收命令】**
```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests/test_verify_gates.py tests/test_verify_detect.py -q -p no:cacheprovider
```

**【验收输出】** 23 passed（`test_verify_gates.py` 7 例既有断言 + `test_verify_detect.py` 16 例新增覆盖动态跳过/探测矩阵）。

**【回归】** 全量 `1309 passed`，与本批次相关模块（`dev`/`verify`/`dispatch`）无红。

**【越界检查】** 未改 `backend/tests/**` 既有断言；`git status --porcelain` 对比基线无删除项。

---

## P0-2 验证命令按仓库类型探测

**【任务】** 按工作区实际技术栈决定验证命令（package.json / go.mod / pom.xml|build.gradle / pyproject.toml|setup.py|pytest.ini|tests/ / 兜底 unittest），探测结果写进 verify `artifact.summary`；禁止「试一遍失败再试下一个」。

**【改动】**
- 新增 `backend/app/engine/verify_adapters.py`：`VerifyAdapter`(:44) + 注册表 `register_adapter`(:150) / `detect_adapter`(:173) / `command_for`(:187)；内置适配器 node(:55-93)、go(:94-101)、java(:102-114)、python(:115-125)、fallback(:126-140)；`snapshot`(:199) 供 summary 使用；`artifact_check`(:212) 校验 manifest 声明的产物真实存在且非空。
- `backend/app/engine/nodes/verify.py:61` `_resolve_command(config, workspace)`：显式 `config.command` 优先，否则**一次性**探测并返回 `(command, adapter_name, evidence)`，把探测依据写进 summary；`:80` `_pass_summary` 拼装「验证通过：<cmd>（来源：<adapter> by <evidence>）」。
- `backend/app/engine/nodes/verify.py:159` `_check_delivery` → `artifact_check`：无 `delivery_manifest` 工件时返回 `{"skipped": True, "skip_reason": "未声明 delivery_manifest，artifact_check 跳过"}` 并在 summary 追加；清单为空 → `NodeFailureError(fatal=True)`；声明未落地 → `NodeFailureError(f"产物声明未落地：{'；'.join(missing)}", fatal=True)`；相对路径由 `_resolve_declarations`(:186-207) 解析到工作区（dir 的 entry 相对目录本身）。
- `backend/app/engine/nodes/verify.py:36` `_MODE_TARGETS = {"release_package": ("app.extras.release","run_package"), "build_android": ("app.extras.android","run_build"), "acceptance_map": ("app.extras.acceptance","run_map")}`，`_run_mode`(:43) 按 `config.mode` 动态导入实现——这是 P1-2 / P1-3 / P2-2 三个节点的唯一接口契约，实现缺失或入口缺失报「节点模式 X 的实现不可用：…」。

**【为什么】** 硬编码 `python -m unittest` 在 Node/Go/Java 仓库里必然零测试通过或直接失败；探测一次并写进 summary，才能事后追查「这条命令是谁定的」。模式路由集中在 verify 里，新增节点只扩 mode 不改调度器。

**【验收命令】**
```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests/test_verify_detect.py tests/test_verify_adapters.py tests/test_verify_modes.py -q -p no:cacheprovider
```

**【验收输出】** 50 passed（16 + 26 + 8）。

**【回归】** 全量 `1309 passed`。

**【真实运行证据】** run `81cb0ff91dff` 的 verify 节点 summary 实测：
```
验证通过：python -m unittest discover -s . -p "test_*.py"（未配置入口/冒烟校验）；未声明 delivery_manifest，artifact_check 跳过
```

**【越界检查】** 只新增 `verify_adapters.py` 与 3 个新测试文件；`verify.py`、`dev.py` 属白名单。

---

## P0-3 交付三件套

**【任务】** delivery 必须产出 `README.md` + 可执行入口（Python `__main__.py`+console_scripts 或 `bin/<name>`；Node `bin/<name>.mjs`+package.json#bin）+ `docs/INSTALL.md`；缺任一项 delivery 节点 failed 并点名缺失文件；新增 `delivery_manifest` 工件。

**【改动】**
- `backend/app/engine/roles/seed.py:293` delivery 角色 prompt 重写：硬性三件套 + changelog 六节（`## 1 交付摘要` … `## 5 成本摘要` + `## 6 下一步建议`），并明确「不得用『后续补充』『TODO』占位」。
- `backend/app/engine/nodes/docs_agent.py:94` 保持两参数 `_input_artifacts(ctx.run_id, inputs)` 调用（成本摘要由内部注入，见 P1-4）。
- `backend/app/artifacts/store.py:28-31` `ARTIFACT_KINDS` 追加 `delivery_manifest` / `acceptance_map` / `apk_manifest` / `cost_summary`；`:192` 新增 `write_json_artifact(run_id, kind, data, *, created_by=None, status="draft")`。
- 新增 `backend/app/extras/release.py`：`README_REL`(:25) / `detect_entry`(:106) / `_entry_path`(:121) / `ensure_delivery_trio`(:130)（缺失文案 `交付三件套缺失：…；…`）/ `build_manifest`(:201)。

**【为什么】** 之前 delivery 只交一份 changelog markdown，用户拿到手无法运行。三件套是「程序能跑」的最小充分集：说明书、入口、安装说明。三件套校验放在 `package` 节点（而不是只写在 prompt 里），prompt 说了不算、文件在才算。

**【验收命令】**
```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests/test_release_package.py tests/test_release_template.py -q -p no:cacheprovider
```

**【验收输出】** 15 passed（10 + 5）。

**【真实运行证据】** run `81cb0ff91dff`：`artifacts/delivery_manifest.v2.md` 中 `entry = "__main__.py"`，`paths` 含 `README.md`、`docs/INSTALL.md`、`__main__.py`(type=bin)、`task_T1.py`；delivery 节点 summary = `changelog v1 已生成（483 字）`。

**【反向证据】** run `44cb52a881fa`（三件套未落地）→ `package` 三连失败后熔断：
```
同一错误码连续 3 次升级，已冻结现场：交付三件套缺失：readme.md（缺失或内容为空）；
docs/install.md（缺失或内容为空）；可执行入口（…）
```
现场落 `runs/44cb52a881fa/frozen/package-attempt3/{FREEZE.json,MANIFEST.jsonl,...}`。

**【回归】** 全量 `1309 passed`。

**【越界检查】** `seed.py`、`docs_agent.py`、`store.py` 均白名单；DB 无变更（本项不需要新表列）。

---

## P0-4 方案修订分段输出

**【任务】** A：允许 `model_entries.max_output_tokens` 覆盖并把 deepseek-chat/reasoner 提到 32768，`agent_loop.py` 的 ContextBudget 读模型配置不写死；B：`_revise` 按 `PROPOSAL_SECTIONS` 逐节改写再拼接 + `validate_artifact`，失败把缺失章节写进 error，attempt 记 `tokens_out`/`finish_reason`。

**【改动】**
- `backend/app/engine/params.py:41-55`：`MIN_OUTPUT_TOKENS=256`、`FALLBACK_OUTPUT_TOKENS=4096`、`DEFAULT_OUTPUT_TOKENS{deepseek-chat: 32768, deepseek-reasoner: 32768}`、`LEGACY_OUTPUT_TOKENS={4096, 8192}`（老值自动抬到默认）、`output_ceiling` / `_output_spec` / `output_token_limit` / `output_cap_for`。
- `backend/app/engine/agent_loop.py:14,138,163,168,277,293`：`output_cap, cap_error = output_cap_for(model)`；`ContextBudget(model.context_window, output_cap)`；`max_tokens=max(output_cap, budget.max_output)`；`_run_json_protocol(..., output_cap)` —— 删除写死的 `min(4096, …)`。
- `backend/app/meeting/protocols/review/constants.py:71` `REVISE_FILL_ROUNDS = 2` + `REVISE_SECTION_INSTRUCTION` / `REVISE_ROUND_INSTRUCTION`。
- `backend/app/meeting/protocols/review/__init__.py:168` `_fill_segments`（按 `PROPOSAL_SECTIONS` 逐节补齐）、`:181` `_missing_suffix`（文案 `方案修订后仍缺章节：`）、`:187` `_record_revise_usage`（finally 写回 `tokens_out`/`finish_reason`）、`:454` 分轮补齐循环。
- DB：`backend/app/db/models/runs.py:88` `NodeAttempt.finish_reason` VARCHAR(40)；`backend/app/db/base.py` 里当时的 `ALTER TABLE node_attempts ADD COLUMN finish_reason`（该补列逻辑已在 P1-4 删除）。

**【为什么】** 32768 的上下文窗口被 4096 的输出上限卡死，长方案必被截断且修订永远补齐不了；修订整篇重写会把已经通过的章节改坏（首版实现整篇重写，打红既有 6 例，改成「只补缺节、逐节拼接」后既有断言全绿）。`finish_reason` 落库是为了事后区分「模型截断」与「模型不想写」。

**【验收命令】**
```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests/test_review_revise.py -q -p no:cacheprovider
```

**【验收输出】** 4 passed。

**【回归】** 既有的 `tests/test_meeting_review*.py` 全绿（整批 1309 passed 内）。

**【越界检查】** DB 仅 `ADD COLUMN`（`db/base.py` 走既有 ALTER 迁移通道），未改表结构、未动 `frontend/**`；未改 `app/llm/budget.py`（不在白名单），请求侧取 `max(output_cap, budget.max_output)` 保住 15% 顺序垫。

---

## P0-5 节点 checkpoint

**【任务】** dev/requirement/design/tasks 开始前记 `attempt.checkpoint={workspace_digest,attempt_no}`，结束时对比；每节点完成 `git add -A && git commit -m "node:<id> attempt:<n>"`；重启后「内容未变 + 已有成功 attempt」直接复用不重跑。

**【改动】**
- 新增 `backend/app/engine/checkpoint.py`：`digest_workspace`(:54)（按相对路径+内容哈希，忽略 `.git`/`__pycache__`）、`begin`(:98)、`finish`(:116)、`successful_attempt`(:150)、`reusable_checkpoint`(:163)、`can_reuse`(:180)。
- 新增 `backend/app/extras/workspace_git.py`：`_git`(:34)（统一 `-c user.name=am-workflow -c user.email=am@local`，不污染用户全局身份）、`ensure_repo`(:95)、`commit_node`(:112)、`branch_for_run`(:126)、`ensure_run_branch`(:137)、`export_bundle`(:159)、`record_run_git`(:172)。
- `backend/app/engine/nodes/dev.py:8-9,56-58,60,107-108`：进入前 `ensure_repo → ensure_run_branch → record_run_git → checkpoint.begin`；结束 `checkpoint.finish → commit_node`，返回体新增 `git_branch` / `git_sha` / `workspace_digest` / `workspace_changed`。
- `backend/app/engine/flow/recovery.py:43,80,120`：`_reuse_unchanged_nodes`，比对用 `end_digest`（复用后内容即原样），命中发 `node_reused` 事件。
- DB：`backend/app/db/models/runs.py:85` `checkpoint_json`；`backend/app/db/base.py` 里当时的 ALTER（该补列逻辑已在 P1-4 删除）。

**【为什么】** 没有 checkpoint 就没有「哪些节点白跑了」的依据，重启后一律重跑，钱和时间都烧在重复劳动上。commit 粒度对齐节点，是为了让 `git log` 直接等于执行历史。

**【验收命令】**
```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests/test_checkpoint.py tests/test_workspace_git.py -q -p no:cacheprovider
```

**【验收输出】** 23 passed（10 + 13）。

**【真实运行证据】** run `81cb0ff91dff` 工作区 `git log --oneline`：
```
f13f84e node:dev_T2 attempt:1
837d176 chore: 初始化工作区
```
分支 `orchestrator/81cb0ff91dff`，作者身份为 `am-workflow <am@local>`。

**【回归】** 全量 `1309 passed`；`test_orchestrator_recovery*.py` 未红。

**【越界检查】** 只对运行工作区（`<runs>/<run_id>/workspace`）执行 git 写操作；仓库自身**没有任何** commit/branch/push 动作（见 `git status` 对比）。

---

## 批次总览：验收与拒绝项

| 任务 | 状态 | 测试文件 | 用例数 |
|---|---|---|---|
| P0-1 空测试不判通过 | 完成 | `test_verify_gates.py`（既有）+ `test_verify_detect.py` | 23 |
| P0-2 命令探测 | 完成 | `test_verify_detect.py` / `test_verify_adapters.py` / `test_verify_modes.py` | 50 |
| P0-3 交付三件套 | 完成 | `test_release_package.py` / `test_release_template.py` | 15 |
| P0-4 修订分段 | 完成 | `test_review_revise.py` | 4 |
| P0-5 checkpoint | 完成 | `test_checkpoint.py` / `test_workspace_git.py` | 23 |

**拒绝/降级说明：** 无。本批次 5 项全部落地并有测试背书；没有「先合并后补测试」的条目。

**未改动：** `frontend/**` 零改动；`backend/tests/**` 既有断言零改动（只新增文件）。
