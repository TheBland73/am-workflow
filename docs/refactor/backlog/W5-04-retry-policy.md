状态：待办 ｜ 校准基线：`99269bc`

# W5-04 `RetryPolicy` 接线

## 现在卡在哪

退避逻辑完全在后端自研循环里，LangGraph 侧没有对应能力：

- `backend/app/engine/orchestrator/scheduling.py:229` `_retry_delay(attempt_no)` 按 `AM_RETRY_BASE_S` / `AM_RETRY_MAX_S`（`backend/app/config.py:38-39`）指数退避；
- 同一文件的 `_retry_ready:238` / `_next_retry_wait:245` 负责"到点没到点"与"这一轮该等多久"；
- `packages/py/harness/` 里除了 `legacy.py:136` 提到一次 retry，没有任何 `RetryPolicy` 的接线。

后果：整图接管（`W5-03`）之后，重试要么继续由后端在节点外做（等于把一部分调度留在旧循环里），要么在 LangGraph 里重写一遍，两套退避会打架。

## 为什么非做不可

它是 `W5-03` 的收尾项——整图接管若不含重试，就只能算"接管了一半"，重启后重试计数与今天不一致。

## 怎么做

1. 在 `LangGraphHarness` 里给节点套 `RetryPolicy(max_attempts=..., backoff_factor=..., retry_on=...)`，参数从后端配置读（读法参考 `packages/py/harness/src/am_harness/registry.py` 里读 `AM_HARNESS_ROLLOUT` 的写法）。
2. 只在整图模式（`W5-03` 的开关打开时）使用；逐节点模式下继续走 `scheduling.py` 的退避，两条路互斥。
3. `retry_on` 用失败分类（`model_error`/`tool_error` 可重试，`spec_ambiguity`/`budget_exceeded` 不可）——分类现在由 `backend/app/engine/runners/base.py` 的 `classify_failure` 产出。

## 验收

- `packages/py/harness/tests/` 加一条"失败两次、第三次成功"的用例，断言 `RetryPolicy` 真的重跑且总尝试次数为 3。
- 后端加一条对照用例：同一份失败序列，逐节点模式与整图模式的最终 `verdict`/`reason_code` 一致。
- `pytest packages/py/harness/tests -q`、`cd backend; pytest -q` 全绿。

## 不做

- 不在这一条里改 `Attempt` 的落库语义（`node_attempts` 每尝试一条），只在 harness 内部重试。
- 不把 `RetryPolicy` 暴露给模板作者（不进 `templates/*.json` 的节点 config）。

## 风险

`RetryPolicy` 在 LangGraph 里的重试发生在节点内部，**不会**新增 `NodeAttempt` 行——如果不额外落账，"重试 3 次"在外面的观测里看起来只有 1 次尝试，返工统计会失真。这是必须先决定的观测口径。

## 工单附加（照 `docs/guides/04-single-task-workflow.md` 执行）

### 开工前必读

- `docs/guides/03-工程约定.md`（全局不变量）
- `docs/guides/04-single-task-workflow.md`（开场块、命令表、收尾清单）
- 本题相关文件：

  - `packages/py/harness/src/am_harness/langgraph.py`
  - `packages/py/harness/src/am_harness/registry.py`
  - `backend/app/engine/runners/base.py`（失败分类）

只读这些。要读别处先说明理由（一行即可），读完立刻回到主题。

### 本题红线

- 不把 `RetryPolicy` 暴露给模板作者（不进 `templates/*.json` 的节点 config）
- 不在这一步改 `node_attempts` 的落库语义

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
| `cd backend; python -m pytest tests/test_harness_resume.py -q` | 全绿 |

回报里要写：重试次数在观测里怎么体现（否则返工统计会失真）。
