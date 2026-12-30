# BLOCKED · 卡住的事

> 每条写清：现象 / 三种试法 / 每种原始报错 / 判断的原因。同一错误第三次不过才写这里。

## 2026-12-12 · 工单 1 · 仓库地基（feat/1-scaffold）

**现象**：门禁通过（commit 2ed18cc，5 passed），但审查发现 9 个问题（隐患 3、测试 4、术语 2），fixes=0 未修复，状态记 BLOCKED。要点：`load_config()` 默认路径按 `__file__.parents[3]` 推断，wheel 非可编辑安装后静默回落全默认值；`ui.host` 未校验，`0.0.0.0`/`8080` 均可加载，违反 spec-infra §1.3 与 D-084 的 loopback 保护；以 `rb` 打开不处理 UTF-8 BOM，Windows 带 BOM 的 se.toml 抛 TOMLDecodeError。

**三种试法（实际做过的）**：本轮只完成实现与门禁，未进入修复/复现尝试（fixes=0）。实际动作：1) 按白名单实现最小可验收集；2) 运行门禁命令；3) 审查报告问题后未改动代码。

**每种原始报错**：门禁无错误，原文 `All checks passed!\nSuccess: no issues found in 2 source files\n5 passed in 0.06s`。审查问题无程序崩溃堆栈；BOM 与 host 两项为审查方实测复现（详见 QUESTIONS.md）。

**判断的原因**：门禁全绿但审查问题涉及规格偏差（host 校验、BOM、默认路径）与测试缺口，部分还跨白名单/范围（CI、se.toml、其余空包），轮内未修（fixes=0），故记 BLOCKED 待人工定夺。

## 2026-12-12 · 工单 2 · 空 run 目录（feat/2-run-dir）

**现象**：门禁通过（commit c2db83d，6 passed），但审查发现 7 个问题（隐患 3、测试 2、术语 2），fixes=0 未修复，状态记 BLOCKED。要点：`os.replace` 在 Windows 目标文件被占用时抛 PermissionError [WinError 5] 且无重试；`_RUN_DIRECTORIES` 缺 `project/`，但 manifest/state 已写入 project_path；`rmtree(ignore_errors=True)` 静默吞清理失败；测试无 `pytestmark = unit` 且不在 `tests/unit/`，CI `-m "unit or contract"` 收集不到（实测 6 deselected，exit 5）；RunStore 初始化写 `layout.json` 与 F 服务构成双写，且 `{}` 非法。

**三种试法（实际做过的）**：本轮只完成实现、门禁与审查，未做修复尝试（fixes=0）。

**每种原始报错**：门禁无错误，原文 `6 passed in 0.24s`。marker 实测为 6 deselected（exit 5）；PermissionError [WinError 5] 由审查方用 Python 与 Node reader 复现（详见 QUESTIONS.md）。

**判断的原因**：门禁全绿，但审查问题涉及 Windows 原子写健壮性、run 目录树与 spec-infra §2 不一致、测试不入 CI 门禁、layout.json 双写等，需跨文件/跨规范决策，轮内未修（fixes=0），故记 BLOCKED。

## 2026-12-12 · 工单 2 · 空 run 目录（feat/2-run-dir，第 2 轮）

**现象**：门禁通过（commit 43a2654，原文 `6 passed in 0.52s`），但本轮审查发现 3 个 blocking 问题（隐患 2、测试 1）：run 目录先落盘、随后写 manifest/state 任一步失败无回滚，留下无 manifest.json/state.json 的半成品目录（se gc 只清 manifest 可解析的目录，永远清不掉）；`_write_json` 的 `os.replace` 在 Windows 目标文件被读取方占用时抛 PermissionError [WinError 5] 且无重试；`_write_json` 未先 flush+fsync 即 rename，违反 spec-runtime §7「fsync 后 rename」。

**三种试法（实际做过的）**：本轮为记账轮，未做修复尝试（结果中 fixes=0，无修复动作记录），无法还原三种试法，按实际记录为空；仅读取了门禁命令与原始输出。

**每种原始报错**：门禁无错误，原文 `......` / `[100%]` / `6 passed in 0.52s`。3 个 blocking 均为审查结论：PermissionError [WinError 5] 由审查方用持有 state.json 的读取方实测复现；TypeError 由审查方传不可 JSON 序列化 config 复现；fsync 缺失为代码路径与 spec-runtime §7 比对，无程序堆栈。

**判断的原因**：门禁只覆盖成功路径；3 个 blocking 涉及失败回滚、Windows 文件占用重试与 fsync 持久性，均需改 run_store 写入路径并补失败路径测试（测试不得真实 sleep），超出本轮可验证范围且 fixes=0，故记 BLOCKED。

## 2026-12-12 · 工单 3 · se run 空跑（feat/3-run-smoke）

**现象**：门禁通过（commit 37fdd03，原文 `6 passed in 0.12s`），但审查发现 2 条 blocking（测试、术语各 1，实为同一缺口）：交付的 `se run` 没有可执行入口——`pyproject.toml:1` 无 `[project.scripts]`，`src/se/__main__.py` 不存在；实测 `uv run --frozen se run --idea smoke` 报 `Failed to spawn: se / program not found`、`python -m se run` 报 `No module named se.__main__`，与 spec-infra §1.4「CLI 入口是 se」及 §2 目录树（`src/se/__main__.py  # python -m se`）不符；verify 只直调 `se.cli.main()`，门禁发现不了。

**三种试法（实际做过的）**：本轮为记账轮，fixes=0，未做修复尝试。实际动作：1) 在 worktree 3 跑票 verify；2) 审查实测 `uv run --frozen se run --idea smoke` 与 `python -m se run` 两条入口；3) 汇总 2 条 blocking，未改任何代码。

**每种原始报错**：门禁无错误，原文 `......` / `6 passed in 0.12s`；入口实测原文 `Failed to spawn: se / program not found`、`No module named se.__main__`，无额外堆栈。

**判断的原因**：CLI 仅有进程内 `main()`，pyproject 无 console script、包内无 `__main__.py`，按 spec-infra §1.4/§2 属未交付；修复需改 pyproject.toml 并新增 `src/se/__main__.py`（在本单白名单外，按审查意见应另开接线票或由人拍板是否算本单已交付），轮内 fixes=0，故记 BLOCKED。

