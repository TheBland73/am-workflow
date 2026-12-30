# QUESTIONS · 需人拍板

> 每条写清：我在哪 / 卡在哪 / 倾向哪个 / 为何不自己定。写清后继续做别的工单。

## 2026-12-12 · 工单 1 · 仓库地基（feat/1-scaffold）— 审查 9 题

**我在哪**：worktree `D:/Project/SE/.se/worktrees/1`，commit 2ed18cc，门禁已通过（5 passed）。

**卡在哪**（按视角）：
- 隐患（3）：`src/se/config/__init__.py:159` 默认路径用 `__file__.parents[3]`，wheel 安装后静默回落全默认值；`:42` `ui.host` 未校验（`0.0.0.0`/`8080` 均加载成功，违反 spec-infra §1.3 与 D-084 的 loopback 前置）；`:171` `rb` 打开不处理 UTF-8 BOM，Windows 带 BOM 文件抛 TOMLDecodeError。
- 测试（4）：`src/se/config/__init__.py:167` `load_config()` 无参分支无测试；`:110` `_check_known_keys` 三条拒绝分支无测试；`:153` `ui.port > 65535` 上界无测试；`tests/unit/test_config.py:72` 版本断言抄字面量，与 pyproject 的 version 无绑定。
- 术语（2）：`pyproject.toml:28` 用 G-32「白名单」指开发工单可改文件范围（G-32 是运行层 allowed_files 机制）；`src/se/config/__init__.py:95` 配置节 `harness` 未入 glossary，D-041/spec-execution 里叫 `default_harness`，按该名写会被判为未知配置节。

**倾向哪个**：倾向补 `ui.host` 仅 loopback 校验、BOM 容错与默认路径回退，并为 4 个测试缺口补用例；术语两处按 glossary 统一（harness 改名 default_harness 或登记新术语）。

**为何不自己定**：host 校验与术语命名牵涉 spec-infra §1.3、D-084、D-041 与 glossary 的既定规范，改哪个名、是否兼容旧键需人拍板；测试缺口与 wheel 场景是否本轮补齐也受白名单/范围约束。

## 2026-12-12 · 工单 2 · 空 run 目录（feat/2-run-dir）— 审查 7 题

**我在哪**：worktree `D:/Project/SE/.se/worktrees/2`，commit c2db83d，门禁已通过（6 passed）。

**卡在哪**（按视角）：
- 隐患（3）：`run_store.py:56` `os.replace` 在 Windows 目标文件被占用时抛 PermissionError [WinError 5]，无重试；`:98` manifest/state 写入 project_path 但 `_RUN_DIRECTORIES` 不含 `project/`，目录不存在；`:134` `rmtree(ignore_errors=True)` 静默吞清理失败，留下半成品 run 目录。
- 测试（2）：`tests/test_run_dir.py:12` 无 `pytestmark = pytest.mark.unit`，`-m "unit or contract"` 收集不到（实测 6 deselected，exit 5）；`:1` 测试放在 `tests/` 根而非 `tests/unit/`，回归测试不入 CI 门禁。
- 术语（2）：`run_store.py:20` `_RUN_DIRECTORIES` 漏 spec-infra §2 的 `project/`；`:130` RunStore 初始化写 `layout.json`，与 spec-orchestrator §4.2 / spec-ui §6.3 规定的唯一写者 F 本地页面服务冲突，且 `{}` 缺 `viewport`/`nodes` 非合法 layout，测试把占位固化。

**倾向哪个**：倾向给 `os.replace` 加重试/退避、创建 `project/`、去掉 `ignore_errors` 改为记录失败、`layout.json` 改由 F 服务独写（RunStore 不写），测试移入 `tests/unit` 并加 unit marker。

**为何不自己定**：`project/` 与 `layout.json` 的写者归属牵涉 D-016、spec-orchestrator §4.2、spec-ui §6.3 的交叉规范，重试策略与是否容忍半成品 run 也需人定；测试布局改动涉及合并门选择约定。

## 2026-12-12 · 工单 2 · 空 run 目录（feat/2-run-dir）— 审查 blocking 3 条

**我在哪**：worktree `D:/Project/SE/.se/worktrees/2`，commit 43a2654，门禁 `uv run pytest -q tests/test_run_dir.py` 原文摘要 `6 passed in 0.52s`。

**卡在哪**（按视角）：
- 隐患（2）：`src/se/orchestrator/_internal/run_store.py:119` 目录先落盘，121-123 行写 manifest/state 任一步失败无回滚，实测 config 传 set 时 `json.dumps` 抛 TypeError，留下 se gc 永远清不掉的半成品 run 目录；c2db83d 原有的 except BaseException + rmtree 回滚被 43a2654 删除。`run_store.py:50` 的 `os.replace` 在 Windows 目标被读取方占用时抛 PermissionError [WinError 5] 且无重试（已用 Node 持有 state.json 实测），该函数是 D-015 指定的 state.json 唯一写入器。 → 已转 #6（run 目录写入可靠性），不在 #2 处理
- 测试（1）：`run_store.py:48` `_write_json` 写完文本未 `flush()`+`os.fsync()` 就 `os.replace`，违反 spec-runtime §7「fsync 后 rename」，崩溃后可能留下已改名但空/截断的 state.json。 → 已转 #6（run 目录写入可靠性），不在 #2 处理

**倾向哪个**：恢复失败回滚（或先在临时目录建好再整体 rename）；按 WinError 5/32 做有限重试+小退避；replace 前 flush+fsync；为三条失败路径补可注入测试（不真实 sleep）。

**为何不自己定**：失败回滚方式（临时目录 vs 就地 rmtree）、重试次数/退避与可注入点、是否容忍半成品 run 都需人拍板；且这些问题跨 run_store 写入路径与 spec-runtime §7，与「单张 ≤300 行」的拆分要求冲突。

## 2026-12-12 · 工单 3 · se run 空跑（feat/3-run-smoke）— 审查 blocking 2 条

**我在哪**：worktree `D:/Project/SE/.se/worktrees/3`，commit 37fdd03，门禁 `cd /d/Project/SE/.se/worktrees/3 && uv run pytest -q tests/unit/test_run_smoke.py` 原文摘要 `6 passed in 0.12s`。

**卡在哪**（按视角）：
- ~~测试：`pyproject.toml:1` 缺 `[project.scripts]`，`src/se/__main__.py` 不存在；实测 `uv run --frozen se run --idea smoke` 报 `Failed to spawn: se / program not found`、`python -m se run` 报 `No module named se.__main__`，与 spec-infra §1.4「CLI 入口是 se」及 §2 目录树不符；verify 只直调 `se.cli.main()`，门禁发现不了。~~ → 已解决（2026-12-12）：补 `[project.scripts] se = "se.cli:main"` 与 `src/se/__main__.py`，verify 追加 `uv run se --help`；实测 `uv run se --help` 与 `uv run se run --idea smoke` 均 exit 0（commit aae5251）。
- ~~术语：`src/se/cli/__init__.py:19` 缺 `src/se/__main__.py`，CLI 只有进程内 `main()`、没有任何可执行入口（`uv run se --help` 报 program not found、`uv run python -m se --help` 报 No module named se.__main__），spec-infra §1.4 的 `se run --idea <text>` 与 §2 入口都不可用；若受白名单限制，应另开接线票，不能算本单已交付。~~ → 已解决（2026-12-12）：入口已落地，spec-infra §1.4/§2 的 `se run --idea <text>` 与 `python -m se` 均可用（commit aae5251）。

**倾向哪个**：另开接线票补 `[project.scripts] se = "se.cli:main"` 与 `src/se/__main__.py`，并把 `uv run se run --idea x` 纳入 verify；本单交付以该票完成为准。

