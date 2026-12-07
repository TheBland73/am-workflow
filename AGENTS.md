# AGENTS.md — AI 编码 agent 的唯一入口

本文件是仓库里**唯一有决定权**的 agent 入口。`docs/` 下的任何文档与本文件冲突时，以本文件为准；
本文件与 `docs/adr/` 现行 ADR 冲突时，以 §2 决策登记表为准（登记表本身由 `docs/adr/0004-纠偏期间决策权级.md` 授权）。

---

## 0 开工前必做三件事

1. 读 §2 决策登记表 D1–D8，再读 `docs/refactor/03-漂移纠偏作业书.md`（施工图）。其余文档按 §8 地图按需取用，**不要通读**。
2. 跑一次基线：`.venv\Scripts\python.exe tools/drift_audit.py`。18 项漂移指标必须"全部不劣于基线"；任何一项 FAIL，说明工作区已经被别人改坏，先复位再开工，不要在坏基线上继续。
3. 读一遍 `specs/drift-baseline.json` 的 `baseline_commit`。它与 `git rev-parse --short HEAD` 不一致时，说明基线是旧的——用 `--write` 重写基线**只在确认指标没有变差时**允许，并且必须写进 PR 说明。

### 0.1 当用户把纠偏作业书贴进来时（标准接单流程）

用户会把 `docs/refactor/03-漂移纠偏作业书.md`（或桌面同名文件）整份贴进对话，要求按它施工。按以下顺序执行，不要跳过：

1. **对齐版本**：对比贴入内容与仓库里的 `docs/refactor/03-漂移纠偏作业书.md`。不一致时以**仓库内这一份**为准（它带着 `状态：` 行与已校准的命令），并在汇报里指出差异。
2. **确认决策点**：作业书 §5.0 是唯一需要拍板的地方（保留哪侧内核）。该决策已登记为 §2 的 D1 与 `docs/adr/0004` 第 2 条，默认执行 `langgraph` 侧；不需要再问。
3. **建阶段账本**：在 `docs/refactor/backlog/` 建一条 `P0-1` 条目（一文件一任务），写清判据与回滚动作。backlog 现存的 W4/W5 条目是历史件，不要直接沿用编号。
4. **一次只改一个真相**（作业书 §6）：先 P0-1 → P0-2 → P0-3 → P0-4，每个阶段独立 PR，阶段之间不复用分支。
5. **每阶段收尾必跑**：`python tools/acceptance_gates.py --fast`，然后按该阶段涉及的语言补跑 `--only pytest` / `--only web_test,web_typecheck,web_build`。
6. **阶段完成时**：`python tools/drift_audit.py --markdown` 的输出粘进汇报（它代替手写数字），`--write` 只在指标真实变好时调用。

### 0.2 已有的前置基础设施（不用自己造）

| 工具 | 作用 | 何时用 |
|---|---|---|
| `tools/drift_audit.py` | 18 项漂移度量 + 与 `specs/drift-baseline.json` 比较，涨了就 exit 1 | 开工前、阶段收尾、`--markdown` 进汇报 |
| `tools/acceptance_gates.py` | 门 A 一键跑（18 项 = 10 快 + 8 慢），逐项 PASS/FAIL + 失败尾部输出，详情落 `.tmp/gates/<name>.log` | 每次提交前；`--fast` 只跑快速门 |
| `tools/state_contract_check.py` | 状态契约静态校验：把 `templates/*.json` 对一遍类型声明，报八个错误码；门 A 用 `--min-coverage` 卡「声明覆盖率只许升」，`--strict` 留到模板补齐条件边再开。模板视图看不到编译期注入的条件边（`plan_graph._shape()`），要对**运行图**校验用 `--plan PLAN_ID` | 改类型声明 / 改模板后 |
| `tools/write_point_guard.py` | 加法写点守卫：`backend/app` 里出现 `write_text/write_bytes/open(...,"w")/os.open(O_WRONLY)/shutil.copy2` 即失败；例外表 `specs/write-points-allowlist.txt` | 改任何写文件的代码后 |
| `tools/authority_check.py` | 找文档里已作废的口径（999/950/双实现/domains/meetings/真相在库里） | 改完文档后；CI 也跑 |
| `tools/docs_check.py` | `路径:行号` 引用校验 | 移动/改名任何源文件后必跑 |
| `specs/drift-baseline.json` | 漂移基线数字，**只由 `--write` 生成，禁止手改** | 读它判断现状 |