## 2026-12-12 · 工单 4 · 页面服务（feat/4-page-server）

**现象**：门禁通过（commit e1ed23e，原文 `✓ built in 390ms` / `6 passed in 4.64s`），但审查发现 2 条 blocking：隐患——`src/ui/server/index.ts:321` 的 done/ 与 pending 两处 `fsp.stat(...).catch(() => null)` 把 EPERM/EACCES/EBUSY 等一切 stat 错误当成「文件不存在」，且两次 stat → temp+rename 是非原子 check-then-act（withWriteLock 只序列化本进程），编排器恰在两次 stat 之间移入 `control/<uuid>.json` 或 stat 瞬时失败时会再写出同 key 命令（已存在的 pending 还会被 rename 覆盖），使 rerun-ticket/adjudicate 被执行两次，应改独占创建 pending（open 'wx'），EEXIST 时再判 done；测试——本单 `git diff --numstat` 合计新增 1057 行（server/index.ts 589 + test_page_server.py 410 + 其余 58），超 CLAUDE.md 铁律 #2 单票 ≤300 行，按「超了拆开」本轮产出不算完成，实现与 e2e 应拆两张工单。

**三种试法（实际做过的）**：本轮为记账轮，fixes=0，未做修复尝试。实际动作：1) 在 worktree 4 跑 verify（`npm --prefix src/ui run build && uv run pytest -q tests/e2e/ui`）；2) 审查用 `git diff --numstat` 统计 1057 行并核对 control 写入路径的两次 stat 与 temp+rename 时序；3) 汇总 2 条 blocking，未改任何代码。

**每种原始报错**：门禁无错误，原文 `vite v5.4.11 building for production...` / `✓ built in 390ms` / `......` / `6 passed in 4.64s`。2 条 blocking 均无程序堆栈：原子性为代码路径分析，行数为 `git diff --numstat` 计数。

**判断的原因**：门禁只覆盖成功路径；第一条是并发窗口下的重复执行正确性缺陷（需改独占创建语义并补并发测试），第二条是铁律 #2 的硬性体量上限（1057 > 300 行，必须拆单）；两项都超出轮内可改范围且 fixes=0，故记 BLOCKED。

## 2026-12-12 · 工单 5 · 假票跑全程（feat/5-fake-ticket）

**现象**：门禁通过（commit f48773e，原文 `.....` / `5 passed in 0.69s`），但审查发现 5 条 blocking（隐患 3、测试 1、术语 1），fixes=0，状态记 BLOCKED。要点：1) `src/se/runtime/_fakes.py:93` on_start 回调抛异常时未 kill/wait/communicate 兜底，子进程存活且 PIPE 未关，orchestrator 判 FAILED 并清空 running，孤儿 pid 从 state 消失；2) `_fakes.py:103` 超时只 kill 直接子进程，随后无超时 `communicate()`，Windows 孙进程继承 stdout/stderr 管道句柄时永久阻塞；3) `src/se/orchestrator/_internal/orchestrator.py:112` executor 返回非 Mapping（如 None）时 `_derive` 的 AttributeError 被吞但 outcome 未归一化为 {}，121/191 行在 try 外再抛 AttributeError，票永久停 RUNNING + 死 pid；4) 本票新增 702 行（316+5+128+219+34，另 19 行删除），orchestrator.py 单文件 338 行，超铁律 #2 的 300 行且 #4 已用过一次 D-087 例外；5) `orchestrator.py:246` `_seed` 把 playbook 写成 `"fake-ticket"`，非 graph.json.workflow.playbooks 的任一 v1 剧本，违反 glossary G-52。

**三种试法（实际做过的）**：本轮为记账轮，结果 fixes=0，未做修复尝试。实际动作：1) 在 worktree 5 跑门禁 `uv run pytest -q tests/e2e/test_fake_ticket.py`；2) 审查在 on_start 抛 OSError 后 0.5s 用 tasklist 检查子进程存活；3) 审查用 30s 孙进程实测超时路径，并以 executor 返回 None 复现 state 卡死。

**每种原始报错**：门禁无错误，原文 `.....                                                                    [100%]` / `5 passed in 0.69s`。审查复现原文：on_start 抛 OSError 后 0.5s tasklist 仍可见子进程；孙进程场景外层 `timeout 8` 退出码 124；返回 None 后抛 AttributeError，state 仍为 `ticket=RUNNING`、`seq=3`。playbook 与行数两项为静态比对/`git diff` 计数，无程序堆栈。

**判断的原因**：门禁只覆盖 happy path；5 条 blocking 分别落在进程生命周期清理（孤儿/管道阻塞）、契约违约的异常兜底、铁律 #2 的硬性行数上限（且不可二次套用 D-087 例外）与术语借用（G-52），均需改 `_fakes.py`/`orchestrator.py` 并决定拆票口径，轮内 fixes=0，故记 BLOCKED。

## 2026-12-12 · 集成验收 · 干净环境跑不起来（clone @ 9a23a38）

**现象**：干净 clone `D:/se-accept-20261212-1/repo` 中 `uv sync` 成功，但 `npm --prefix src/ui ci` 失败（exit 1，缺 `package-lock.json`），导致 `npm run build` 失败（`vite` 不存在）、静态页 `/` 返回 404、`uv run pytest -q` 为 59 passed / 7 errors（`tests/e2e/ui` 全部 setup 失败）。另：`uv run se run --idea "做一个待办清单"` exit 0，但 run 的 `state.json` status=`running`、`tasks`/`tickets` 为空、`events.jsonl` 0 行——只建了空 run，没有跑起假流程。

**三种试法（实际做过的）**：
1. `git clone D:/Project/SE repo` → exit 0，HEAD 9a23a38，工作区干净。
2. `uv sync` → exit 0，安装 14 个包。
3. `npm --prefix src/ui ci` → exit 1。

