状态：待办 ｜ 校准基线：`99269bc`

# W5-01 `harness_bridge` 端到端接线

## 现在卡在哪

桥接层能选中内核、能跑节点、能 resume，但**没把内核需要的两个参数传下去**：

- `backend/app/engine/harness_bridge.py:67` 调的是 `_load().get_kernel()`（P0-1 起内核按开关选、不按 run 灰度），一个参数都不带；
- `LangGraphHarness` 的 `node_impl` 与 `checkpoint_path` 因此永远是默认（`node_impl` 缺省抛 `HarnessError`、`checkpoint_path` 缺省走进程内 `MemorySaver`）。

后果：真把 `AM_HARNESS=langgraph` 打开，第一个节点就报 "缺 node_impl"；即使注入了，检查点也在内存里，进程一重启就没了。

## 为什么非做不可

这是"灰度可开"的最后一道门。现在这条链只能被单测覆盖到一半——单测里是手工构造实例，真实调度路径走不通。

## 怎么做

1. `_harness_for_run` 里传参：`checkpoint_path` 从 `app.config.settings` 取（建议新增 `AM_CHECKPOINT_DB`，默认 `<DATA_DIR>/harness_checkpoints.sqlite`，父目录要 `mkdir(parents=True, exist_ok=True)`）；`node_impl` 用 `backend/app/engine/harness_adapter.py` 的转换把 `NodeInvocation` 交回后端既有执行路径。
2. 实例缓存 key 从 `run_id` 改成 `(run_id, checkpoint_path)`——同进程里改路径不能复用旧实例。
3. `forget()` 同步清掉缓存键；`AM_HARNESS=legacy` 时整条路径行为一字不变（现在就是这样，别动）。

## 验收

- `backend/tests/test_harness_bridge.py` 扩到覆盖：传参正确、缓存键含路径、legacy 路径未变。
- 新增 `backend/tests/test_langgraph_e2e.py`：`TestClient(app)` + 强制 `AM_HARNESS=langgraph`，跑一个带人工门的最小流程（节点用替身），门挂起 → `POST /api/gates/{id}/approve` → 后续节点继续。
- `cd backend; pytest -q` 通过；`pytest packages/py/harness/tests -q` 通过；`mypy packages/py` strict 无错。

## 不做

- 不在这一步做整图接管（见 `W5-03`）。
- 不改 orchestrator 的调度结构——它现在只在 `backend/app/engine/orchestrator/scheduling.py` 有一处分支，够了。

## 风险

`node_impl` 一旦接错（比如拿 `HarnessNodeFailureError` 当普通异常吞掉），失败分类会从 `model_error` 退化成 `unknown`，重试策略随之改变。验收里要有一条"失败节点的 `reason_code` 与 legacy 一致"的断言。

## 工单附加（照 `docs/guides/04-single-task-workflow.md` 执行）

### 开工前必读

- `docs/guides/03-工程约定.md`（全局不变量）
- `docs/guides/04-single-task-workflow.md`（开场块、命令表、收尾清单）
- 本题相关文件：

  - `backend/app/engine/harness_bridge.py`
  - `backend/app/engine/harness_adapter.py`
  - `backend/app/config.py`
  - `backend/tests/test_harness_bridge.py`、`backend/tests/test_langgraph_e2e.py`（新建）

只读这些。要读别处先说明理由（一行即可），读完立刻回到主题。

### 本题红线

- 不改 orchestrator 的调度结构（它只有一处分支，够了）
- `AM_HARNESS=legacy` 路径行为必须零变化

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
| `cd backend; python -m pytest tests/test_langgraph_e2e.py -q` | 端到端用例全绿 |

回报里要写：`checkpoint_path` 的默认位置、缓存键怎么带路径、失败节点 `reason_code` 是否与 legacy 一致。