**为何不自己定**：pyproject.toml 与 `src/se/__main__.py` 不在本单白名单内，且「另开票补入口」还是「本单必须一并交付才能算 DONE」属于验收口径，需人拍板。

## 2026-12-12 · 工单 4 · 页面服务（feat/4-page-server）— 审查 blocking 2 条

**我在哪**：worktree `D:/Project/SE/.se/worktrees/4`，commit e1ed23e，门禁 `npm --prefix src/ui run build && uv run pytest -q tests/e2e/ui` 原文摘要 `✓ built in 390ms` / `6 passed in 4.64s`。

**卡在哪**（按视角）：
- ~~隐患：`src/ui/server/index.ts:321` 的 done/ 与 pending 两处 `fsp.stat(...).catch(() => null)` 把 EPERM/EACCES/EBUSY 等一切 stat 错误静默当成「文件不存在」，且两次 stat → temp+rename 是非原子 check-then-act（withWriteLock 只序列化本进程）；编排器在两次 stat 之间移入 `control/<uuid>.json` 或 stat 瞬时失败时，重试会再写出同 key 命令（已存在的 pending 也会被 rename 覆盖），使 rerun-ticket/adjudicate 被执行两次；应改独占创建 pending（open 'wx'），EEXIST 时再判 done。~~ → 已解决（2026-12-12）：新增 `statOrMissing` 仅把 ENOENT 当不存在、其余上抛；control 写改 `fsp.open(pending, "wx")` 独占创建，EEXIST 时再判 done；补同 key 并发用例（commit e7a881f）。
- ~~测试：本单 `git diff --numstat` 合计新增 1057 行（server/index.ts 589 + tests/e2e/ui/test_page_server.py 410 + 其余 58），超 CLAUDE.md 铁律 #2 单票 ≤300 行，按「超了拆开」本轮产出不算完成，实现与 e2e 应拆两张工单。~~ → 已解决（2026-12-12）：依据 D-087 一次性例外记 DONE，实际 1057 行与例外理由记入 DEVLOG；同一原因不得再次例外。

**倾向哪个**：control 写入改 `open(..., 'wx')` 独占创建 + EEXIST 再判 done 并补并发用例；同时把本单拆成「最小 UI 工程」与「页面服务端点 + e2e」两张票重新提交。

**为何不自己定**：拆票会改变本轮已实现内容的交付边界与 commit 归属，拆分切面需人决定；独占创建语义还牵涉与 #3/编排器轮询时序的跨票约定，不宜由记账轮单方面改。

## 2026-12-12 · 工单 5 · 假票跑全程（feat/5-fake-ticket）— 审查 blocking 5 条

**我在哪**：worktree `D:/Project/SE/.se/worktrees/5`，commit f48773e，门禁 `cd D:/Project/SE/.se/worktrees/5 && uv run pytest -q tests/e2e/test_fake_ticket.py 2>&1 | tail -40` 原文摘要 `.....` / `5 passed in 0.69s`。

**卡在哪**（按视角）：
- ~~隐患（3）：`src/se/runtime/_fakes.py:93` on_start 回调抛异常（如 `_persist` 写 state.json 失败）时没有 kill/wait/communicate 兜底，子进程继续存活且 PIPE 未关，orchestrator 判 FAILED 并清空 running 后孤儿 pid 从 state 消失；实测 on_start 抛 OSError 后 0.5s tasklist 仍见子进程。`_fakes.py:103` 超时只 kill 直接子进程，紧接着无超时 `communicate()`，Windows 孙进程继承 stdout/stderr 管道句柄时永久阻塞（30s 孙进程实测外层 `timeout 8` 退出码 124），probe 的 `subprocess.run(timeout)` 同样只杀直接子进程。`src/se/orchestrator/_internal/orchestrator.py:112` executor 返回非 Mapping（如 None，属契约违约但不抛异常）时 `_derive` 抛 AttributeError 被吞却未把 outcome 归一化为 `{}`，121/191 行在 try 外 `outcome.get` 再抛 AttributeError；因 on_start 已写 RUNNING，state.json 永久停在 RUNNING + 死 pid，run_once 只挑 QUEUED 后再也无法推进（复现：返回 None 后抛 AttributeError，state 仍 `ticket=RUNNING`、`seq=3`）。~~ → 已解决（2026-12-12）：`_fakes.py:78-116` 统一 `_kill_tree`（Windows `taskkill /F /T`，POSIX `killpg` + `start_new_session`）与 `_stop_and_drain`（有界第二次 `communicate` + 关管道）；on_start 异常先清理再上抛；`orchestrator.py:110-130` 非 Mapping 归一化 `{}`，`spawn_pid` 在 try 内做类型守卫，异常路径最终 persist 清空 `running`。回归：`tests/unit/test_fakes.py` 3 条、`tests/unit/test_orchestrator.py` 1 条；commit bdf6610 / cf13155 / 338366e。
- ~~测试（1）：本票 `main...HEAD` 新增 702 行（316+5+128+219+34，另 19 行删除），`orchestrator.py` 单文件已 338 行，超 CLAUDE.md 铁律 2 的「单张 ≤300 行」；#4 已按 D-087 例外一次，同一原因不得再例外，若走例外也须在 DEVLOG 记录实际行数与理由，否则不能记 DONE。~~ → 已解决（2026-12-12）：拆为 5a 假执行器端口（383 行）/ 5b 编排器执行判定（410+/19-）/ 5c 端到端接线（219 行），每张分支独立门禁；实际行数与超限原因见 DEVLOG 三条交付记录；原 702 行实现保留在 `feat/5-fake-ticket`（commit bdf6610）。
- ~~术语（1）：`orchestrator.py:246` `_seed` 把任务项 playbook 写成 `"fake-ticket"`，它不是 `graph.json.workflow.playbooks` 的任何 v1 剧本（spec-orchestrator §4.2 只列 discussion.v1 / doc-*.v1 / task-plan.v1 / coding.v1 / test-code.v1），而 `"fake-ticket"` 是开发层工单 slug（G-21），glossary G-52 禁止开发层词与运行层词互借；该值经 task_created 事件与 `state.json.tasks[].playbook` 落到 UI/图消费方，按 playbook 解析必然找不到剧本。~~ → 已解决（2026-12-12）：改为 `coding.v1`（spec-orchestrator §4.2 的 v1 coding 剧本；G-52）；`tests/unit/test_orchestrator.py` 断言 `state.tasks[0].playbook` 与 `task_created` 事件均为 `coding.v1`；commit 338366e。

**倾向哪个**：`_fakes.py` 超时与异常路径统一走「kill 进程树（Windows 用 taskkill /T 或 Job Object）+ 有界第二次 communicate + 关闭管道」，on_start 抛错时先清理子进程再上抛；orchestrator 在 `_derive` 或 `run_once` 把非 Mapping 归一化为 `{}` 并记 FAIL_CONTRACT，且异常路径也落事件、清 running。行数上倾向按用户要求把本票拆成「假端口实现」与「e2e 接线/判定」两张，不套 D-087 例外；playbook 改用合法 v1 剧本名或登记新术语后再用。

**为何不自己定**：进程树清理方式（taskkill /T、Job Object 或 psutil）牵涉 Windows 跨版本行为与是否引入依赖；非 Mapping 归一化后记 FAIL_CONTRACT 还是 FAILED 属判定语义，需与 spec-orchestrator §4.5 对齐；702 > 300 的拆票切面会改变本轮交付边界与 commit 归属，且 D-087 二次例外被明令禁止；playbook 取值是改假数据还是先登记术语（glossary/docs 本轮不可改）需人拍板。

## 2026-12-12 · 集成验收 · 干净环境跑不起来（clone @ 9a23a38）