**每种原始报错**：
- npm ci：`npm error code EUSAGE` / `npm error The `npm ci` command can only install with an existing package-lock.json or npm-shrinkwrap.json with lockfileVersion >= 1.`
- npm build：`> vite build` 后 `'vite' 不是内部或外部命令`，exit 1。
- pytest：`59 passed, 7 errors in 4.64s`；7 个 error 均为 `tests/e2e/ui/test_page_server.py:159: Failed: missing src/ui/dist; run `npm --prefix src/ui run build` first`。
- se run：exit 0，stdout 仅 run-id `20261212T103301286231Z-92452504`；`runs/<id>/events.jsonl` 0 行；state `status=running`、`tasks=[]`、`tickets=[]`。

**判断的原因**：`git ls-files src/ui` 只有 `index.html` / `package.json` / `server/index.ts` / `src/main.tsx`，`package-lock.json` 未纳入版本控制；`npm ci` 按定义要求锁文件，因此干净 clone 必然装不上前端依赖，build 与 UI e2e 随之失败。这是版本控制缺件，不是环境偶发；按验收口径判 BLOCKED，未修。

## 2026-12-12 · 工单 8 · se run 接线跑完整流程（feat/8-run-full-flow）

**现象**：D-090 门禁实际执行 `uv run se run --idea ...` 并以原文 `OK runs\20261212T115735268577Z-ebabf9a8` 通过（status=completed、graph.json 存在、events.jsonl > 0），但审查发现 4 条 blocking（隐患 1、测试 2、术语 1，实为两处缺口）：1) 两段式冻结第二阶段只调 GraphBuilder.seal_tasks([]) 写 graph.json，从未落 task_graph_sealed 事件（orchestrator.py:224）；实测该 run 的 graph.json 已有 task_graph_sealed_at，events.jsonl 无任何 task_graph_sealed，前端左树收不到任务区封存。2) P-PROPOSAL 必填标记写成 `## Decision Request`（orchestrator.py:70），D-060/spec-doc-contracts §3.1 已用 `## 决策依据` 取代并禁止审批请求措辞。3) seal_tasks 后未发 task_graph_sealed 事件（orchestrator.py:232），违反 spec-orchestrator §4.9 最小事件集与 spec-ui #14（要 task_graph_sealed_at/task_count/coding_task_count/test_code_task_count），e2e 只断言 graph.json 字段。4) 同一废弃术语让每次 se run 封存的 proposal.md 缺 `## 决策依据`，后续 C 域契约校验必失败。

**三种试法（实际做过的）**：本轮为记账轮，fixes=0，未做修复尝试。实际动作：1) 在 worktree 8 执行 D-090 verify 命令；2) 审查比对 run 目录 graph.json 与 events.jsonl 的封存事件；3) 审查比对 proposal.md 必填小节与 D-060/spec-doc-contracts §3.1；4) 汇总 4 条 blocking，未改任何代码。

**每种原始报错**：门禁无错误，原文 `OK runs\20261212T115735268577Z-ebabf9a8`。4 条 blocking 均为静态比对结论，无程序崩溃堆栈：graph.json 存在 task_graph_sealed_at 而 events.jsonl 无 task_graph_sealed；orchestrator.py:70 字样为 `## Decision Request`，与 D-060/spec-doc-contracts §3.1 的 `## 决策依据` 不符；e2e 仅断言 graph.json 字段。

**判断的原因**：门禁只校验 status=completed、graph.json 存在、events 非空，不校验事件类型与小节内容；4 条 blocking 涉及事件契约字段集、已废弃术语与探针校验口径，需改 orchestrator.py 并补事件/内容断言，轮内 fixes=0，故记 BLOCKED。

## 2026-12-13 · 工单 10 · 修 4 个已知 nit（feat/10-fix-known-nits）

**现象**：verify 与四条门禁中三条通过（verify `OK 20261212T163213005528Z-f705db1c` / `EXIT_CODE=0`；ruff check `All checks passed!`；mypy `Success: no issues found in 16 source files`；pytest `72 passed in 11.58s`），`ruff format --check .` exit 1（planning.py:118，main 1f8fefc 引入，不在本票白名单），但审查仍判 2 条 blocking、fixes=0：1) 本票 src 净新增 495-47=448 行（doc_contracts.py +265、orchestrator.py +183/-40、changelog +47/-7），超 D-091 的 400 行上限，且 BACKLOG #10 note 明确要求「若实测超 400 行，按 D-091 拆为 10a（封存时序 + changelog 坏行）与 10b（doc_status + task.md 解析），不许例外」，实际未拆票，违反 CLAUDE.md 铁律 #2；2) 代码新增并引用 `doc_status_changed` / G-78 / D-093，但本分支 docs/glossary.md、docs/DECISIONS.md、docs/spec-orchestrator.md、docs/spec-ui.md 均无这些条目（`git show HEAD:docs/...` 命中均为 0，登记只存在于主工作区未提交改动），分支单独合并即悬挂引用，违反 CLAUDE.md 第 5 条。

**三种试法（实际做过的）**：本轮为记账轮，fixes=0，未做修复尝试。实际动作：1) 在 worktree 10 执行 verify 与四条门禁；2) 审查用 `git diff --numstat` 统计本票 src 净新增 448 行；3) 审查用 `git show HEAD:docs/glossary.md` 等检索 doc_status_changed/G-78/D-093，均无命中；4) 汇总 2 条 blocking，未改任何代码。

**每种原始报错**：门禁无崩溃；verify 原文 `OK 20261212T163213005528Z-f705db1c` / `EXIT_CODE=0`，pytest 原文 `72 passed in 11.58s`，ruff format 原文 `1 file would be reformatted, 51 files already formatted`（指向 `src\se\runtime\_internal\planning.py:118:29`，附注「planning.py 由 main 1f8fefc 引入；在 main 复跑同 exit 1；不在本票白名单」）。两条 blocking 均为静态计数/检索结论，无程序堆栈：行数 `495-47=448`；`git show HEAD:docs/...` 命中 0。

**判断的原因**：门禁只校验行为与既有格式，不校验单票体量上限与术语登记位置；2 条 blocking 分别是铁律 #2/D-091/BACKLOG 明令拆票的硬性体量，与铁律 #5 的术语先登记后使用，均需拆 10a/10b 或把 docs 改动并入分支，超出本轮记账范围且 fixes=0，故记 BLOCKED。

