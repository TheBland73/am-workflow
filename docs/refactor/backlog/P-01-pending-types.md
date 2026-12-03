状态：已完成 ｜ 校准基线：`39d8221`

# P-01 调色板隐藏的 5 个类型：实现或长期隐藏

## 现在卡在哪

四个执行器没有实现，但对应类型仍在内置目录里（前端调色板已经把它们藏起来，只列进 `unavailable`）：

- `backend/app/engine/node_types/catalog/common.py:18` 的 `PENDING_EXECUTORS`：`timer`（定时等待）、`http`（外部调用）、`subflow`（子流程）、`loop`（循环）；
- `backend/app/engine/node_types/dispatch.py:38` 保留别名 `PENDING`，`:155` 命中即抛"执行器尚未实现"；
- 受影响的五个类型：`wait.timer`、`http.request`、`notify.webhook`、`subflow.run`、`loop.until`。

现状是"选得到、跑不了"已经修成"选不到、但历史流程里的节点仍能解析"（`registry.py` 的 `unavailable` 列表 + `resolve_executor` 保留解析）。**真正的问题是：这五个类型要长期当摆设，还是要实现。**

## 为什么非做不可

它现在是产品口径问题，不是技术债：

- 若长期不实现，`PENDING_EXECUTORS` 应改成"保留类型、明确标 TODO"，并在文档里写清"模板作者不要用"；
- 若要实现，`subflow` 与 `loop` 最接近现成能力（`dispatch.py` 已有 `fanout`/`condition` 原语，`loop` 只差一个终止判据），`timer`/`http` 需要 IO 与超时策略。

两者拖着的代价：模板作者看到类型存在就会用，用了才在运行期报"尚未实现"。

## 怎么做

按投入产出排序：

1. **`loop`**：复用 `condition` 原语 + 一个最大轮次配置；判据放 `common.py` 的常量，实现放 `backend/app/engine/node_types/dispatch.py` 的新分支。
2. **`subflow`**：把另一个模板的节点树挂进当前 run，本质是"编译期展开"，可在 `backend/app/engine/plan_compile.py` 一侧做。
3. **`timer`**：需要调度器支持"到点唤醒"，与 `W5-03` 整图接管有耦合，建议放到整图之后。
4. **`http`**：需要出网策略、超时、凭据管理，风险最高，建议长期不给。

## 验收

实现一个就把 `PENDING_EXECUTORS` 里的对应项删掉，并让 `backend/tests/test_node_types.py` 里"隐藏组与可选组不相交"的用例随之更新；同时补一条"该类型能真的跑完一个空操作"的用例。

若决定长期不实现：把它们从 `BUILTIN_TYPES` 里移出（变成"用户自定义才可能出现"），`PENDING_EXECUTORS` 只留作兼容读旧模板的兜底。

## 不做

- 不在这一条里做"可视化配置面板"——`http` 的字段太多，做不好比没有更糟。
- 不为 `notify.webhook` 单独实现（它本质是 `http` 的一个特例）。

## 风险

`PENDING_EXECUTORS` 现在是**调色板与分派层共享的一份表**。删条目时如果只改分派、不改调色板，会出现"可选但一跑就报错"——正是这次修掉的 bug。改完必须跑 `test_palette_hides_pending_executors_but_keeps_them_resolvable`。

## 工单附加（照 `docs/guides/04-single-task-workflow.md` 执行）

### 开工前必读

- `docs/guides/03-工程约定.md`（全局不变量）
- `docs/guides/04-single-task-workflow.md`（开场块、命令表、收尾清单）
- 本题相关文件：

  - `backend/app/engine/node_types/catalog/common.py`
  - `backend/app/engine/node_types/dispatch.py`
  - `backend/app/engine/node_types/registry.py`
  - `backend/tests/test_node_types.py`

只读这些。要读别处先说明理由（一行即可），读完立刻回到主题。

### 本题红线

- 调色板与分派层用的是同一张表，不许只改一边

### 禁止

- 不通读项目、不重排无关代码、不"顺手修一个小问题"
- 不 push、不开 PR、不合并（交付到本地分支即可）
- 不改 `specs/openapi.json`（除非本题就是改对外契约）

