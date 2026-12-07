状态：待办 ｜ 校准基线：`99269bc`

# W5-02 跨进程还原完整 `NodeInvocation`

## 现在卡在哪

跨进程 `resume` 从待决表还原出来的调用是"半个"：

- `packages/py/harness/src/am_harness/langgraph.py` 重建 `NodeInvocation` 时写死 `node_id=0`（当时的第 404-406 行）；
- 当时的 `packages/py/harness/src/am_harness/pending_store.py`（P1-4 已删除）第 38 行的列只有 `gate_id, run_id, node_key, attempt_no, thread_id, payload_json, created_at`，`config` / `assignee` / `extra` 只以 `payload_json` 的形态间接存在，且重建时没有回填。

后果：真实 `node_impl` 若依赖 `node_id`（回写 `NodeAttempt.node_id`）或 `config`（`artifact`/`gate`/`phase` 等键），跨进程续跑会拿到空值，行为与进程内续跑不一致。

## 为什么非做不可

`W5-01` 把 `node_impl` 接上之后，跨进程续跑就从"能跑通替身"变成"跑真节点"。这时身份字段缺失不再是理论问题，而是直接写坏数据。

## 怎么做

1. 落盘时把身份字段完整写进去：优先复用 `payload_json`（已经 `default=str` 兜住不可序列化值），在 `langgraph.py` 的 `_gate_payload` 里把 `node_id` / `config` / `assignee` / `extra` 一并放进 payload。
2. `_pending_from_row` 反向还原：`node_id=int(...)`、`config=dict(...)`、`assignee=str(...)`、`extra=dict(...)`，字段缺失时给与 `NodeInvocation` 默认值一致的空值并在注释里写清。
3. 待决表本身不必加列——`payload_json` 已经是"完整 payload"的载体，加列会让 schema 与 payload 两份真相。

## 验收

- `packages/py/harness/tests/test_pending_store.py` 增一条：构造带 `node_id/config/assignee/extra` 的调用 → 落盘 → **新实例** `load` → 逐字段相等。
- `packages/py/harness/tests/test_langgraph_sqlite.py` 的跨实例续跑用例改成断言"还原出的调用与原始相等"，而不只是"能续跑"。
- `pytest packages/py/harness/tests -q` 通过；`mypy packages/py` strict 无错；`lint-imports` 3 kept。

## 不做

- 不给待决表加 `config_json` 之类的独立列（见上）。
- 不把整个 `NodeContext` 序列化进去——那是后端类型，契约层不该认识它。

## 风险

`config` 里可能带不可 JSON 化的对象（如 `Path`）。`from_payload` 已经用 `default=str` 兜底，但还原时类型会变成 str——若某段 `node_impl` 依赖 `Path`，会在那里炸。验收里加一条"`Path` 字段还原后是 str"的显式断言，把这个已知损失写成契约。

## 工单附加（照 `docs/guides/04-single-task-workflow.md` 执行）

### 开工前必读

- `docs/guides/03-工程约定.md`（全局不变量）
- `docs/guides/04-single-task-workflow.md`（开场块、命令表、收尾清单）
- 本题相关文件：

  - `packages/py/harness/src/am_harness/langgraph.py`
  - `packages/py/harness/src/am_harness/pending_store.py`
  - `packages/py/harness/tests/test_pending_store.py`

只读这些。要读别处先说明理由（一行即可），读完立刻回到主题。

### 本题红线

- 不给待决表加独立列（`payload_json` 已是完整载荷的载体）
- 不把后端 `NodeContext` 序列化进契约层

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
| `cd backend; python -m pytest -q` | 全绿 |
| `pytest packages/py/harness/tests -q` | 全绿 |
| `python -m mypy packages/py` | Success（tests 目录已排除） |
| `python -m ruff check packages/py` | All checks passed |
| `lint-imports` | 3 kept / 0 broken |

回报里要写：哪些字段还原后类型变成 str（`Path` 之类），并把这个损失写成显式断言。