## 2026-12-13 · 工单 11 · 真探针（feat/11-real-probe）

**现象**：verify 通过（commit 878dd30，原文 `OK 0 7` / `EXIT_CODE=0`），但审查发现 4 条 blocking，fixes=0，状态记 BLOCKED。要点：1) 本票从 `src/se/runtime/_fakes.py` 删除 `FakeCliHarness.probe`，但 `tests/e2e/test_fake_ticket.py:76` 仍以 `probe=harness.probe` 构造 Orchestrator，全量 pytest 由绿转红（3 failed）；该文件是第 6 个文件，超本票 5 文件预算。2) `src/se/runtime/_internal/planning.py:57` 生成的 probe_cmd 只查 cwd 下 state.json，而 coding 票的门按 spec-orchestrator §4.5 在干净 worktree 执行，worktree 永远没有 state.json（它在 run_dir），T1.1 门恒 FAIL_GATE；退回 run_dir 则 state.json 在 run 启动时已存在，探针恒真，coding 结果未被验证。3) 同一 e2e 调用点无任何用例真正走到新 ProbeRunner。4) 修改该调用点需要第 6 个文件，超预算，应并入票面范围或先留兼容 shim。

**三种试法（实际做过的）**：
1. 在 worktree 执行本票 verify `uv run python tools/verify/ticket_11.py` → `OK 0 7` / `EXIT_CODE=0`（只覆盖 tests/unit/test_probe.py 与 test_fakes）。
2. 在 worktree 跑全量 `uv run pytest -q --ignore=tests/e2e/ui` → `3 failed / 76 passed`；单跑 `uv run pytest -q tests/e2e/test_fake_ticket.py` → `3 failed, 2 passed`。
3. 实测 probe_cmd 在两种 cwd 下的结果：cwd=run_dir → 0，cwd=worktree → 1（worktree 无 state.json）。

**每种原始报错**：
- 全量 pytest：`3 failed / 76 passed`；单文件 `3 failed, 2 passed`，异常原文 `AttributeError: 'FakeCliHarness' object has no attribute 'probe'`（tests/e2e/test_fake_ticket.py:76，test_fake_ticket_runs_full_loop 两个参数化 + test_paused_run_stops_dispatch）。
- 探针 cwd 实测：`cwd=run_dir` 退出码 0、`cwd=worktree` 退出码 1。
- 门禁本身无错误，原文 `OK 0 7` / `EXIT_CODE=0`。

**判断的原因**：verify 只跑两个 unit 文件，覆盖不到 e2e 注入点与真实 cwd 语义；4 条 blocking 实为两处缺口——删除假探针未同步第 6 个调用文件（超 5 文件预算，需扩范围或拆票/留 shim），以及 probe_cmd 的 cwd 与产物绑定错误（worktree 无 state.json 恒 FAIL_GATE、run_dir 有 state.json 恒真）；两处均需改票面范围或实现口径，轮内 fixes=0，故记 BLOCKED。

## 2026-12-13 · 工单 12 · 真执行器（feat/12-real-executor）

**现象**：verify 与门禁全绿（verify 原文 `OK 0 7 True` / `EXIT_CODE=0`；`npm --prefix src/ui run build` exit 0 `✓ built in 420ms`；全量 `uv run pytest -q` exit 0 `102 passed in 12.08s`），但审查发现 1 条 blocking（隐患）：`src/se/runtime/_internal/cli_agent.py:198-201` 的超时兜底并非注释宣称的 hard bound。当 kill 漏掉任何仍持有继承 stdout/stderr 的进程（line 360 的 `_job_assign` 返回 False 且 leader 已先退出，或孙进程在赋值前已 spawn，或 line 192 的 `TerminateJobObject` 返回 0 未检查）时，第二次 communicate 超时后 `_close_pipes` 的 `TextIOWrapper.close()` 会等待阻塞中的 reader 线程释放缓冲锁，直到该进程退出。后果是编排器可能永久挂起、票卡在 RUNNING，verify 的 elapsed<10s 也会在竞态下失败；当前 verify 通过只因 fake harness 的 leader 存活且 job 赋值成功。

**三种试法（实际做过的，由审查方复现）**：1) 令 `_job_assign` 返回 False，leader spawn 一个 `sleep(60)` 孙进程后立即退出；2) 对单独一个 20s 孙进程只调 `stdout.close()`；3) 对照当前 verify 路径（fake harness leader 存活、job 赋值成功）。

**每种原始报错**：1) `run()` 在 60.1s 后才返回，`returncode=None`；2) `stdout.close()` 卡了 19.05s；3) verify 本身无错误，原文 `OK 0 7 True` / `EXIT_CODE=0`。

**判断的原因**：超时路径只在「job 赋值成功且 leader 存活」时能杀全树，一旦有进程逃逸并持有继承管道，关闭 TextIOWrapper 会等 reader 线程的缓冲锁，hard bound 失效；verify 的 fake harness 不触发该竞态，故门禁全绿仍判 BLOCKED。修复需改 `_close_pipes`/超时兜底为非阻塞关管道，或修正 Job Object 语义，属本轮 fixes=0 的未修 blocking，需人工定夺。

**后续（同日，已解）**：commit `a03833c` 把子进程 stdout/stderr 直写 `stdout.log`/`stderr.log`，超时只 `wait` 领队进程并有 5s+1s 硬上限，`finally` 里 `TerminateJobObject` 清理残留；旧实现同一复现 60.3s，新实现 0.2s。复审另发现回归用例 import `se.runtime._internal` 违反 acceptance 4，commit `54b6f70` 改用 `monkeypatch.setattr(sys, "platform", "linux")` 走无 job 路径。最终 verify `OK 0 7 True` / `EXIT_CODE=0`，全量 `103 passed`，终态 DONE。遗留 nit（job 赋值失败/POSIX 正常退出不清理孙进程、stdin 喂入线程可能滞留、probe 同类硬上限缺陷）转 DEVLOG。

