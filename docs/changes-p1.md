状态：已完成 ｜ 校准基线：97cca01

> **历史流水，不作为行动依据。**

# P1 批次改动记录（AM-Workflow 补强 v1）

- 批次：P1（P1-1 工作区 git 化+产物落地 / P1-2 release 阶段 / P1-3 AC→断言映射 / P1-4 成本看板）
- 前置：P0 批次全绿（见 `docs/changes-p0.md`）
- 批次收尾状态：全量 `1309 passed in 408.29s`，本批次 0 failed

---

## P1-1 工作区 git 化 + 产物落地

**【任务】** `expand_exec` 前 `git init -b main` + 首提交；每 dev 节点完成 commit；run 记录与 manifest 写分支 `orchestrator/<run_id>` + sha；`POST /runs/{id}/export` 或 `backend/scripts/export_run.py` 产 `runs/<id>/export.bundle`；不污染用户全局 git 身份。

**【改动】**
- 新增 `backend/app/engine/workspace_git.py`：`_git`(:34) 统一注入 `-c user.name=am-workflow -c user.email=am@local`；`ensure_repo`(:95)（`git init -b main` + 首提交 `chore: 初始化工作区`）、`commit_node`(:112)、`branch_for_run`(:126)、`ensure_run_branch`(:137)（`orchestrator/<run_id>`）、`export_bundle`(:159)、`record_run_git`(:172)。
- 新增 `backend/scripts/export_run.py`：`export_run.py <run_id> [--out PATH]`，默认写到 `runs/<run_id>/export.bundle`。
- `backend/app/engine/runners/dev.py:55-57` 进入节点前建仓/切分支/记录；`:107` 结束 `commit_node`，返回体带 `git_branch` / `git_sha`。

**【为什么】** 产物落在临时目录、没有版本历史，用户拿到的是一个「不知道怎么回滚、也没法对着某次运行复现」的文件夹。`git bundle` 是单文件、可 `git clone` 的自包含导出，比打包整个 `.git` 更适合交付。

**【验收命令】**
```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests/test_workspace_git.py -q -p no:cacheprovider
$env:AM_RUNS_DIR='<你的 runs 目录>'
..\.venv\Scripts\python.exe scripts\export_run.py 81cb0ff91dff
```

**【验收输出】**
- 测试：13 passed。
- 导出实测：
```
bundle: ...\runs\81cb0ff91dff\export.bundle
大小: 3719 字节
```

**【真实运行证据】** run `81cb0ff91dff` 工作区：
```
$ git log --oneline
f13f84e node:dev_T2 attempt:1
837d176 chore: 初始化工作区
$ git branch --show-current
orchestrator/81cb0ff91dff
```

**【回归】** 全量 `1309 passed`。

**【越界检查】** 只对 `<runs>/<run_id>/workspace` 执行 git 命令；仓库自身零 git 写操作（`git status` 与基线对比无新增分支/commit）。

---

## P1-2 release 阶段（package 节点）

**【任务】** 新增 `package` 节点（verify 之后、delivery 之前），产 `dist/<name>-v<version>.zip`（排除 `.git`/`__pycache__`/`node_modules`/`runs/`）、`dist/SHA256SUMS`、`git tag v<version>`（消息含 run_id）、`dist/RELEASE.md`；写入 `delivery_manifest.release={zip,sha256,tag,size}`；缺依赖必须 failed 不得 warn 跳过。

**【改动】**
- 新增 `backend/app/engine/release.py`：`_release_target`(:252) / `_create_zip`(:262) / `_ensure_tag`(:306) / `_release_md`(:330) / `run_package`(:360) / `build_manifest`(:201)。
- 命名规则修正（本轮）：新增 `_GENERIC_DIR_NAMES = {"workspace","app-workspace","repo","project"}` 与 `_project_name(workspace)`（先读 `pyproject.toml` 的 `[project].name`，再读 `package.json` 的 `name`），`_release_target` 优先级改为：显式 `config.release.name` → 项目元数据 → 非通用目录名 → `app`。
- 新增模板 `templates/sdlc_workflow_release.json`（key `sdlc_v1_release`，20 节点，新 phase `release`）：`verify` → `package`（`{"mode":"release_package","release":{"version":"0.1.0"}}`）→ `acceptance_map` / `build_android`；`delivery` deps=[package]；`gate_accept` deps=[package, acceptance_map, build_android, delivery]。
- `backend/app/engine/templates.py:15` 登记 `sdlc_v1_release`（原 `sdlc_v1` 与 `group_meeting` 未动，仍 17 节点）。

**【为什么】** 「有代码」和「有发布包」是两件事：没有 zip、校验和、tag、RELEASE.md，用户无法证明自己拿到的东西没被动过。命名用运行目录名会得到 `workspace-v0.1.0.zip`（工作区目录就叫 workspace），所以改成读项目元数据，读不到退 `app`。

**【验收命令】**
```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests/test_release_package.py tests/test_release_template.py -q -p no:cacheprovider
```

**【验收输出】** 15 passed（10 + 5，含本轮新增 `test_default_name_follows_project_metadata` / `test_default_name_without_metadata_is_app` 两例）。