### 交付时允许改的两处

这两处不受「只改开工前必读列出的文件」限制，收尾时必须一起改：

1. `specs/test-baseline.txt` —— 跑 `python tools/test_count_guard.py --update` 把数字抬到当前真实值（只增不减）。
2. **本工单文件自己的首行状态** —— 把 `状态：待办 ｜ 校准基线：<旧 sha>` 改成 `状态：已完成 ｜ 校准基线：<本轮合并后的短 sha>`。

改完这两处，再跑一次 `python tools/docs_check.py --strict`，确认 0 问题。

### 验收

| 命令 | 期望 |
|---|---|
| `cd backend; python -m pytest -q` | 全绿（用例数不低于 `specs/test-baseline.txt`） |
| `cd backend; python -m ruff check app tests` | All checks passed |
| `python tools/structure_audit.py --strict` | 0 失败 / 1 警告 / 3 通过 |
| `python tools/docs_check.py --strict` | 0 问题 |
| `python tools/openapi_snapshot.py --check` | 112 个 path 一致 |
| `cd backend; python -m pytest tests/test_node_types.py -q` | 全绿，含隐藏组与可选组不相交那条 |

回报里要写：决定是「实现」还是「长期隐藏」，以及对应的下一步。

## 交付记录（本轮）

**决定：`loop` 实现，其余三个长期隐藏。**

| 类型 | 决定 | 依据 / 下一步 |
|---|---|---|
| `loop.until` | 实现 | 判据是轮数：`max_rounds` 默认 3、上限 50，越界截到上限；每被调度一轮 `attempt_no` 加一，超过预算走 `exhausted`，否则走 `done` |
| `timer` | 长期隐藏 | 等整图接管（W5-03）：需要调度器"到点唤醒"，否则只能轮询，做出来也是假的 |
| `http` | 长期隐藏 | 出网策略、超时、凭据三件事都没有归属，做了比没有更糟 |
| `subflow` | 长期隐藏 | 值得做，但要落在 `backend/app/engine/plan_compile.py` 的编译期展开，不在分派层 |

落地方式：

- 已实现的 `loop` 从 `backend/app/engine/node_types/catalog/common.py` 的 `PENDING_EXECUTORS` 移出，调色板与分派层同源，没有只改一边；
- 实现追加在 `backend/app/engine/node_types/dispatch.py` 末尾（`round_budget` + `_loop`），由 `handlers()` 并入 handler 表，`_build()` 一行未动——这两个文件被 `docs/guides/03-工程约定.md` 和 `docs/architecture/04-节点与角色体系.md` 按行号引用，插进既有分支之间会让一批 `路径:行号` 失效；
- 剩下三条的长期决定写在 `backend/app/engine/node_types/catalog/common.py` 表后的注释里，`PENDING_EXECUTORS` 的值只留给人看的短名；
- 这一层仍不求值 `condition` 表达式（与 `condition` 原语同阶段），提前退出留给整图接管后接。

验收（本轮实跑）：

| 命令 | 结果 |
|---|---|
| `cd backend; python -m pytest -q` | 1067 passed |
| `cd backend; python -m ruff check app/engine/node_types/dispatch.py app/engine/node_types/catalog/common.py tests/test_node_types.py` | All checks passed |
| `python tools/structure_audit.py --strict` | 0 失败 / 0 警告 / 4 通过 |
| `python tools/docs_check.py --strict` | 0 问题 |
| `python tools/openapi_snapshot.py --check` | 112 个 path 一致 |
| `cd backend; python -m pytest tests/test_node_types.py -q` | 13 passed |
| `python tools/test_count_guard.py` | 1067 = 基线（已 `--update`） |

遗留，不属于本题：`cd backend; python -m ruff check app tests` 全量仍报 1 条 `RUF005`，位置 `backend/tests/test_tasks_list_doc.py:61`（`(…)+ extra_tasks` 建议写成 `*extra_tasks`）。该条由 `21a1ecd`（W4-03）带进来、HEAD 上即存在，与本题无关，所以没动那个文件；单独一次 chore 提交可清掉。

