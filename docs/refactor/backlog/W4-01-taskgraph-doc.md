状态：已完成 ｜ 校准基线：`05490fc`

# W4-01 任务图展开改读文档

## 现在卡在哪

任务图的展开仍从 `Task` 行出发，而文档（`artifacts/task.md`）已经是执行态的唯一来源：

- `backend/app/engine/runners/taskgraph.py:89` 用 `s.query(Task).filter(Task.run_id == ctx.run_id).order_by(Task.wave, Task.id).all()` 拿任务行做展开；
- `backend/app/engine/runners/taskgraph.py:45` 同样按库行过滤。

结果是：文档把某条任务标成 `done`、库里还是 `pending` 时，展开／跳过判断按库里走，和门、返工决策（已文档优先）对不上。

## 为什么非做不可

这是 `W4-04`（删复制）的 1 号前置。只要展开还从库行取，就没法删 `plan_commit.py` 里的 `Task` 复制——删了等于展开时没有任务。

## 怎么做

1. 把两处 `s.query(Task)` 换成 `task_rows(ctx.run_id, db_rows)`（`backend/app/engine/doc_read.py` 已有：文档有的行整行信文档，缺行回落库）。注意 `task_rows` 要在 session 内调用（它对 ORM 行做属性读取）。
2. 展开逻辑真正需要的字段先数清楚：`task_uid`、`deps`、`title`、`wave`、`status`、`node_key`。文档八列里没有的（如 `assignee_json["phase"]`）继续回落库行，并在代码里写一行注释说明"文档无此列"。
3. `Node.config_json` 里的 `task_uid` 绑定不动。

## 验收

- 新增 `backend/tests/test_taskgraph_doc.py`，至少三例：①库里没有 `Task` 行、只有 `task.md` 时仍能展开；②文档与库不一致时以文档为准；③文档缺失（legacy run）时行为与今天完全一致。
- `cd backend; pytest -q` 通过；`ruff check app tests` 零条；`structure_audit --strict` 0 失败 / 1 警告；`openapi_snapshot --check` 112 path；`import_direction_guard --strict` 2 通过。
- 实盘反证：用 `med-three` 样本（31 节点 / 7 任务 / 全部 done）跑一遍展开，任务顺序与波次与今天一致。

## 不做

- 不改 `backend/app/engine/node_types/dispatch.py` 的分派，不改 orchestrator 的调度循环。
- 不把 `taskgraph` 改成纯函数（它的入参依赖 `RoleContext`，改签名会牵动 9 个 handler）。

## 风险

`task_rows` 返回的是 dict，字段名与 ORM 行不同（`deps` 而非 `deps_json`）。改的时候把字段名逐一核对，别直接把 `row.deps_json` 留在新代码里——那会静默变成 `None`。

## 工单附加（照 `docs/guides/04-single-task-workflow.md` 执行）

### 开工前必读

- `docs/guides/03-工程约定.md`（全局不变量）
- `docs/guides/04-single-task-workflow.md`（开场块、命令表、收尾清单）
- 本题相关文件：

  - `backend/app/engine/runners/taskgraph.py`
  - `backend/app/engine/doc_read.py`
  - `backend/tests/test_taskgraph_doc.py`（新建）

只读这些。要读别处先说明理由（一行即可），读完立刻回到主题。

### 本题红线

- 不改 `backend/app/engine/node_types/dispatch.py` 的分派，也不改 orchestrator 的调度循环
- 不把 `taskgraph` 改成纯函数（会牵动 9 个 handler）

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
| `cd backend; python -m pytest tests/test_taskgraph_doc.py -q` | 新增用例全绿 |
| `cd backend; python -m pytest -q` | 全绿 |
| `cd backend; python -m ruff check app tests` | All checks passed |

回报里要写清：库里没有 `Task` 行时展开靠什么、哪些字段仍回落库。