**我在哪**：干净环境 `D:/se-accept-20261212-1/repo`（git clone 自 `D:/Project/SE`，HEAD 9a23a38，工作区干净）；对照主仓 `D:/Project/SE`。

**卡在哪**：
- 干净环境 `npm --prefix src/ui ci` exit 1：缺 `package-lock.json`（`git ls-files src/ui` 未含该文件）；随后 `npm run build` exit 1（vite not found）、`/` 返回 404、`uv run pytest -q` 为 59 passed / 7 errors。
- `uv run se run --idea "做一个待办清单"` 虽 exit 0，但 run 目录 status=`running`、tasks/tickets 为空、`events.jsonl` 0 行，未跑起假流程。
- 按 D-089 新口径复核：5a 生产 196 行合规；5b 生产新增 340 行（净 321）仍超 300。

**倾向哪个**：① 把 `package-lock.json` 纳入版本控制（主仓 `npm install --package-lock-only` 生成后提交），再重跑六步验收；② 5b 是否再拆（可把持久化 / 事件落盘与调度主循环分开）请人定；③ `se run` 只建空 run 是否符合“真跑一次”的验收口径，请人明确。

**为何不自己定**：用户要求任何一项失败即 BLOCKED、不许修完再报通过；补锁文件会新增版本控制文件并改变干净环境可复现性，5b 再拆会改变已合并交付边界，`se run` 的验收口径涉及产品范围，均需拍板。

## 2026-12-12 · 工单 8 · se run 接线跑完整流程（feat/8-run-full-flow）— 审查 blocking 4 条

**我在哪**：worktree `D:/Project/SE/.se/worktrees/8`，commit c6ebcf6，D-090 verify 原文 `OK runs\20261212T115735268577Z-ebabf9a8`（status=completed、graph.json 存在、events.jsonl > 0）。

**卡在哪**（按视角）：
- 隐患（1）：`src/se/orchestrator/_internal/orchestrator.py:224` 第二段冻结只调 `seal_tasks([])` 写 graph.json，未落 `task_graph_sealed` 事件；实测 graph.json 有 `task_graph_sealed_at` 而 events.jsonl 无该事件，F 收不到任务区封存。
- 测试（2）：`orchestrator.py:232` seal_tasks 后未发 `task_graph_sealed`（spec-orchestrator §4.9 最小事件集、spec-ui #14 要 task_graph_sealed_at/task_count/coding_task_count/test_code_task_count），`tests/e2e/test_run_full_flow.py` 只断言 graph.json 字段；`orchestrator.py:70` P-PROPOSAL 必填写 `## Decision Request`，测试只断言 artifacts 文件存在、未校验章节内容。
- 术语（1）：`orchestrator.py:70` 的 `## Decision Request` 已被 G-64/D-060 废弃，spec-doc-contracts §3.1 以 `## 决策依据` 取代并禁止审批请求措辞；该表同时驱动 `_planning_probe`，合规 proposal 反被判 FAIL_GATE，每次 se run 都封存含废弃术语的 proposal.md。

**倾向哪个**：seal_tasks 后发出 `task_graph_sealed` 事件并带 spec-ui #14 的四个字段，e2e 断言事件存在；P-PROPOSAL 改为 `## 决策依据` 并让 `_planning_probe` 校验该小节，补章节内容断言。

**为何不自己定**：事件字段集与 proposal 契约小节属跨域契约（spec-orchestrator / spec-ui / spec-doc-contracts），改动会牵动 #8 已提交的 verify 与 e2e 断言；记账轮不改代码，需下轮修复或人拍板契约细节。

## 2026-12-13 · 工单 10 · 修 4 个已知 nit（feat/10-fix-known-nits）— 审查 blocking 2 条（已解）

**我在哪**：worktree `D:/Project/SE/.se/worktrees/10`，commit 4409049，verify 原文 `OK 20261212T163213005528Z-f705db1c` / `EXIT_CODE=0`；四条门禁中 ruff check / mypy / pytest 通过，`ruff format --check .` exit 1（planning.py，main 引入、不在白名单）。

**卡在哪**（按视角）：
- ~~测试：本票 src 净新增 495-47=448 行（doc_contracts.py +265、orchestrator.py +183/-40、changelog +47/-7），超 D-091 的 400 行上限；BACKLOG #10 note 明确写「若实测超 400 行，按 D-091 拆为 10a（封存时序 + changelog 坏行）与 10b（doc_status + task.md 解析），不许例外」，实际未拆，违反 CLAUDE.md 铁律 #2。~~ → **已解**：按 D-094 记为「4 个 nit 打包」的建票失误，本票 448 行例外一次（超 48 行，构成见 DEVLOG），不拆票；同一原因不得再例外。
- ~~术语：代码新增并引用 `doc_status_changed` / G-78 / D-093，但本分支 docs/glossary.md、docs/DECISIONS.md、docs/spec-orchestrator.md、docs/spec-ui.md 都没有这些条目（`git show HEAD:docs/...` 命中均为 0，登记只存在于主工作区的未提交改动），分支单独合并后为悬挂引用且违反 CLAUDE.md 第 5 条。~~ → **已解**：4 个 docs 文件已随票提交（commit 0ade571），`git grep -c 'doc_status_changed' HEAD -- docs/` 每份 ≥1、`git grep -c 'G-78' HEAD -- docs/glossary.md` =1；D-094 与 CLAUDE.md 补充同票提交（commit c006e0f）。

**倾向哪个**：按 BACKLOG #10 note 把本票拆为 10a（封存时序 + changelog 坏行）与 10b（doc_status + task.md 解析）重新提交，各自控制在 400 行内；同时把 D-093/G-78/doc_status_changed/事件清单的 docs 改动（glossary、DECISIONS、spec-orchestrator、spec-ui）并入对应分支提交。

**为何不自己定**：拆票会改变本轮已实现内容的交付边界与 commit 归属，且 10a/10b 的切面是 BACKLOG 给定的验收边界；docs 登记涉及四个规格文件的跨域契约，是否随本票合并还是另立文档票需人拍板；记账轮不改代码与 docs，故只记录不代为修改。

## 2026-12-13 · 工单 11 · 真探针（feat/11-real-probe）— 审查 blocking 4 条

**我在哪**：worktree `D:/Project/SE/.se/worktrees/11`，分支 HEAD `04745c6`，verify 原文 `OK 0 7` / `EXIT_CODE=0`；四条门禁（含前端 build）全绿：ruff check `All checks passed!`、ruff format `54 files already formatted`、mypy `Success: no issues found in 17 source files`、全量 `uv run pytest -q` → `87 passed in 10.85s`。

**卡在哪**（按视角，均已处理）：
- ~~隐患（2）：`tests/e2e/test_fake_ticket.py:76` 仍写 `probe=harness.probe`，但本票已删除 `FakeCliHarness.probe`，构造 Orchestrator 即 AttributeError（全量 pytest 3 failed），且 scenario 中 probe_exit_code=1 的 FAIL_GATE 用例失去替身，必须同步改这个调用点；`src/se/runtime/_internal/planning.py:57` 生成的 probe_cmd 只查 cwd 下 state.json，coding 票门按 spec-orchestrator §4.5 在干净 worktree 执行而 worktree 无 state.json，T1.1 门恒 FAIL_GATE；退回 run_dir 则 state.json 已存在、探针恒真（实测 cwd=run_dir→0、cwd=worktree→1），coding 结果未被验证，应改查该票在 worktree 的真实产物（如 src/app.py）。~~ → **已处理**：问题 1（e2e 接线）本票已修，注入真实 `se.probe.ProbeRunner` 并新增真实子进程用例（commit 04745c6）；问题 2（probe_cmd 的 cwd 与判定语义）转 #11b（`gate-probe-semantics`，deps [11]）。
- ~~测试（1）：`tests/e2e/test_fake_ticket.py:76` 的 `_orchestrator()` 仍传 `probe=harness.probe`；main 上该文件 5 passed，本工作树 3 failed（AttributeError），且无任何 e2e 用例走到新 ProbeRunner，修好前全量 pytest 不可能绿。~~ → **已处理**：本票已修；`tests/e2e/test_fake_ticket.py` 现在用真实 `ProbeRunner`，新增 `test_real_probe_executes_commands_and_judges_exit_codes`（真实子进程，断言 0 与 7）；全量 `uv run pytest -q` → `87 passed in 10.85s`。
- ~~术语（1）：同一调用点删除假探针后未同步，修它要改第 6 个文件，超出本票 5 文件预算，应把它并入票面范围或先留兼容 shim。~~ → **已处理**：按 D-094 认定为同一因果单元（删 API 与同步调用点），文件预算 5→6，未留兼容 shim；行数例外见 DEVLOG。