---

## 1 这是什么项目

多智能体协作平台：用户在画布上编排流程（节点 + 边），后端按图执行，产物落文件，前端实时看进度。
后端 Python 3.13 / FastAPI / SQLAlchemy / SQLite，前端 React + TypeScript + Vite。
当前正在做一次**结构性纠偏**（不是重构功能，而是把架构本体改回设计基线）。

代码规模只信命令（`tools/structure_audit.py` 与 `tools/docs_check.py` 的输出），不在这里写数字——手抄的数字迟早与代码脱节。

---

## 2 当前有效的架构决策（优先级高于任何旧文档）

| # | 决策 | 现状（漂移） | 目标 | 权威 |
|---|---|---|---|---|
| D1 | **执行内核只有一个**：保留 `packages/py/harness` 的 langgraph 侧；`am_harness` 的 `legacy`/`dual_run`/`pending_store` 已删；原来的 `engine/orchestrator/`、`engine/runners/` 不是第二内核，已收进 `engine/flow/`（下一步做什么）与 `engine/nodes/`（这一步怎么干），见 adr/0013；两包的**真正删除**登记在 `docs/refactor/backlog/P1-3b-内核骨架真正删除.md` | 单一内核已落地（P1-4：`AM_KERNEL` 开关、`legacy.py`、`dual_run.py`、`pending_store.py` 与对应测试全部删除，装配点只有 `backend/app/engine/kernel_entry.py`，`registry.py` 不再读环境变量）；P1-3 把分支判定搬进 `engine/routes.py` 并把两个包改名，`orchestrator_lines`/`runners_lines` 读数归零 | 单内核，`execute/resume/recover` 三方法不变 | 作业书 §5.0 ｜ `docs/adr/0005-唯一执行内核.md` |
| D2 | **节点必须有状态契约**：`reads/writes/routes` 声明 + 运行期强制，图在编译期做静态校验 | 已落地（P0-3 S1–S5）：`engine/state_keys.py` 一处登记 18 个 key，`reads/writes/routes` 随图走（`PlanNode`/`NodeType` 各有三列 + 文档节点内联），`dispatch()` 单点强制（`AM_STATE_CONTRACT=strict|warn|off`，缺省 strict），`engine/state_contract.py` 八个错误码做静态校验、门 A 卡「声明覆盖率只许升」。**分支也上边了（P1-3）**：`engine/routes.py` 一处判定（`matches/plan_skips/apply`），调度与门裁决都只调它；快照照抄 `plan_edges` 的 `condition`，运行期不再按 `verdict` 现算 | 状态 key 单一来源，越界写即报错 | 作业书 §5.2 ｜ `docs/adr/0009-节点状态契约.md` |
| D3 | **图只有一个真相**：一份规范化图 + 一个编译产物，产物不可手改；`PlanNode`/`PlanEdge` 表与 `graph_spec` 都降为投影 | 真相是 `plan_graphs.document`（P0-4 落地，唯一写入口 `backend/app/graph/document.py`）；两张行表由 `to_rows()` 对齐物化、不再是写入口；`graph_spec` 只做导出（`GraphSpec(**spec)` 运行期校验同构）；模板降级为建计划时的初始生成器 | 单一真相 + 指纹 | 作业书 §5.3 ｜ `docs/adr/0007-图的唯一真相.md` |
| D4 | **产物只有一个写入口**，其余模块不得 `open(path,"w")` / `write_text` | 唯一写入口是 `backend/app/artifacts/writer.py` 的 `put_text/put_bytes/put_json`（P0-2 S1–S3 落地，22 处直写已全部收编、指标归零）；每次写都进 `file_writes` 台账并带 sha256；`tools/write_point_guard.py` 守「换个写法绕过去」 | 单写入口 + 版本链只增不改 | 作业书 §5.1 ｜ `docs/adr/0008-产物唯一写入口.md` |
| D5 | **事件只有一个协议**：先落盘再推送，token 也要落库，可回放；`plan_bus` 第二通道取消 | 已落地（P1-2）：`engine/stream.py` 一个信封、一个入口 `GET /streams/{subject}/{id}`；run 落 `events` 表、plan 落 `streams/plan-*.jsonl`；`node_token` 只走内存、落 `node_token_summary` 摘要块（`AM_TOKEN_EVENTS=summary|off`）；`plan_bus.py` 已删除 | 单通道 + 回放 | 作业书 §5.4 ｜ `docs/adr/0010-单一事件流.md` |
| D6 | **会议不是独立产品面**，降级为一个节点类型（discussion），不设 `domains/meetings` 域 | `backend/app/meeting` 6176 行、三协议、组会页 | 节点类型 + 角色 | 作业书 §5.5 |
| D7 | **文档是派生物**（`docs/architecture/01` 的"真相在库里"是**现状快照，不是目标**）；`adr/0003` 的方向成立，但实施顺序由作业书驱动 | DB / 运行时行 / 任务文档三份真相 | 文档为源、DB 为索引（分三步，见 adr/0003） | adr/0003 + 作业书 §5.5 |
| D8 | **不为新能力新增节点类型**，六原语之外的新需求先进 `docs/refactor/03` §7 判据表 | 18 个 `type_key` + 用户自建类型 | 收敛到六原语 + 角色 | 作业书红线条 8 |

