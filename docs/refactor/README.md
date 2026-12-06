# 重构总纲

状态：草稿 ｜ 校准基线：`eb257cb`

重构的验收不在"目录变好看了"，而在**改一个概念要碰几个目录**。本文件定义目标形态、阶段、以及每一阶段的完成判据；具体搬迁清单见 [01-目录映射.md](01-目录映射.md)。

## 1. 五条不变量

搬迁期间任何一次提交都不得破坏以下五条，破了就回滚这一块，不要"后面再修"：

1. **测试净增不减**。基线 `1309 passed / 0 failed`（由 `specs/test-baseline.txt` 与 `python tools/test_count_guard.py` 机械校验，勿手改数字）。每搬一块，passed 数不得下降；随模块一起消失的用例（`dual_run`、会议协议、越界模块）可以删，但必须同 PR 更新基线并在 PR 说明里列出替代覆盖（口径见 `docs/adr/0004-纠偏期间决策权级.md` 第 4 条）。
2. **用户可见行为不变**。前端调用的路由、页面与产物内容，搬迁期间一律保持原样；SSE 事件名属内部协议，统一时允许改名，但必须同 PR 提供事件名映射表并登记到作业书 §5.4。`runs/` 与 `data/` 的目录形态不变（口径见 `docs/adr/0004-纠偏期间决策权级.md` 第 4 条）。
3. **符号守恒**。拆分文件时，原文件的每个顶层符号（类、函数、常量）在拆分后必须仍然存在且源码语义不变，由 `ast` 比对脚本验证，不靠肉眼。
4. **依赖单向**。`api → domains → core`，`harness` 只依赖 `contracts`，任何"下层 import 上层"的边一律视为未完成（`lint-imports` 会成为硬门）。
5. **一步一回滚**。每一块独立成 PR，合并前 `git status` 必须干净，合并后 `main` 必须能全量跑测试。

## 2. 目标形态

```
apps/{api,web,worker}          可部署单元
packages/py/{core,domains/*,runtime,observability}
packages/ts/{contracts,ui-kit,features}
specs/{workflows,openapi,events,acceptance,fixtures}   契约与黄金用例
ops/{launcher,requirements,docker}                     运行与发布
tools/                                                  开发者工具（启动器、审计、报表）
docs/{adr,architecture,guides,refactor}                 见 docs/README.md
```

判定标准：一个"节点类型"或"角色"从新增到跑通，只应触及 `packages/py/domains/workflow/`（或 `roles/`）内**一个目录 + 一个测试文件**。做不到就说明边界还是错的。

## 3. 模块契约

| 模块 | 允许依赖 | 禁止 |
| --- | --- | --- |
| `packages/py/contracts` | 标准库 | 任何本项目模块、`langgraph` |
| `packages/py/harness` | `contracts` | 业务域、FastAPI、SQLAlchemy |
| `packages/py/core` | `contracts` | 任何 `domains/*` |
| `packages/py/domains/plans` | `core`、`contracts` | `api`、`meeting`、`harness` |
| `packages/py/domains/runs` | `core`、`plans`、`harness` | `api` |
| `packages/py/domains/workflow`（会议只是其中一个节点类型，**不设 meetings 域**） | `core`、`contracts` | `engine`（当前是双向，P2 断开） |
| `apps/api` | 任意 `domains/*` | 直接被前端 import |

`contracts` 与 `harness` 两层已存在（`packages/py/`），其余仍是目标。`pyproject.toml` 的 `[tool.importlinter]` 目前只约束这两层，其余行随 P1–P4 逐步加严。

## 4. 阶段