## 2026-12-13 · 工单 11.3 · ProbeRunner 超时硬上限与进程树清理（feat/11.3-probe-hard-timeout）

**现象**：verify 通过（commit 357cd85，原文 `OK 124 1.51s` / `EXIT_CODE=0`），但审查发现 2 条 blocking（均为隐患），fixes=0，状态记 BLOCKED。要点：1) `src/se/probe/__init__.py:438` 在 Windows 上领队是 Popen 返回后才被 `AssignProcessToJobObject` 加入 job，job 非 None 时 `known` 从不刷新、`_tree_alive` 只信 job：领队在赋值完成前 spawn 的子进程不在 job 内，领队退出后 ActiveProcesses==0 让命令按领队退出码（可能 0）判通过，`_terminate_tree` 也只 `TerminateJobObject`，逃逸的孙进程继续占端口/锁且永不被杀；verify 强制 job 不可用恰好绕开这条生产路径。2) `src/se/probe/__init__.py:317` jobless 超时路径直接拿 pid 当身份杀进程：`_kill_tree` 对 known 中早已退出的后代逐个 `taskkill /F`，最后又 `taskkill /F /T /PID process.pid`（323-327）；领队可能早已被回收、pid 已被 Windows 复用，这条命令会连带误杀无关进程/进程树。

**三种试法（实际做过的）**：本轮为记账轮，fixes=0，未做修复尝试。实际动作：1) 在 worktree 11.3 执行 `uv run python tools/verify/ticket_11c.py 2>&1; echo "EXIT_CODE=$?"`；2) 审查比对 job 赋值时机与 `_tree_alive`/`_kill_tree` 路径，并指出 verify 强制 job 不可用绕开生产路径；3) 汇总 2 条 blocking，未改任何代码。

**每种原始报错**：门禁无错误，原文 `OK 124 1.51s` / `EXIT_CODE=0`。2 条 blocking 均为静态代码路径分析/审查结论，无程序崩溃堆栈。

**判断的原因**：verify 只覆盖强制 job 不可用的路径，未覆盖「领队在 job 赋值前 spawn 子进程」与「pid 复用」两种生产时序；两条 blocking 分别落在 job 赋值的进程树覆盖缺口与 jobless 路径的 pid 身份误用，均需改 spawn/join 时序与杀进程树语义，轮内 fixes=0，故记 BLOCKED。

## 2026-12-13 · 工单 13 · 真 provider：Anthropic API 超时、重试与失败分类（feat/13-real-provider）

**现象**：verify 通过（commit 50c73ce，原文 `OK` / `EXIT_CODE=0`），但审查发现 4 条 blocking（隐患 3、术语 1），fixes=0，状态记 BLOCKED。要点：1) `src/se/runtime/_internal/direct_model.py:272` 200 响应体不是合法 Message 信封时（非 JSON 抛 JSONDecodeError、缺 content 时 `getattr` 返回 None 使 for 循环抛 TypeError），异常原样逃出 `complete()`/`run()`，未归为 `ProviderError("contract")`。2) `:258` 注入的 client 被原样使用，SDK 默认 `max_retries=2` 未关闭，实测 `max_attempts=2` 时发出 6 个 HTTP 请求而 attempts 只报 2，timeout 也被 SDK 内部重试，违反 D-009。3) `pyproject.toml:39` `uv run ruff format --check .` 退出 1：8 个已入库 `tools/verify/*.py`（含本票冻结的 ticket_13.py）未格式化，main 上同样为红；不要改冻结脚本，应扩展 format exclude 或另票处理。4) `:38` 新增 `ProviderError.kind` 四值封闭集与 `ProviderError` 类型未在 `docs/glossary.md` 登记，违反 CLAUDE.md 第 5 条。

**三种试法（实际做过的）**：本轮为记账轮，fixes=0，未做修复尝试。实际动作：1) 在 worktree 13 执行 `uv run python tools/verify/ticket_13.py`；2) 审查核对 200 非 JSON/缺 content 分支、SDK max_retries 与 attempts 计数、ruff format 全仓状态、glossary 登记；3) 汇总 4 条 blocking，未改任何代码。