判定顺序：**D1–D8 → 作业书 §7 判据表 → 新写 ADR**。旧文档里与此冲突的句子一律视为待校准，不构成阻拦。

---

## 3 十条红线（违反即返工，不接受"后面再修"）

1. 同一概念只有一处可写：状态 key 一处定义、图一处真相、产物一处写入口、事件一处协议。
2. 节点只写自己声明过的状态 key；未声明的写必须运行期报错，不能静默通过。
3. 业务分支必须出现在图上（`routes`），不能藏在失败分类 / retry / 代码 `if` 里。
4. `policy.retry` 只处理异常与超时，不处理业务分支。
5. harness 层不认识图：只接受节点调用，返回节点结果；harness 的形态是**外部 agent 的适配器**，不得在里面实现 agent 循环、工具执行或模型路由（此类能力只能通过 P1-5 接入 Pi / Claude Code 等外部 CLI 获得）。
6. 一切对外可见输出走统一事件通道，禁止 `print`、禁止直写日志文件、禁止第二条 SSE。
7. 写 workspace 文件只能走唯一写入口（目标态 `ArtifactService` / `DocStore`）；新增 `open(...,"w")` 即返工。
8. 不加新的节点 `kind`；不用 `type_key` 承载新的执行能力。
9. 每一步可回滚：一块一 PR，合并前工作区干净，回滚 = `git revert`。
10. 不要主动 `git commit` / `push`，除非用户明确要求。

---

## 4 文档权级（冲突消解阶梯）

```
AGENTS.md  >  docs/adr/ 现行 ADR（0001/0004）  >  docs/refactor/03-漂移纠偏作业书.md
          >  docs/adr/0003（方向）  >  docs/architecture/*  >  docs/guides/*
          >  docs/refactor/ 其余文件  >  docs/changes-*.md / backlog
```

- 低权级文档与高权级冲突 → **按高权级执行**，并在同一 PR 修正低权级文档里那一段（`docs/README.md` §4 要求）。
- ADR 正文**不许改写**。要推翻就新写一份，并在旧 ADR 顶部加 `> 已被 adr/000N 取代`（`docs/README.md` §5）。
- 临时性裁决登记在 §2 表里，**30 天内必须落成正式 ADR**，否则视为未生效。
- 文档里的"现状度量"（行数、用例数、告警数）只信命令输出，不信手写数字；发现手写数字与命令不一致，按命令改文档。

---

## 5 必跑命令（真实可跑，注意 cwd）

Python 一律用仓库 venv：`.venv\Scripts\python.exe`（3.13.9，已装 fastapi/sqlalchemy）。
**不要用系统 `python`**——它缺依赖，会把 `test_count_guard` / `openapi_snapshot` 跑成 collection error。