| 阶段 | 内容 | 判据 | 状态 |
| --- | --- | --- | --- |
| **P0 止血** | 基线提交、分支收敛、脏数据清理、文档重置、结构审计入 CI | `git status` 干净、单主干、审计脚本可跑 | **已完成**（`3ffe22b`、ADR 0001、本文档） |
| **P1 改名与边界** | `app/models`→`llm`；`app/tools`→`toolkit`；`agents/templates/roles.py` 并入 `engine/roles/`；`db/models.py` 按域拆；给 `lint-imports` 加最小 3 条约束 | 三个命名撞车消失；`db/models.py` < 200 行/文件 | **进行中**：两个大文件拆分已完成（`handlers/gates.py`→9 文件 `3f75d32`、`plan_generation.py`→7 文件 `8451ba5`）；`app/models`→`app/llm` 已完成（35 个文件 74 处 import 改写）；`app/tools`→`app/toolkit` 已完成（6 个文件 6 处 import 改写）；`agents/templates/roles.py` 已并入 `engine/roles/seed.py`（2 个 import 改写，`app/agents/` 整包删除）；`db/models.py` 已拆成 9 个模块的包（718 → 最大 154 行，P1 全部完成） |
| **P2 摘 planning** | `planner.py` / `plan_compile.py` 纯函数化（不碰 DB/IO），输出 `GraphSpec` | 可在无 DB 环境下单测；现有测试文件一个不改 | 进行中：`plan_compile` 已拆成 `plan_graph.py`（纯）+ 适配层，图声明导出为 `engine/graph_spec.py`（字段与契约 `GraphSpec` 对齐，用 ast 校验）；`meeting/protocols/discussion.py`（1406）已拆成 6 文件包（最大 557）、`meeting/protocols/review.py`（1123）已拆成 5 文件包（最大 434）；`planner.py` 未做 |
| **P3 文档即事实源** | `artifacts/store.py` 收口为唯一写者 `DocStore`，实现 `DocOp`；`task.md` 可全量重建 | 重建 diff = 0；前端改图只发命令不改正文 | 未开始（ADR 0003 待写） |
| **P4 抽 use-case** | `api/*` 里的业务下沉到 `domains/*/service.py`；路由变成薄层 | 每个路由函数 ≤ 60 行；OpenAPI 快照比对无差异 | 未开始 |
| **P5 换芯** | 接入 `LangGraphHarness`（当前是抛错的占位） | ADR 0002 的三项前置齐备 + 3 条黄金用例全绿 | 未开始 |
| **P6 前端收口** | `api/types.ts` 由 `specs/openapi` 生成；`PlanPage` 按功能拆包 | 前端单文件 ≤ 600 行（`PlanPage` 现 398 行）；`types.ts` 出现"禁止手改"头注释 | **基本完成**：`api/types.ts` 1472 → `types/` 11 文件（最大 `run.ts` 365）、`api/client.ts` 627 → `client/` 12 文件（最大 `plans.ts` 152）、`graph/plan-canvas.tsx` 1428 → **530** + `graph/canvas/` 6 文件、`PlanPage.tsx` 3493 → 1790 → **398** + `pages/plan/` 28 文件（新 `query-keys.ts`、`use-plan-queries.ts`、`derive.ts`、`sheets.tsx`）、全部 8 个 `*.css` 超限文件改成"入口 + 分片"（最大分片 578 行）；`PlanPage` 剩余体量构成见 [02-执行方案.md](02-执行方案.md) §3.1 |

阶段之间不是流水线：P1 与 P3 可并行，因为它们碰的文件不重叠。**P5 必须在最后**，理由见 ADR 0002 的"接 LangGraph 之前必须满足"。

## 5. 现状度量（基线 `1d7ffa2`）

- 结构审计：**0 项失败 / 1 项警告 / 3 项通过**，且 CI 的 `structure` job 已是 `--strict`（硬门）。通过的三项是"顶层目录数"（8 个入库目录）、"无垃圾桶目录"、"无膨胀 util"。
- 结构审计当前全绿：`python tools/structure_audit.py --strict` → `0 失败 / 0 警告 / 4 通过`。`specs/structure-exceptions.txt` 是**空表**（没有任何例外条目）；`frontend/src/pages/PlanPage.tsx` 已降到 398 行，不再需要例外登记。新增例外只许把上限往下调，并写理由与复核日期，过期即 `exception-expired` FAIL。
- 代码量：后端 333 个 py（`backend/app` 255、`backend/tests` 72、`backend/scripts` 6）、前端 147 个 ts/tsx、模板 2 份。
- 测试：`1309 passed / 0 failed`（口径以 `python tools/test_count_guard.py` 输出为准；`eb257cb` 修掉的 5 个基线失败：4 个 `tests/test_analytics.py` 的契约断言补 `paused`、1 个 `tests/test_plan_compile.py:311` 的 `_GRAPH_LOCKED` 漏了 `committed`）。
- 三条守卫已在 CI：OpenAPI 快照（`specs/openapi.json`，112 path）、用例计数（= 1309）、CSS 前缀白名单（10 个前缀）。
- 已知命名撞车（P1 已全部消除）：~~`app/models/`（LLM 接入）vs `app/db/models.py`（ORM）~~（已消除，`app/llm/`）；~~`app/tools/`（Agent 工具）vs 根 `tools/`（启动器）~~（已消除，`app/toolkit/`）；~~`app/engine/roles/`（运行期角色）vs `app/agents/templates/roles.py`（提示词种子）~~（已消除，统一在 `app/engine/roles/`，种子是 `seed.py`）。

## 6. 执行纪律

1. **一块一 PR**：分支名 `chore/` 或 `refactor/` 前缀，标题写清"拆什么 → 几个文件"，正文列出符号守恒结果与测试数字，自审后 squash 合并，分支立即删除。
2. **先立检查点**：拆分类改动先把原文件整段改名为包入口跑一次全量测试（证明包化本身零副作用），再往里切内容。这一步能省掉后面 80% 的排查。
3. **不许顺手**：一块里只做一件事。发现别的坏味道记进 `## 待确认` 或新开 issue，不要在同一次提交里修。
4. **不许把测试改绿**：测试是行为规范。要改断言，先在 PR 正文里写清"代码意图变了，证据是 X"，代码与测试分两个提交。
5. **回滚方式**：每块一个 squash 提交，回滚就是 `git revert <sha>`；`_bak/` 里的文件不参与版本控制，不可作为回滚依据。

## 7. 什么时候算重构结束

`docs/refactor/` 这个目录被删掉的那天。触发条件：§4 的 P0–P6 全部完成，且 §1 的五条不变量在 CI 里各有对应检查项（测试数、行为契约、符号守恒、依赖方向、主干可跑）。在那之前，任何"顺手重构一下"都应该回到本文档挑一行。