**倾向哪个**：把 `tests/e2e/test_fake_ticket.py` 并入本票范围（升为 6 文件）或拆出 11b 专门改 e2e 注入点（注入 lambda/可控假探针，保留 probe_exit_code=1 场景）；probe_cmd 改为检查 worktree 中该票真实产物而非 state.json；或先留 `FakeCliHarness.probe` 兼容 shim 让全量 pytest 回绿，再由后续票删。

**为何不自己定**：改 e2e 会改变票面文件范围与交付边界（5→6 文件，涉及 D-091/D-094 的拆票口径），并入还是拆票、留 shim 还是直接换注入属验收边界，需人拍板；probe_cmd 检查什么产物牵涉 spec-orchestrator §4.5 的门语义与后续 #14/#15 的接线契约，记账轮不改代码，故只记录不代为决定。

## 2026-12-13 · 工单 12 · 真执行器（feat/12-real-executor）— 审查 blocking 1 条（已解）

**我在哪**：worktree `D:/Project/SE/.se/worktrees/12`，分支 `feat/12-real-executor`，commit 1cb4cfd，verify 原文 `OK 0 7 True` / `EXIT_CODE=0`；门禁 `npm --prefix src/ui run build` 与全量 `uv run pytest -q` 均 exit 0（`✓ built in 420ms` / `102 passed in 12.08s`）。

**卡在哪**（按视角）：
- ~~隐患（1）：`src/se/runtime/_internal/cli_agent.py:198-201` 的超时兜底并非注释宣称的 hard bound。当 kill 漏掉任何仍持有继承 stdout/stderr 的进程（line 360 的 `_job_assign` 返回 False 且 leader 已先退出，或孙进程在赋值前已 spawn，或 line 192 的 `TerminateJobObject` 返回 0 未检查）时，第二次 communicate 超时后 `_close_pipes` 的 `TextIOWrapper.close()` 会等待阻塞中的 reader 线程释放缓冲锁，直到该进程退出。实测令 `_job_assign` 返回 False、leader spawn 一个 `sleep(60)` 孙进程后立即退出，`run()` 在 60.1s 后才返回且 `returncode=None`（对 20s 孙进程单独测 `stdout.close()` 也卡了 19.05s）。后果是编排器可能永久挂起、票卡在 RUNNING，verify 的 elapsed<10s 也会在竞态下失败；当前 verify 通过只因 fake harness 的 leader 存活且 job 赋值成功。~~ → **已解**，见下。
- ~~测试（1）：新增回归用例 import `se.runtime._internal`，违反 acceptance 4「测试只 import 包根公开入口」；commit `54b6f70` 已改为 `sys.platform` 故障注入，旧实现下仍失败。~~ → **已解**。

**后续（同日，已解）**：commit `a03833c` 把子进程 stdout/stderr 直写日志文件（不再有管道 reader 可阻塞），超时只 `wait` 领队进程，`_kill_tree_and_wait` 上限 5s+1s，`TerminateJobObject` 返回值被检查并在 `finally` 清理残留。实测旧实现 60.3s / 新实现 0.2s。复审另发现新增回归用例 import `se.runtime._internal` 违反 acceptance 4（测试只 import 包根公开入口），commit `54b6f70` 改用 `monkeypatch.setattr(sys, "platform", "linux")` 触发同一无 job 路径，旧实现下仍失败、当前实现连跑 10 次稳定。终态 DONE，commit `54b6f70`。