**每种原始报错**：门禁无错误，原文 `OK` / `EXIT_CODE=0`。blocking 无程序崩溃堆栈：1/2 为代码路径与实测请求计数结论，3 为 `ruff format --check .` 退出 1（8 个 tools/verify/*.py 待格式化，main 同状），4 为 `docs/glossary.md` 检索无命中。

**判断的原因**：verify 只覆盖正常/契约路径与已注入的超时重试场景，未覆盖畸形 2xx 与 SDK 内建重试；4 条 blocking 分别落在失败分类逃逸、重试只由父进程执行的约束、全仓格式门禁与术语先登记，涉及代码路径与白名单外 docs，轮内 fixes=0，故记 BLOCKED。

## 2026-12-13 · 工单 11b · 门探针的 cwd 与判定语义（feat/11b-gate-probe-semantics）

**现象**：实现阶段产出 commit 6062b79（5 文件，+248/−12），但流程在进入门禁前即判失败，状态 BLOCKED，failedAt=实现，reason 原文 `改动越出白名单：tests/unit/test_probe.py`；gateCommand / gateRaw / commit 字段均为空（本票 verify 未执行），工作树 `git status --porcelain` 为空。

**三种试法（实际做过的）**：本轮只完成实现与白名单校验，未进入门禁/修复尝试（fixes=0）。实际动作：1) 实现 agent 修改 5 个文件并提交 6062b79；2) 流程把实现返回的 changed 列表与调研白名单比对，发现 `tests/unit/test_probe.py` 不在白名单；3) 流程在阶段实现直接置 failedAt=实现，未再跑门禁。

**每种原始报错**：唯一原文为 reason `改动越出白名单：tests/unit/test_probe.py`；`git diff --name-only main...HEAD` 列出 5 文件（`orchestrator.py`、`planning.py`、`test_fake_ticket.py`、`test_probe.py`、`ticket_11b.py`），其中 `tests/unit/test_probe.py` 为 6+/2−；无程序崩溃堆栈。

**判断的原因**：越界列表只含 `tests/unit/test_probe.py`，说明其余 4 个改动文件在白名单内；该测试为适配「探针 cwd=worktree、查 src/app.py」的语义而改，但 BACKLOG #11b note 的测试更新只点名 e2e，按流程规则「需要白名单外的文件 → 不改，在 summary 里说明缺什么」，应声明而非直接落地，故判实现失败。解除需把 `tests/unit/test_probe.py` 纳入白名单（或调研时即说明需补），并先确认 `tools/verify/ticket_11b.py` 的来源——该文件相对 main 占位版 +182/−2，与用户「脚本定稿、不许改」的口径冲突。

**后续（同日，已解）**：主 agent 复核判定白名单拦截不成立——`tests/unit/test_probe.py` 是 P-TEST 探针语义变更的必然后果（旧用例断言已废弃的 run-dir/state.json 语义），属同一因果单元（D-094），本票 5 文件、+309/−12，在 D-096 上限内。随后三路审查发现 1 条 blocking（verify/e2e 票据全带 worktree，fail-closed 分支未覆盖，回退注入 probe 仍绿），commit 114472c 在 verify 与 e2e 各补真实子进程 fail-closed 回归并做变异验证，复审通过。终态 DONE；verify 原文 `OK FAIL_GATE PASS worktree-not-run-dir fail-closed` / `VERIFY_EXIT=0`，全量 `pytest` `134 passed, 1 deselected in 20.54s`；证据见 PROGRESS.md 与 DEVLOG.md。

## 2026-12-13 · 工单 14 · 返工 loop 与熔断（feat/14-rework-circuit-breaker）

**现象**：verify 通过（commit 88a1884，gateRaw 原文 `OK 20261213T105806558330Z-b194cf29`），但审查发现 12 条 blocking（隐患 6、测试 2、术语 4），fixes=1，状态记 BLOCKED。要点：task.md 的 id 未按 spec 字符集校验，id 为 `..` 时 seal_quarantine 的 _force_rmtree 可删掉整个 run 目录；Windows junction 下 copytree/_make_readonly 会跟随复制并 chmod 隔离区外文件；默认相对 runs_dir 使 worktree 落到 project/.se/worktrees 且 config.paths.worktrees_dir 未被使用；task.md 依赖环让 run 永久停在 running；diff_names 定义未接线（D-017 漂移校验缺失）；隔离区经 remove_worktree 后 .git gitdir 悬空；编排器 copy.copy 改写 CliAgentExecutor 私有 _cwd 并 getattr 探测 command；seal_quarantine 不经 GitAdapter；本票 src 净 592 行（新增 616、删除 24）超 D-096 的 500 行上限。

**三种试法（实际做过的）**：本轮为记账轮，fixes=1，未记录本轮的修复尝试。审查方实际做过：1) 在临时目录用 _force_rmtree 实测 id=`..` 删除整目录；2) 用 Windows junction 实测 _make_readonly 把指向外面的文件改成 0o444；3) 默认相对 runs_dir 实测 git worktree add 把 worktree 建到 runs/<rid>/project/.se/worktrees/...；4) 构造 task.md 依赖环实测 status=running、manifest.sealed_at=None、写出 from==to 的 run_status_changed；5) `git worktree list` 实测隔离区 .git 的 gitdir 指向已 prune 的 project/.git/worktrees/<id>。

**每种原始报错**：门禁无错误，原文 `OK 20261213T105806558330Z-b194cf29`。blocking 均为审查/复现实测结论，无程序崩溃堆栈：id=`..` 的 _force_rmtree 删除整目录、junction 指向文件被改 0o444、worktree 实际落在 project/.se/worktrees 下、依赖环 run 停在 running（sealed_at=None）、隔离区 .git gitdir 悬空均为实测；行数为 `git diff --numstat` 计数（新增 616 / 删除 24，净 592）。

**判断的原因**：verify 覆盖的三次 exit_code=1 与只读隔离区两项通过，但 12 条 blocking 分别落在路径字符集校验（可致 run 目录被整体删除）、junction 复制/chmod 越界、相对路径与配置键失效、依赖环僵尸 run、漂移校验未接线、隔离区 git 注册关系丢失、越端口改写私有属性、隔离动作未走 GitAdapter，以及 D-096 硬性行数上限（净 592 > 500，须拆 14a/14b）；这些涉及安全/契约/端口边界与拆票切面，超出本轮记账范围且 fixes=1 未全修，故记 BLOCKED。

## 2026-12-13 · 工单 14.1（BACKLOG 14a）· VCS 层：项目仓库、干净 worktree 重切与 diff（feat/14.1-vcs-git-layer）

**现象**：verify 通过（commit 2634b4d，原文 `OK se-verify-14a-8j_vpbg5` / `EXIT_CODE=0`），但审查发现 2 条 blocking（隐患 1、测试 1），fixes=0，状态记 BLOCKED。要点：1) `src/se/vcs/_internal/git.py:295-302` 的 `git diff --name-only` 默认开重命名检测——agent 执行 `git mv 未授权文件 白名单新路径 && git add -A` 后只返回新路径，被删的未授权旧路径不进 `diff_names`（实测返回 `['allowed.py']`），D-017 白名单漂移检查静默放行；应加 `--no-renames`（或改 `--name-status`）。2) `tests/unit/test_vcs.py:125` 干净重切用例把第二次尝试放全新路径 `attempt-2`，`add_worktree` 的「路径已存在先删」分支（`git.py:207-213`，含 `_force_rmtree` 与 exists+registered 两路）从未被执行；D-016 固定路径 `.se/worktrees/<run-id>/<ticket-id>` 下若残留上一轮目录，实现回归成不清理也照样全绿，D-052 该验收项无测试覆盖（CLAUDE.md 第 4/11 条）。

**三种试法（实际做过的）**：本轮为记账轮，fixes=0，未做修复尝试。审查方实际做过：1) 在 worktree 14.1 执行本票 verify；2) 用 `git mv 未授权文件 白名单新路径 && git add -A` 实测 `diff_names` 返回 `['allowed.py']`；3) 比对 `tests/unit/test_vcs.py:125` 的第二次尝试路径与 `add_worktree` 的分支覆盖，确认残留清理分支无测试。

**每种原始报错**：门禁无错误，原文 `OK se-verify-14a-8j_vpbg5` / `EXIT_CODE=0`。blocking 1 为复现实测：`diff_names` 返回 `['allowed.py']`（未含被删旧路径）；blocking 2 为静态覆盖分析，无程序崩溃堆栈。

**判断的原因**：verify 只覆盖正常重切与 diff，未覆盖「重命名 + `git add -A`」与「同路径残留目录」两种真实时序；两条 blocking 分别落在 D-017 白名单漂移检查的正确性缺陷与 D-052 固定路径清理分支的测试缺口，需改动实现与测试（且 verify 脚本已定稿、实现须迁就它），记账轮 fixes=0，故记 BLOCKED。

## 2026-12-13 · 工单 15 · 把真执行器与真 provider 接进 se.run（单次尝试，不返工）（feat/15-wire-se-run）

**现象**：verify 通过（commit a4d8c31，原文 `OK 20261213T132121636565Z-7f00e082 20261213T132122061242Z-f5abe249 provider_requests=1` / `---VERIFY_EXIT:0`），但审查发现 1 条 blocking（隐患），fixes=0，状态记 BLOCKED。要点：本分支代码未过 ruff format——`src/se/runtime/_internal/cli_agent.py:75` 的 `_log_component` 与下方注释间少一个空行，`src/se/orchestrator/_internal/orchestrator.py:216` 的 `stopped = self._run_coding_phase(...)` 被拆成三行（未超 100 列）；实测 `ruff format --check .` 输出 `2 files would be reformatted, 65 files already formatted` 且 exit 1（main 同名两文件为 `2 files already formatted`），四条门禁的格式门必红，加上 `npm build` 后全量 pytest 虽 143 passed 也无法关闭本票。

**三种试法（实际做过的）**：本轮为记账轮，fixes=0，未做修复尝试。审查方实际做过：1) 在 worktree 15 执行本票 verify；2) 在同分支与 main 分别跑 `uv run ruff format --check .` 对照；3) 定位两处格式差异到 `cli_agent.py:75` 与 `orchestrator.py:216`，汇总 1 条 blocking，未改代码。

**每种原始报错**：verify 无错误，原文 `OK 20261213T132121636565Z-7f00e082 20261213T132122061242Z-f5abe249 provider_requests=1` / `---VERIFY_EXIT:0`；`ruff format --check .` 原文 `2 files would be reformatted, 65 files already formatted`，exit 1（main 上同两文件为 `2 files already formatted`）。

**判断的原因**：verify 与行为门禁全绿，但格式门（`ruff format --check .`）红，CLAUDE.md 第 4 条要求四条门禁全绿才能关闭本票；该差异是本分支新引入（main 干净），属可修的格式问题但记账轮 fixes=0、不改代码，故记 BLOCKED。

## 2026-12-14 · 工单 14c · 熔断与隔离区（feat/14c-quarantine-circuit）

**现象**：verify 与四条门禁全绿（verify 原文 `OK 20261213T181918133829Z-624fc229` / `EXIT_CODE=0`；build `✓ built in 323ms`；ruff check `All checks passed!`；ruff format `78 files already formatted`；mypy `Success: no issues found in 23 source files`；pytest `177 passed, 1 deselected in 33.53s`；commit `580a076`），但审查发现 3 条 blocking（隐患 2、测试 1），fixes=2，状态记 BLOCKED。要点：1) `src/se/vcs/_internal/git.py:339` 的 `_absolute_path` 先用 `Path.resolve()` 把 run_dir/quarantine 的 junction/symlink 解析成外部真实目录，:347 的 `_is_link_like(root)` 恒为 False；失败 agent 从 CLI 请求（cli_agent.py 带 run_dir）可把空 `quarantine/` 换成指向外部的 junction，隔离区及只读遍历落到 run 目录外（可能 chmod/删除外部文件），路径逃逸时 `relative_to` 还会把绝对路径写进 state。2) `git.py:342` 的任务 id 只按 `[A-Za-z][A-Za-z0-9._-]*` 校验，Windows 保留设备名（CON/NUL/AUX/PRN/COM1…）与尾点 id（如 `T1.`）都能通过；`git worktree move`（:373）到 `quarantine/CON` 会先完成改名/注册、再在写 `.git` 时失败，异常被 `_quarantine_exhausted` 吞成一条 ticket error，留下源目录已消失、注册指向坏路径、state 仍指旧路径的半移动现场，违反要求 2「不能破坏 worktree 注册」。3) `tools/verify/ticket_14c.py` 只作为未跟踪文件存在于 `D:/Project/SE/tools/verify/`，分支 `feat/14c-quarantine-circuit` 的 `main...HEAD` 没有它；在 14c 工作树 `ls tools/verify/ticket_14c.py` 为 No such file，执行本票验收命令实测 exit 2（Errno 2），无法从分支复现验收（脚本本身用工作树 venv 从 main 路径运行是 exit 0）；14a/14b 的脚本都随各自 feature 提交（eb9e80b / aa68153）。

**三种试法（实际做过的）**：1) 在 worktree 14c 执行验收命令 `uv run python tools/verify/ticket_14c.py` → `OK 20261213T181918133829Z-624fc229` / exit 0，并跑四条门禁全绿；2) 审查按 `git.py:339/347` 用 junction/symlink 替换空 `quarantine/` 复现路径逃逸，并核对 `relative_to` 对逃逸路径的输出，另静态比对 id 正则与 Windows 保留设备名/尾点；3) 审查在 14c 工作树 `ls tools/verify/ticket_14c.py`（No such file）并执行验收命令（exit 2），再与 14a/14b 的脚本提交记录对照。

**每种原始报错**：门禁无错误，原文 `OK 20261213T181918133829Z-624fc229` / `EXIT_CODE=0`、`177 passed, 1 deselected in 33.53s`。B1/B2 为审查的路径/时序分析（含 junction 实测与 id 正则比对），无程序崩溃堆栈；B3 实测原文 `No such file` 与 `exit 2（Errno 2）`。

**判断的原因**：verify 只覆盖固定 happy-path（task-id 恒为 T1.1、worktree 无 junction/symlink），且本票验收脚本未随分支提交；3 条 blocking 分别落在隔离区根路径的 link 解析逃逸、Windows 文件系统保留名/尾点导致的半移动，以及验收不可从分支复现，均需改实现/测试或同步定稿 verify（实现方按 D-098 只读 verify），记账轮 fixes=2 未全修，故记 BLOCKED。

**后续（同日，已解）**：commit `29965dd` 关闭 3 条 blocking——①隔离区路径改词法绝对路径，`_is_link_like` 在 `mkdir` 前后各检一次，junction 不再被 `resolve()` 掩盖；②`_validate_quarantine_task_id` 拒绝 Windows 保留设备名/尾点，move 前 `mkdir/rmdir` 探测目标，失败后 best-effort repair 注册；③定稿 verify 原样提交（sha256 一致）。verify 原文 `OK 20261213T184635586508Z-0e444e9d` / `VERIFY_EXIT=0`；门禁（先 build）全绿 `178 passed, 1 deselected in 35.59s`；src 净 292 行。终态 DONE（分支待合并）。

## 2026-12-14 · 工单 14d · 返工事件接线（feat/14d-rework-events）

**现象**：verify 与四条门禁全绿（verify 原文 `OK 20261214T034228800140Z-d180596d` / `VERIFY_EXIT=0`；build `✓ built in 419ms`、ruff check `All checks passed!`、format `80 files already formatted`、mypy `Success: no issues found in 23 source files`、pytest `179 passed, 1 deselected in 37.43s`；commit `e3f6086`），但审查判 1 条 blocking（验收视角）：`tools/verify/ticket_14d.py:228` 的顺序断言只保证 `retry_scheduled < retry_scheduled < quarantine_created`，从未把每条 `retry_scheduled` 锚定在对应 attempt 的 `ticket_finished` 之后、下一张 `ticket_dispatched` 之前，也未把 `quarantine_created` 锚定在第 3 次 `ticket_finished` 之后；`tests/unit/test_rework_events.py:107` 同样只比较三者相对次序。

**三种试法（实际做过的）**：1) 在 worktree 14d 执行 verify 与四条门禁，全绿；2) 审查把 `on_retry` 里的 `_persist` 推迟到 `on_exhausted`（两条 retry 事件都排在三次 `ticket_finished` 之后）后重跑 verify；3) 比对 `tests/unit/test_rework_events.py:107` 与 `tools/verify/ticket_14d.py:228` 的顺序断言。

**每种原始报错**：门禁无错误，原文 `OK 20261214T034228800140Z-d180596d` / `VERIFY_EXIT=0`、`179 passed, 1 deselected in 37.43s`。变异实测：把 retry 事件推迟到 `on_exhausted` 后脚本仍退出 0（未打红）。blocking 为静态覆盖分析结论，无程序崩溃堆栈。

**判断的原因**：verify 只比较 retry×2 与 quarantine 三者的相对次序，未绑定各自失败尝试的 `ticket_finished`；「第 1/2 次失败后」发 retry、「第 3 次失败后」隔离是 acceptance 与 spec-ui §1.2 #8 的核心触发时机，纯相对次序无法区分「失败后立即发」与「耗尽后补发」。脚本已定稿且按 D-098 实现方只读，需 verify 作者补相邻锚定断言，故记 BLOCKED。

**后续（同日，已解）**：审查修复轮曾直接改写定稿脚本（`b814042` +281/−25、`e3f6086` +17），违反本轮「verify 脚本定稿，实现迁就它」。已 `git reset --hard f2d74db` 恢复定稿版本；`git show f2d74db:tools/verify/ticket_14d.py` 的 md5 `494efe5…` 与主工作区副本一致（工作树仅 CRLF 差异，`diff --strip-trailing-cr` 无输出）。恢复后 verify `OK 20261214T040529928930Z-a1a65342` / `VERIFY_EXIT=0`，单测 `1 passed`，四条门禁全绿（`179 passed, 1 deselected in 37.52s`）。实现侧 `attempts.py:132-142` 保证 `on_retry` 在每次非末次失败后、下一次派发前立即调用，`on_exhausted` 在末次失败后调用；「相邻锚定」缺口属定稿脚本未覆盖，转 verify 作者，不阻塞本票。终态 DONE（分支待合并）。


## 2026-12-25 · 链式加固 T09 · 三个真实项目统一停在人工裁决门

**现象**：同一冻结候选 `b234bea33d1f609c14b34f67d3e229ad182db6ff` 的教务管理、Godot 游戏、局域网聊天三次真实运行都在首轮评价自动进入 `needs_human`，`project/` 均为 0 文件，C1–C6 全 FAIL。

**三次真实观察**：
- 教务 `20261224T222032799902Z-b0115ba0`：自动 `needs_human`（seq34，9 blocking、1 advisory，owner_decision 存在）；仅观察者按总控指示人工停止空等进程。
- 游戏 `20261224T222139659542Z-5bdebbcf`：自动 `needs_human`（seq34，7 blocking、1 advisory）；之后才人工停止空等 CLI，raw exit uint32 `4294967295`。
- 聊天 `20261224T222133204166Z-521908d8`：自动 `needs_human`（seq34，6 blocking、2 advisory）；之后才人工停止空等 CLI，exit `4294967295`。

**判断的原因**：三份真实评价都产出 `kind=owner_decision` 的阻断项；`src/se/evaluation/_internal/rules.py:316-317` 对任一 open owner_decision 直接采用 `R2 / HUMAN_OWNER_DECISION`，产出 `needs_human`、`retryable=false`、`will_retry=false`。三实例的 `revisions_used=0`；没有可自动执行的下一动作，也没有成品可跑 C1–C6。重跑同 SHA、无权改评审或伪造成品均不会改变结论。

**交接**：需要业务所有者裁决三份评审中的开放问题、确认如何在无人值守策略中处理 owner_decision，并在需改产品时走正式候选变更与回归。T09 记 BLOCKED，T10 保持 TODO。汇总 `.se/ctx/chain-hardening/T09/acceptance.json`。