新机器上没有 `.venv` 时先建一次（约 1 分钟，之后所有命令都用它）：

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
```

Node 侧只需 `npm ci`（`frontend/`）与 `pip install -r` 之外别无依赖；工具脚本全部是纯标准库，**不需要装任何东西**就能跑 `drift_audit` / `authority_check` / `docs_check`。

| 目的 | 命令 | cwd | 期望 |
|---|---|---|---|
| **一键验收** | `.venv\Scripts\python.exe tools/acceptance_gates.py --fast` | 仓库根 | 10 项快速门全 PASS；全量再跑 8 项慢门 |
| **漂移基线** | `.venv\Scripts\python.exe tools/drift_audit.py` | 仓库根 | `18 项全部不劣于基线` |
| **权级一致性** | `.venv\Scripts\python.exe tools/authority_check.py --strict` | 仓库根 | `[PASS] 未发现已作废口径` |
| 文档引用校验 | `.venv\Scripts\python.exe tools/docs_check.py --strict` | 仓库根 | `0 问题`（文档数/引用数随改动增长，只有「0 问题」是判据） |
| 结构审计 | `.venv\Scripts\python.exe tools/structure_audit.py --strict` | 仓库根 | `0 失败 / 0 警告 / 4 通过` |
| 依赖方向 | `.venv\Scripts\python.exe tools/import_direction_guard.py --strict` | 仓库根 | `2 PASS` |
| 分层契约 | `.venv\Scripts\lint-imports.exe` | 仓库根 | `Contracts: 3 kept` |
| 用例计数 | `.venv\Scripts\python.exe tools/test_count_guard.py` | 仓库根 | `通过：与基线一致。`（数字见 `specs/test-baseline.txt`，别抄进文档）|
| OpenAPI 快照 | `.venv\Scripts\python.exe tools/openapi_snapshot.py --check` | 仓库根 | `一致：N 条 path`（数字读 `specs/openapi.json`，别抄） |
| CSS 前缀 | `.venv\Scripts\python.exe tools/css_prefix_guard.py --strict` | 仓库根 | `前缀在名单内` |
| 后端测试 | `..\.venv\Scripts\python.exe -m pytest -q` | `backend/` | 全绿，禁用例数为 0 |
| 前端类型 | `npm run typecheck` | `frontend/` | 无错 |
| 前端测试 | `npm test` | `frontend/` | 全绿 |
| 前端构建 | `npm run build` | `frontend/` | 成功且 CSS 产物尺寸不变 |

改动收尾时**至少**跑：`docs_check --strict`、`structure_audit --strict`、`test_count_guard`、对应语言的测试。
移动/改名任何源文件后，`docs_check` 必然大红——这是设计如此，同 PR 把失败明细逐条修到 0 才算完成。

---

## 6 改动前的判定流程

1. 这次改动落在 D1–D8 哪一行？没有对应行 → 读作业书 §7 判据表。
2. 判据表也没有 → 停下来写 ADR（`docs/adr/` 新编号 + 状态行 `状态：现行 ｜ 校准基线：<短 sha>`），再动手。
3. 会不会重写/删除别人正在依赖的符号？先看 `docs/guides/03` §4「打桩点即契约」。
4. 要不要动 `docs/refactor/canvas-routing-v2-spec.md` 描述的几何路由？那是**已冻结的实现**，只许按 §2 新规则改，不许顺手重构。
5. 收到的任务和本文件冲突 → 执行任务，但在汇报里明确写出冲突点对应哪一条红线。

---

## 7 禁止事项

- 禁止为了让测试变绿而改断言（要改断言，先证明意图变了，且与代码分两个提交）。
- 禁止新增 `utils/common/shared/misc/helpers` 目录；禁止把新文件塞到超 600 行的模块里继续加。
- 禁止绕过唯一写入口写产物、禁止自建第二条 SSE 通道、禁止在 `engine/` 里 `import fastapi`。
- 禁止在会议模块里继续加功能（D6：它整体降级）。
- 禁止"顺手"：发现别的坏味道，记进 issue，不在本次提交里修。
- 禁止把 `docs/refactor/` 下的历史方案当目标（它们记录的是当时的判断，其中一部分已被 ADR-0004 推翻）。

---

## 8 文档地图（按需取用，不要通读）

| 文件 | 状态 | agent 怎么用 |
|---|---|---|
| `docs/adr/0001` | 现行 | 协作方式：单主干、一块一 PR、自审 squash |
| `docs/adr/0002` | **已被 0004 部分取代** | 只保留"harness 三方法 + 契约包零依赖"，双内核条款作废 |
| `docs/adr/0003` | 方向有效、未实施 | 文档为源的三步迁移；引用顺序以作业书为准 |
| `docs/adr/0004` | 现行 | **决策权级与冲突裁决**，与 §2 表互为表里 |
| `docs/adr/0005` | 现行 | **D1 的落地决定**：唯一内核、唯一装配点、门归后端、取消语义 |
| `docs/adr/0006` | 现行 | **harness 换人**：执行内核留下，agent 执行交给外部 CLI（P1-5） |
| `docs/adr/0007` | 现行 | **图唯一真相**：`plan_graphs.document` 为源、两张行表为投影、`graph_spec` 只导出（P0-4） |
| `docs/adr/0008` | 现行 | **产物唯一写入口**：`writer.put_*` + `file_writes` 台账 + sha256 + 加法守卫（P0-2） |
| `docs/adr/0009` | 现行 | **节点状态契约**：`state_keys` 一处登记、声明随图走、`dispatch()` 单点强制、八个错误码（P0-3） |
| `docs/adr/0010` | 现行 | **单一事件流**：一个信封 + 一个入口 `/streams/{subject}/{id}`、先落盘再推、token 落摘要块、`plan_bus` 已删（P1-2） |
| `docs/adr/0011` | 现行 | **Run 建起来就定格**：`graph.snapshot.json` 只写一次、运行期只读、改图只能 fork、`nodes` 行不再是拓扑来源（P1-1） |
| `docs/adr/0012` | 现行 | **分支由边决定**：条件边 `verdict == …` 一处判定（`engine/routes.py`）、快照带条件、代码里不再现算分支（P1-3） |
| `docs/adr/0013` | 现行 | **内核骨架收进 `flow`/`nodes`**：两个包不是第二内核，改名收口、指标定义仍指旧路径（读 0）；真删除见 backlog P1-3b |
| `docs/adr/0014` | 现行 | **运行到计划的交接**：任务分解之后走计划（`POST /runs/{run_id}/plan`），计划提交建运行并写快照、补 `delivery`；模板直跑的「展开执行」不再作为入口 |
| `docs/refactor/03-漂移纠偏作业书.md` | 现行 | **施工图**：阶段、验收门、红线、判据表 |
| `docs/refactor/backlog/P0-1-内核二选一.md` | 现行 | **第一个要执行的条目**：D1 的落地判据、五步、回滚开关 |
| `docs/architecture/01–05` | 现状快照 | 只用来理解"现在是怎么跑的"，**不是目标**；与 D1–D8 冲突处按 §4 改 |
| `docs/guides/01–04` | 现行 | 环境、质量门、工程约定、单任务流程 |
| `docs/refactor/01-目录映射.md` | **已失效** | 目标形态含 `domains/meetings`，与 D6 冲突；只查"某文件原行数"时用 |
| `docs/refactor/02-执行方案.md` | 历史 | 排期与"W5 必须最后"已被作业书取代；只查历史红线原文 |
| `docs/refactor/backlog/`（除 P0-1）、`docs/changes-p0..p2.md` | 历史 | 不要作为行动依据 |
| `docs/refactor/canvas-routing-v2-spec.md` / `-acceptance.md` | 冻结的实现契约 | 只有在改前端几何路由时读，按"实现必须满足"执行 |
| `docs/design/gp-steps-spec.md` | 待废弃 | 会议降级（D6）后整体失效 |
| `specs/structure-exceptions.txt` | 空表 | 只许往下调；新增条目须写理由与复核日期 |
| `specs/test-baseline.txt` | 现行 | 用例计数基线，由 `test_count_guard` 校验（数字别抄进文档，读文件）；改它等于改验收口径，必须写进 PR 说明 |
| `specs/drift-baseline.json` | 现行 | 18 项漂移指标基线；只由 `tools/drift_audit.py --write` 生成 |
| `specs/openapi.json` | 现行 | 运行时契约快照（path 条数以文件为准），改路由必须重新生成 |

`docs/` 里的 `路径:行号` 引用条数以 `tools/docs_check.py` 的输出为准（它会打印「可解析引用 N 条」），移动代码前先看这个数与失败明细预估返工量，不要手抄数字。

---

## 9 交付与汇报

每个阶段结束按作业书 §4 的 A/B/C/D 门自检，并在汇报里给：

1. 做了哪几个 D（用 §2 编号）；
2. §5 表格里跑了哪几条命令、输出关键行；
3. 删掉了什么、为什么它能被删（对应哪条红线 / 哪个 ADR）；
4. 留给下一阶段的入口（哪些模块还是旧的、靠什么兼容层撑着、退出条件是什么）；
5. 发现的冲突与新问题（不自行消解，写出来）。

---

## 10 本文件的维护

- 本文件随 D1–D8 推进而更新：某条从"目标"变成"现状"就改 §2 的列，不要新增第二份"总纲"。
- `docs/refactor/` 目录应在纠偏完成后整体删除（`docs/refactor/README.md` §7）；本文件不随之删除。
- 本文件不写行号、不写代码片段、不写易腐的度量数字（度量一律给命令）。