**倾向哪个**：超时/异常路径不再依赖 `TextIOWrapper.close()` 等 reader 线程解锁——改用非阻塞方式关闭管道（或先 dup/关闭底层 fd、让 reader 线程 daemon 化），并给 Windows job 设 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`、`TerminateJobObject` 返回 0 时回退 `taskkill /T`；同时让 verify 增加「leader 早退 + 孙进程持管道」的用例。

**为何不自己定**：这是编排放到 RUNNING 后可能永久挂起的跨进程生命周期语义，改法牵涉 POSIX/Windows 两套杀树与管道排空契约（会影响 `_fakes.py` 的共享逻辑），并由 verify 的硬性 elapsed<10s 约束兜底；属需人拍板的 blocking，本轮 fixes=0，故记录不代为修改。

## 2026-12-13 · 工单 11.3 · ProbeRunner 超时硬上限与进程树清理（feat/11.3-probe-hard-timeout）— 审查 blocking 2 条

**我在哪**：worktree `D:/Project/SE/.se/worktrees/11.3`，分支 `feat/11.3-probe-hard-timeout`，commit 357cd85，verify 原文 `OK 124 1.51s` / `EXIT_CODE=0`。

**卡在哪**（按视角）：
- 隐患（2）：`src/se/probe/__init__.py:438` Windows 领队在 Popen 返回后才加入 job，job 非 None 时 known 不刷新、`_tree_alive` 只信 job，赋值前 spawn 的子进程逃逸，领队退出后按退出码（可能 0）判通过且孙进程永不被杀（verify 强制 job 不可用绕开该路径）；`src/se/probe/__init__.py:317` jobless 超时路径拿 pid 当身份，对早已退出的后代逐个 `taskkill /F` 再 `taskkill /F /T /PID process.pid`，pid 被 Windows 复用时会误杀无关进程树。

**倾向哪个**：job 路径先以 CREATE_SUSPENDED 启动领队并入 job 后再 resume（或 job 非 None 时仍刷新 known 并按 job+known 双判），保证赋值前不 spawn；jobless 路径改为按身份校验（启动时间/句柄）再杀，或统一走可注入的树句柄，避免裸 pid `taskkill`。

**为何不自己定**：这涉及 Windows job 的创建/赋值时序与杀进程树契约，会改动 `ProbeRunner` 的 spawn 路径与 POSIX/Windows 两套清理语义，并与已定稿的 verify（强制 job 不可用）保持一致；属需人拍板的进程生命周期语义，本轮 fixes=0，故只记录不代为修改。

## 2026-12-13 · 工单 13 · 真 provider：Anthropic API 超时、重试与失败分类（feat/13-real-provider）— 审查 blocking 4 条（已解）

**我在哪**：worktree `D:/Project/SE/.se/worktrees/13`，分支 `feat/13-real-provider`，commit 50c73ce，verify 原文 `OK` / `EXIT_CODE=0`。终态 DONE，main `be50472`。

**卡在哪**（按视角，均已处理）：
- ~~隐患：`src/se/runtime/_internal/direct_model.py:272` 200 响应体非合法 Message 信封（非 JSON 抛 JSONDecodeError、缺 content 时 `getattr` 返回 None 使 for 循环抛 TypeError）时异常原样逃出，未归为 `ProviderError("contract")`。~~ → **已解**：`complete()` 捕获 SDK 的 `json.JSONDecodeError`；`_parse_response()` 对非块列表 content（含 None）抛 `ProviderError("contract")`；新增 2 条单测（当前实现下失败）+ verify 真实 HTTP 的非 JSON 与缺 content 用例（commit 4866795）。
- ~~隐患：`:258` 注入 client 的 SDK 默认 `max_retries=2` 未关闭，`max_attempts=2` 实测发出 6 个 HTTP 请求而 attempts 报 2，超时也被 SDK 内部重试，违反 D-009。~~ → **已解**：创建 client 传 `max_retries=0`，注入 client 也在 `_client_or_create()` 置 0；新增 `test_injected_client_sdk_retries_are_disabled`；verify 用本机 HTTP 计数断言 `max_attempts=2` 实际只发 2 个请求（commit 4866795）。
- ~~测试：`pyproject.toml:39` `ruff format --check .` 退出 1，8 个已入库 `tools/verify/*.py`（含冻结的 ticket_13.py）未格式化，main 同状。~~ → **已解**：转为基础设施债，main commit `e6c4eb6` 执行 `uv run ruff format tools/verify/`（8 files reformatted），`ruff format --check .` → `66 files already formatted` / exit 0。
- ~~术语：`src/se/runtime/_internal/direct_model.py:38` 新增 `ProviderError.kind` 四值封闭集 `retryable`/`fatal`/`timeout`/`contract` 与 `ProviderError` 类型未在 `docs/glossary.md` 登记，违反 CLAUDE.md 第 5 条，而 verify 与测试已把四值当公开契约硬编码。~~ → **已解**：`docs/glossary.md` 登记 G-79 失败分类与 G-80 `ProviderError`；`docs/DECISIONS.md` 新增 D-097 指向 `spec-execution.md` §4.5 的派生状态（commit 4866795）。

**倾向哪个**：把 200 非 JSON/缺 content 统一包成 `ProviderError(kind="contract")`；显式 `Anthropic(..., max_retries=0)` 再由自有 max_attempts 重试；`ruff format` 扩展 `tools/verify/*.py` 的 exclude 或另票处理；在 `docs/glossary.md` 登记「失败分类」及四个取值（或复用 D-078 既有表述）。

**为何不自己定**：失败分类词表是跨层公开契约（verify/测试/编排器消费方硬编码），登记位置与是否复用既有决策需人拍板；`tools/verify/*.py` 为已定稿冻结脚本、`docs/` 在记账轮禁改，`ruff format` 的 exclude 口径与 glossary 登记都超出本票白名单，本轮 fixes=0，故只记录不代为修改。

## 2026-12-13 · 工单 14 · 返工 loop 与熔断（feat/14-rework-circuit-breaker）— 审查 blocking 12 条

**我在哪**：worktree `D:/Project/SE/.se/worktrees/14`，分支 `feat/14-rework-circuit-breaker`，commit `88a1884`，verify `cd D:/Project/SE/.se/worktrees/14 && uv run python tools/verify/ticket_14.py` 原文 `OK 20261213T105806558330Z-b194cf29`（exit 0）。

**卡在哪**（按视角）：
- 隐患（6）：① `orchestrator.py:699,778`（id 源头 `doc_contracts.py:107`）task.md 的 id 未按 spec `^[A-Za-z][A-Za-z0-9._-]*$` 校验就拼进文件系统路径，id=`..` 时 target 解析为 run_dir 本身，seal_quarantine 先 `_force_rmtree(target)` 删掉 state/events/artifacts（已在临时目录实测），且 id 与 planning 任务同名时 `_adopt_coding_tasks`（:553）静默跳过该 coding 任务、run 仍以 completed 封存。② `attempts.py:100-114` Windows junction 的 `Path.is_symlink` 为 False，`copytree(symlinks=True)` 跟随 junction 复制外部目录，随后 rglob 穿过 junction 把外部真实文件 chmod（实测外文件被改 0o444）；docstring 声称跳过 junction，实际只跳过入口。③ `orchestrator.py:591` / `vcs/_internal/git.py:70,90` 默认相对 `paths.runs_dir="runs"` 使 worktree 根仍是相对 Path，git 以 cwd=run_dir/project 把 worktree 建到 `runs/<rid>/project/.se/worktrees/...`（已实测），ticket["worktree"] 的 cwd 相对路径不存在，Popen/copytree 失败，且 `config.paths.worktrees_dir` 完全未用。④ `orchestrator.py:620-659` task.md deps 成环时 `next()` 返回 None 直接 break，pending 仍 TODO、run_status_for 返回 running、run_to_completion 静默返回未封存 run（已复现 status=running、sealed_at=None、from==to 事件）。⑤ `orchestrator.py:812-823` / `git.py:82` `diff_names` 全仓无调用，D-017/spec-orchestrator §4.5 的 allowed_files 漂移校验（FAILED_DRIFT）未接线，接线还需 `-c core.quotepath=false`。⑥ `orchestrator.py:1` 整票 src 净 616 行，超 D-096 硬上限。
- 测试（2）：⑦ 本票 src 净 592 行（新增 616、删除 24：orchestrator +385/−24、attempts +130、git +96、vcs/__init__ +5），verify 绿（exit 0，`OK 20261213T105806558330Z-b194cf29`）但超 D-096 的 500 上限，BACKLOG #14 note 已要求拆 14a/14b。⑧ `orchestrator.py:701` on_exhausted 先复制隔离区再 `repo.remove_worktree`，后者 prune 掉 `.git/worktrees/<ticket-id>`，实测隔离区 `.git` 的 gitdir 指向已不存在的 `project/.git/worktrees/T1.1-a3-N_fix`（`git worktree list` 只剩 project），违反 D-056「最后一次失败的 worktree 不删」，后续 accept 的 `--no-ff` 合并无可用 worktree（verify 未覆盖合并）。
- 术语（4）：⑨ `orchestrator.py:859` 对具体类 `CliAgentExecutor` 做 isinstance 后 `copy.copy` 并改写私有 `_cwd`，越过 ExecutorAdapter 端口与 spec-infra §2.1 包边界。⑩ `orchestrator.py:466` 用 `getattr(executor,'command')` 探测 CLI 能力并把票包成 `__str__` 返回 id 的 dict 子类（`attempts.py:78-92`），把执行器私有序列化约定固化进编排器，且 input.json 的 `ticket_data.id` 变成嵌套整票对象。⑪ `attempts.py:94` 隔离区由 `seal_quarantine` 直接 copytree+chmod，不经 GitAdapter，D-056 要求 GitAdapter 增加 quarantine，注入的假/远端 GitAdapter 不覆盖隔离动作。⑫ `orchestrator.py:1` src 新增 616、净 592 行，超 D-096/CLAUDE.md #2 的 500 上限，须拆票。

**倾向哪个**：先按 BACKLOG note 拆 14a（vcs + 干净 worktree）/14b（尝试循环 + 熔断 + 隔离区）；id 加 spec 字符集/路径校验；隔离区走 GitAdapter 且用 `git worktree move` 保留注册关系（或不复制悬空 .git）；junction 改用 `os.lstat`/reparse point 识别并拒绝跟随；worktree 根改用 `config.paths.worktrees_dir` 并 resolve 成绝对路径；deps 成环判配置错误置 needs_human；`diff_names` 接线并加 `-c core.quotepath=false`；执行器 cwd 由 runtime 提供公开入口而非改私有属性。

**为何不自己定**：拆票切面是 BACKLOG 给定的验收边界，改交付边界与 commit 归属需人拍板；隔离区保留方式（worktree move vs 复制）、junction 处理口径、worktree 根配置键语义、依赖环判定（配置错误 vs 局部阻塞）均牵涉 D-056/D-017/spec-infra §1.3 的跨域契约；`docs/` 与 BACKLOG 在记账轮禁改，本轮 fixes=1 未全修，故只记录不代为修改。

## 2026-12-13 · 工单 14 · 12 条 blocking 的拆票归属（已拍板）

**结论**：按 D-096（592 > 500，无例外）与 D-094（独立验收/独立回滚）拆为 14a VCS 层 / 14b 尝试循环 / 14c 熔断隔离区 / 14d 事件接线 + #14 集成票；12 条 blocking 已逐条挂到对应子票 acceptance。上方原条目保留，下表只做归属标注。

| 编号 | 因果类别 | 归属子票 | 落到哪条 acceptance |
|---|---|---|---|
| B1 | 熔断隔离区 / 尝试循环 | 14c / 14b | id 校验与路径穿越（14c）；采纳冲突显式报配置错误（14b） |
| B2 | 熔断隔离区 | 14c | junction/symlink 不跟随，外部文件不被 chmod |
| B3 | VCS 层 | 14a | worktree 根取 `paths.worktrees_dir` 并 resolve 绝对路径 |
| B4 | 尝试循环 / 事件接线 | 14b / 14d | deps 成环判配置错误（14b）；`run_status_changed` 终态（14d） |
| B5 | 尝试循环 / VCS 层 | 14b / 14a | `FAILED_DRIFT` 接线（14b）；`diff_names` 加 `core.quotepath=false`（14a） |
| B6 | 跨票（拆票约束） | 14a–14d + #14 | 各子票 src 净 ≤500；#14 集成复验 |
| B7 | 跨票（拆票约束） | 14a–14d + #14 | 同上 |
| B8 | 熔断隔离区 | 14c | 最后失败的 worktree 保留注册，不得先复制再 prune |
| B9 | 尝试循环 | 14b | cwd 由 runtime 公开入口绑定，不改私有 `_cwd` |
| B10 | 尝试循环 | 14b | 不用 `getattr(executor,"command")`；`ticket_data.id` 为字符串 |
| B11 | 熔断隔离区 | 14c | 隔离动作走 GitAdapter 端口 |
| B12 | 跨票（拆票约束） | 14a–14d + #14 | 各子票 src 净 ≤500；#14 集成复验 |

**说明**：B6/B7/B12 是同一行数事实的三个审查视角，拆票即修复，故作为共同约束而非单票实现。`tools/verify/ticket_14a.py`–`ticket_14d.py` 已存在；当前 main 全部以「未实现」AssertionError 失败；`tools/verify/ticket_15b.py` 为 placeholder（D-098）。

## 2026-12-13 · 工单 14.1（BACKLOG 14a）· VCS 层：项目仓库、干净 worktree 重切与 diff（feat/14.1-vcs-git-layer）— 审查 blocking 2 条

**我在哪**：worktree `D:/Project/SE/.se/worktrees/14.1`，分支 `feat/14.1-vcs-git-layer`，commit `2634b4d`，verify `cd D:/Project/SE/.se/worktrees/14.1 && uv run python tools/verify/ticket_14a.py` 原文 `OK se-verify-14a-8j_vpbg5` / `EXIT_CODE=0`。

**卡在哪**（按视角）：
- 隐患（1）：`src/se/vcs/_internal/git.py:295-302` `git diff --name-only` 默认重命名检测，`git mv 未授权文件 白名单新路径 && git add -A` 只返回新路径，被删的未授权旧路径不进 `diff_names`（实测返回 `['allowed.py']`），D-017 白名单漂移检查静默放行；应加 `--no-renames`（或改 `--name-status`）。
- 测试（1）：`tests/unit/test_vcs.py:125` 干净重切用例的第二次尝试在全新路径 `attempt-2`，`add_worktree` 的「路径已存在先删」分支（`git.py:207-213`，`_force_rmtree` 与 exists+registered 两路）从未执行；D-016 固定路径下若残留上一轮目录，实现回归成不清理也全绿，D-052 该验收项无测试覆盖（CLAUDE.md 第 4/11 条）。应在同一路径上再次调 `add_worktree`（或预置残留目录）后断言 `leak.txt` 已消失。

**倾向哪个**：`diff_names` 加 `--no-renames`（或改 `--name-status` 保留删除路径）；干净重切用例在同一路径上重跑 `add_worktree` 或预置残留目录，断言 `leak.txt` 已消失。

**为何不自己定**：`tools/verify/ticket_14a.py` 已定稿且 D-098 规定实现方只读，修复需改实现与 `tests/unit/test_vcs.py` 并保持 verify 断言；diff 语义与 D-017/D-052 的验收口径需与冻结脚本对齐，记账轮不改代码，故只记录不代为修改。

## 2026-12-13 · 工单 15 · 把真执行器与真 provider 接进 se.run（单次尝试，不返工）（feat/15-wire-se-run）— 审查 blocking 1 条

**我在哪**：worktree `D:/Project/SE/.se/worktrees/15`，分支 `feat/15-wire-se-run`，commit `a4d8c31`，verify `cd D:/Project/SE/.se/worktrees/15 && uv run python tools/verify/ticket_15.py; echo "---VERIFY_EXIT:$?"` 原文 `OK 20261213T132121636565Z-7f00e082 20261213T132122061242Z-f5abe249 provider_requests=1` / `---VERIFY_EXIT:0`。

**卡在哪**（按视角）：
- 隐患（1）：本分支代码未过 ruff format——`src/se/runtime/_internal/cli_agent.py:75` 的 `_log_component` 与下方注释间少一个空行，`src/se/orchestrator/_internal/orchestrator.py:216` 的 `stopped = self._run_coding_phase(...)` 被拆成三行（未超 100 列）；实测 `ruff format --check .` 输出 `2 files would be reformatted, 65 files already formatted` 且 exit 1（main 同名两文件为 `2 files already formatted`），四条门禁的格式门必红，全量 pytest 虽 143 passed 也无法关闭本票。

**倾向哪个**：对 `cli_agent.py` 与 `orchestrator.py` 跑 `uv run ruff format`（或手工补空行/合并行），随后重跑四条门禁确认 `66 files already formatted` / exit 0。

**为何不自己定**：本轮为记账轮，fixes=0，不改代码；该格式差异可由实现方一条命令修复，但按流程记账 agent 不代为改动被审分支，故记录待实现方重跑。

## 2026-12-13 · 工单 14a / 15 · blocking 关闭（父流程修复）

**14a（`feat/14a-vcs-git-layer` @ `66a4c3a`）**
- 重命名检测 blocking：`diff_names` 增加 `--no-renames`；新增 `test_diff_names_reports_both_sides_of_a_rename`，断言 `git mv old.py allowed.py` 相对 HEAD 返回 `{"old.py", "allowed.py"}`。
- 干净重切测试 blocking：`test_clean_recut_at_the_same_path_does_not_leak_the_previous_worktree` 改为同一固定路径重切（覆盖已注册 worktree 分支）；新增 `test_add_worktree_discards_a_leftover_unregistered_directory` 覆盖 `_force_rmtree` 分支。
- 结果：`uv run pytest -q tests/unit/test_vcs.py` → `18 passed in 7.17s`；verify `OK se-verify-14a-dn0jj4c2` / exit 0；四条门禁全绿；src 净 334 行。
- 分支名：工作流把 14a 挑成 14.1，已重命名为 14a；PROGRESS 保留 14.1 行作历史。

**15（`feat/15-wire-se-run` @ `5ef93ae`）**
- ruff format blocking：对 `cli_agent.py` / `orchestrator.py` 执行 `uv run ruff format`；`ruff format --check .` → `67 files already formatted` / exit 0。
- 结果：verify `OK 20261213T135356298308Z-c7acac98 20261213T135356734732Z-ca1b3e54 provider_requests=1` / exit 0；四条门禁全绿；src 净 292 行。

## 2026-12-13 · 15 合并后复核：真 provider 未接进 se.run（新 blocking）

**我在哪**：main `8e7385e`；手动 run `20261213T140923318624Z-5518b48c` 完成，`status=completed`、54 events、9 artifacts。

**现象**：本机假 provider（`127.0.0.1:41999`）在 `uv run se run --idea "做一个待办清单"` 期间只打印 `listening`，**0 个 HTTP 请求**；`src/se/__init__.py` 的 `direct_executor=PlanningExecutor()`，`DirectModelExecutor` 未被构造/调用。`tools/verify/ticket_15.py` 的 `provider_requests=1` 来自脚本内独立构造的 `DirectModelExecutor`，不经过 `se.run`；审查 nit #7 已指出同一盲区。

**卡在哪**：15 的 title「真 provider 接进 se.run」与 acceptance 第 3 条未满足。15 的 ruff format blocking 已关闭；这条是合并后手动真跑发现的新 blocking。

**倾向哪个**：`se.run` 在检测到 provider 配置（env `ANTHROPIC_*` 或新 `[provider]` 节）时用 `DirectModelExecutor` 作为 `direct_executor`；verify 改为断言 `se.run` 期间假 provider 收到 ≥1 请求；或另立 15c（provider 接线），15b deps 保持 `[14,15]`。

**为何不自己定**：这改变 15 的交付边界与 `se.run` 的默认 planner 语义，且需要处理 planning 文档的模型应答契约；本轮按用户「做完停下」未改代码，只记录。

**进展（同日）**：已在 `feat/15-rework-provider` @ `30baba1` 重做——`SE_PROVIDER=1` 显式 opt-in 时 `se.run` 用 `DirectModelExecutor`；新 verify 经 `se.run` 收到 7 个假 provider 请求、run `completed`。

**关闭（同日）**：已合并 main `463f845`；新 verify `OK 20261213T142758839990Z-22e184ab provider_requests=7 artifacts=8` / exit 0；main 门禁 `162 passed, 1 deselected`。15 的 ruff format blocking 也已在 `5ef93ae` 关闭。**#15 的 blocking 全部关闭。**

## 2026-12-14 · 工单 14c · 熔断与隔离区（feat/14c-quarantine-circuit）— 审查 blocking 3 条

**我在哪**：worktree `D:/Project/SE/.se/worktrees/14c`，分支 `feat/14c-quarantine-circuit`，commit `580a076`；verify 原文 `OK 20261213T181918133829Z-624fc229` / `EXIT_CODE=0`；四条门禁全绿（build `✓ built in 323ms`、ruff check `All checks passed!`、ruff format `78 files already formatted`、mypy `Success: no issues found in 23 source files`、pytest `177 passed, 1 deselected in 33.53s`）。

**卡在哪**（按视角）：
- 隐患（1）：`src/se/vcs/_internal/git.py:339` 的 `_absolute_path` 先用 `Path.resolve()` 把 run_dir/quarantine 的 junction/symlink 解析成外部真实目录，:347 的 `_is_link_like(root)` 恒为 False；失败 agent 从 CLI 请求（cli_agent.py 带 run_dir）可把空 `quarantine/` 换成指向外部的 junction，隔离区及只读遍历落到 run 目录外（可能 chmod/删除外部文件），路径逃逸时 `relative_to` 还会把绝对路径写进 state。
- 隐患（2）：`git.py:342` 的任务 id 只按 `[A-Za-z][A-Za-z0-9._-]*` 校验，Windows 保留设备名（CON/NUL/AUX/PRN/COM1…）与尾点 id（如 `T1.`）都能通过；`git worktree move`（:373）到 `quarantine/CON` 会先完成改名/注册、再在写 `.git` 时失败，异常被 `_quarantine_exhausted` 吞成一条 ticket error，留下源目录已消失、注册指向坏路径、state 仍指旧路径的半移动现场，破坏要求 2「不能破坏 worktree 注册」。
- 测试（3）：`tools/verify/ticket_14c.py` 只作为未跟踪文件存在于 `D:/Project/SE/tools/verify/`，分支 `feat/14c-quarantine-circuit` 的 `main...HEAD` 没有它；在 14c 工作树 `ls tools/verify/ticket_14c.py` 为 No such file，执行本票验收命令实测 exit 2（Errno 2），无法从分支复现验收（脚本本身用工作树 venv 从 main 路径运行是 exit 0）；14a/14b 的脚本都随各自 feature 提交（eb9e80b / aa68153）。

**倾向哪个**：① `_absolute_path` 先以 `os.path.islink`/`Path.is_symlink` + Windows reparse point 校验 run_dir/quarantine 根，确认不是 link 后才 `resolve()`（或不做 resolve、只用 `absolute()`），并固定隔离区根为本 run 目录下的真实子目录；② task-id 校验追加拒绝 Windows 保留设备名、尾点/尾空格，并在 `git worktree move` 前校验目标路径可用，move 后写 `.git` 失败要回滚或明确 fail-closed 并记录实际隔离位置；③ 把定稿 `tools/verify/ticket_14c.py` 原样纳入 `feat/14c-quarantine-circuit` 分支提交（不改脚本内容）。

**为何不自己定**：本轮为记账轮，不改代码与 verify；B1/B2 的修复涉及隔离区路径解析语义与 D-056「worktree 注册保留」的交互，需与 spec-orchestrator 的隔离区契约对齐；B3 按 D-098 须由非实现方/编排器把定稿脚本同步进分支，实现方与记账 agent 都只读，故只记录不代为修改。

**后续（同日，已解）**：3 条 blocking 均已在 `feat/14c-quarantine-circuit` @ `29965dd` 关闭。①`quarantine_worktree` 以 `resolve=False` 的词法绝对路径校验 `root`/`source`，`mkdir` 后再检一次；②新增 `_validate_quarantine_task_id` 拒绝 Windows 保留设备名与尾点，move 前探测目标名可用，move 失败后 best-effort `git worktree repair`；③定稿 `tools/verify/ticket_14c.py` 原样提交（sha256 与主工作区一致，脚本零改动）。verify `OK 20261213T184635586508Z-0e444e9d` / exit 0；门禁 `178 passed, 1 deselected`；src 净 292 行。

**合并后关闭（main `86577ef`）**：3 条 blocking 随 `feat/14c-quarantine-circuit` squash 合并进 main；main verify `OK 20261214T020329328632Z-59650afc` / exit 0，门禁 `178 passed, 1 deselected`。**#14c 的 3 条 blocking 全部关闭。**

## 2026-12-14 · #15 的 verify 为什么没抓到编码阶段被跳过

**结论**：`tools/verify/ticket_15.py` 只断言了 `provider_requests >= 1`、`state["status"] == "completed"` 与 artifacts 非空。这三条在编码阶段被整段跳过时同样成立——7 个规划阶段的 direct 票已经会请求假 provider 并把 run 标成 `completed`。它没有断言 `state.tasks` 含 `T1.1`、`logs/T1.1-a1-*/` 有 `input.json` / `stdout.log`、`graph.tasks` 与 `state.tasks` 数量相等、`changelog.ndjson` 非空，因此 `self._executor is None` 的缺陷从 verify 盲区漏过。

**防再发**：`tools/verify/ticket_15c.py` 把上述四条写成断言，并把 `(c) graph != state` 放在最前；脚本经 `se.run` 公开入口 + subprocess，不自行构造 `Orchestrator`。当前 main 上实测先报 `AssertionError: (c) graph 8 != state 7`。

## 2026-12-14 · 工单 14d · 返工事件接线（feat/14d-rework-events）— 审查 blocking 1 条

**我在哪**：worktree `D:/Project/SE/.se/worktrees/14d`，分支 `feat/14d-rework-events`，commit `e3f6086`；verify 原文 `OK 20261214T034228800140Z-d180596d` / `VERIFY_EXIT=0`；四条门禁全绿（build `✓ built in 419ms`、ruff check `All checks passed!`、format `80 files already formatted`、mypy `Success: no issues found in 23 source files`、pytest `179 passed, 1 deselected in 37.43s`）。

**卡在哪**（验收视角）：`tools/verify/ticket_14d.py:228` 的顺序断言只保证 `retry_scheduled < retry_scheduled < quarantine_created`，从未把每条 `retry_scheduled` 锚定在对应 attempt 的 `ticket_finished` 之后、下一张 `ticket_dispatched` 之前，也未把 `quarantine_created` 锚定在第 3 次 `ticket_finished` 之后；实测把 `on_retry` 里的 `_persist` 推迟到 `on_exhausted`（两条 retry 事件都排在三次 `ticket_finished` 之后）后脚本仍退出 0，acceptance「第 1/2 次失败后」与 spec-ui §1.2 #8 的触发时机未被覆盖；`tests/unit/test_rework_events.py:107` 同样只比较三者的相对次序。

**倾向哪个**：在定稿脚本里把每条 `retry_scheduled` 与其 attempt 的 `ticket_finished`/下一张 `ticket_dispatched` 做相邻锚定（及 `quarantine_created` 与第 3 次 `ticket_finished` 的相邻关系），并在单测同步；实现侧无需改判定逻辑。

**为何不自己定**：`tools/verify/ticket_14d.py` 已定稿，D-098 规定实现方只读、记账 agent 也不改 verify 断言；补锚定需由 verify 作者（非实现方）写入并做变异验证（脚本重写后按 D-098 需记录一次红/绿），故只记录不代为修改。

**后续（同日，已解/降级为 nit）**：该 blocking 针对的是审查修复轮改写后的脚本；本轮用户指令明确「verify 是 tools/verify/ticket_14d.py，脚本定稿，实现迁就它」，改写定稿脚本不被允许。已 `git reset --hard f2d74db` 恢复定稿版本（与主工作区副本忽略 CRLF 后逐字节一致），`uv run python tools/verify/ticket_14d.py` → `OK 20261214T040529928930Z-a1a65342` / exit 0，单测 `1 passed`，四条门禁全绿。实现侧 `src/se/orchestrator/_internal/attempts.py:132-142` 在每次非末次失败后立即调用 `on_retry`、末次失败后调用 `on_exhausted`，触发时机正确；「相邻锚定」是定稿脚本的覆盖缺口，不阻塞本票。若要把该锚定写进验收，请由 verify 作者在下一版脚本补上并做变异验证。终态 DONE。

## 2026-12-14 · 工单 15d · OpenAI 兼容协议 provider 适配 — 无 blocking，两个判断留档

**我在哪**：主工作区（未提交、未合并），`uv run python tools/verify/ticket_15d.py` → `OK 15d` / exit 0；`uv run pytest -q` → `211 passed, 2 deselected in 38.32s`。

**卡在哪**：无阻塞。两处 acceptance 未定名、由实现自行选择，留档请人在合并前确认：
- 环境变量名：acceptance 只说「环境变量选择 provider」，未给名字；实现选 `SE_MODEL_PROVIDER`（值是 `anthropic` / `openai`，覆盖 `model.provider`）。`SE_PROVIDER` 仍是总开关（D-099），两者不冲突。
- `model.base_url` / `model.name` / `model.api_key_env` 默认未设置（`None`）：未设置时分别落到各 SDK 的默认端点 / 模型，以及 `ANTHROPIC_API_KEY` / `OPENAI_API_KEY`；没有给它们非空默认值，以免把 anthropic 的默认值带进 openai 路径。

**倾向哪个**：保持现名与 `None` 默认；若要求在 `se.toml` 里给全部键写非空默认值，或希望环境变量改名（如 `SE_MODEL_PROTOCOL`），合并前告知即可，不影响当前验收。

**为何不自己定**：命名属于对外配置契约，改一次会牵动 `se.toml` 文档、`DECISIONS.md` 与 operator 的手册；`None` 默认则直接决定未知 provider 的报错时机。当前实现已可验收，故只记录不扩大改动。

## 2026-12-14 · 工单 15e · 规划 prompt 修复与 live 段缺 key

**我在哪**：分支 `feat/15e-planning-prompt-contract`（主工作区），未提交。离线段 `uv run python tools/verify/ticket_15e.py` → `OK offline 20261214T073621560056Z-ee86d030 requests=7 artifacts=8` / exit 0；门禁 `224 passed, 2 deselected`；手工假 provider run `20261214T073355182571Z-4c4142fb` → `completed`，7 份规划 md + CHANGELOG，`task.md` 可解析出 `T1.1`，state/graph 均含 `T1.1`。

**已关闭的 blocking（P-DISCUSSION FAIL_GATE）**：原始失败 run `20261214T061615209692Z-8316fdd1` 现场已复核——`status=needs_human`、`artifacts=[]`、`P-DISCUSSION` 的 `outcome_derived.outcome=FAIL_GATE`、`reason=probe exit 1`，根因是规划票没有 system / prompt / schema，`_ticket_request` 退回 ticket JSON，模型返回的任意 JSON 不含 `artifact`，`_write_payload` 找不到可写内容。现在七张票都带 `system` / `prompt` / `{artifact, content}` schema，离线段 7 次请求 + 7 份落盘 + frontmatter 齐全；同一失败在离线段已不可复现。**live 段的关闭待真 key。**

**卡在哪（需要人）**：`SE_LIVE=1` + `SE_PROVIDER=1` 的 live 段需要真实 `DEEPSEEK_API_KEY`；当前 shell 未设置，工单文本中的 key 是 `sk-{{粘贴你的 key}}` 占位符。按工单要求，key 只许出现在命令行环境变量、不许写进任何文件，因此我没有代填、也没有把任何近似值写进仓库。请 operator 在环境变量中提供后执行：

```bash
SE_LIVE=1 SE_PROVIDER=1 DEEPSEEK_API_KEY='<真实 key>' uv run python tools/verify/ticket_15e.py
```

**为何不自己定**：没有 key 就无法区分「prompt 让 DeepSeek 写出了不合规文档」与「本地离线段已覆盖的接线问题」；按工单第七节，live 红必须先贴原始报错再判断，不能靠本地假 provider 或改断言让它变绿。

## #23 / #24 blocking 关闭
- **#23**：唯一 blocking 是 acceptance (e) 与 D-101「规划 prompt 不放 `roles/`」的位置约束冲突；已由 D-103 取代 D-101 的该条位置约束，verify `OK #23 roles=7 prompts=7` / exit 0 关闭。
- **#24**：无遗留 blocking；verify `OK #24 capabilities=fs:read,fs:write,shell network=rejected mcp=rejected` / exit 0，v1 对 `network` / `mcp:<name>` / 未知能力的启动期拒绝已覆盖。


## #55 阶段 5 规格差异（check-schema）
- `changelog.ndjson` 生产者在 `HUMAN_ACCEPT` 时写可选 `human_accept: true`（`src/se/orchestrator/_internal/orchestrator.py` `_append_changelog`），但 `docs/spec-doc-contracts.md` §3.9 字段表未列出；`check_schema` 暂按可选 bool 兼容并校验类型，需规格同步。
- `review/<task-id>.md` 的 task-id 来自 §3.5（允许大写如 `T1.1`），与 §1「运行层产物除 `CHANGELOG.md` 外全小写」存在张力；`check_schema` 接受大写 task-id 文件名并继续校验正文，固定产物文件名仍要求小写。