**【真实运行证据】** run `81cb0ff91dff`：
```
workspace\dist\
  app-v0.1.0.zip   2053
  RELEASE.md       1050
  SHA256SUMS         82

SHA256SUMS:
86b1cbfd28527f87c8cf019491bf7b50cdfd5cb2108e6e8df71787713df99a4e  app-v0.1.0.zip

git tag: v0.1.0
package 节点 summary: 发布包 dist/app-v0.1.0.zip（sha256 前 12 位 86b1cbfd2852…，tag v0.1.0）
```
改名前同一套流程产出的是 `workspace-v0.1.0.zip`（run `8b9059220b14`），即改名前后对照。

**【回归】** 全量 `1309 passed`；`tests/test_dispatch.py:193`（17 节点）与 `tests/test_group_meetings_api.py:100`（node_count==17）仍绿——新模板是独立 key，没有改旧模板。

**【越界检查】** 未改 `templates/sdlc_workflow.json`；`release.py` 属规格允许新增文件。

---

## P1-3 AC → 断言映射

**【任务】** 解析 requirement 工件的验收标准（Given/When/Then 或编号），每条 AC 必须映射到测试节点 id 或测试函数名，映射表落 `artifacts/acceptance_map.json`；缺失即 failed 并列出缺哪几条。

**【改动】**
- 新增 `backend/app/engine/acceptance.py`：`parse_ac`(:94) 解析 `R<n>.GWT-<k>` 与编号列表；`collect_test_names`(:239) 扫工作区 `test_*.py` 里的 `def test_*`；`build_map`(:302) 产出映射表并汇总缺失项。
- 节点 `acceptance_map`（`{"mode":"acceptance_map"}`）经 `backend/app/engine/runners/verify.py:36 _MODE_TARGETS` 路由到 `acceptance.run_map`。

**【为什么】** 需求里的「应该支持 X」和代码里的 `test_*` 之间没有任何机械联系，验收标准最终只能靠人肉对齐。把缺失项做成失败而不是警告，才能逼出「需求写了就必须有测试」。

**【验收命令】**
```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests/test_acceptance_map.py -q -p no:cacheprovider
```

**【验收输出】** 10 passed。

**【真实运行证据】** run `81cb0ff91dff` 的 `acceptance_map` 节点 failed ×3（`attempts=3` 后熔断），错误文案：
```
验收标准未映射到测试：R1.GWT-1、R1.GWT-2、R2.GWT-1、R2.GWT-2、R3.GWT-1、R3.GWT-2、
R4.GWT-1、R4.GWT-2、R5.GWT-1、R5.GWT-2、R6.GWT-1、R6.GWT-2
```
工件已落 `artifacts/acceptance_map.json`（2622 B）+ `acceptance_map.v3.md`。这是**预期内的正确失败**：mock 供应商造出的 `task_T1.py` 里没有 `def test_*` 函数，需求里的 12 条 GWT 全部无对应测试，节点如实判失败而不是放行。

**【回归】** 全量 `1309 passed`。

**【越界检查】** 新增文件 `acceptance.py` + `test_acceptance_map.py`；未改既有断言。

---

## P1-4 成本看板

**【任务】** `GET /runs/{id}` 的 `usage` 增加 `per_node:[{node,tokens_in,tokens_out,wall_ms,gates,interventions}]`；delivery changelog 加「成本摘要」；只读派生；per_node 求和必须等于 run 总量（误差 0）。

**【改动】**
- 新增 `backend/app/engine/cost.py`：`per_node_usage` / `cost_summary` / `UNATTRIBUTED="未归属"` / `COST_SUMMARY_KIND`。
- `backend/app/api/runs/crud.py:21,172`：`snapshot["usage"]["per_node"] = per_node_usage(run_id)`（只读派生，不落库）。
- `backend/app/engine/runners/common.py:13,58-74` `_input_artifacts` 注入 `cost_summary` 工件并按 label 去重；`docs_agent.py` 保持两参数调用（既有打桩 `lambda run_id, inputs: []` 不被打破）。

**【为什么】** 不知道钱花在哪个节点，就没法优化提示词和重试策略。只读派生保证与真实 usage 不可能漂移；「未归属」桶保留不可归因的差额，不允许为了凑平而抹掉。

**【验收命令】**
```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests/test_cost_per_node.py -q -p no:cacheprovider
```

**【验收输出】** 8 passed。

**【真实运行证据】** run `81cb0ff91dff` 的 `GET /api/runs/{id}` 返回（节选）：
```
idea            in=0      out=0     wall=78
discuss         in=16356  out=1006  wall=9000   gates=2
review          in=5495   out=124   wall=3513
requirement     in=1883   out=763   wall=422
confirm         in=10431  out=405   wall=4238
design          in=2208   out=513   wall=397
tasks           in=1941   out=179   wall=407
delivery        in=3145   out=242   wall=657
dev_T1          in=8092   out=4     wall=4232
dev_T2          in=8098   out=4     wall=3140
...
usage.total = 60889
per_node 求和：tokens_in 57649 + tokens_out 3240 = 60889   ← 误差 0
```

**【回归】** 全量 `1309 passed`。

**【越界检查】** 未新增 DB 列（本项纯派生）；`crud.py`、`common.py` 白名单内。
