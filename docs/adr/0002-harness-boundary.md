# ADR-0002 Harness 边界：执行内核只做执行

- 状态：已接受
- 日期：2026-12-01
- 影响面：`packages/py/harness`、`backend/app/engine`、未来的 LangGraph 接入

## 背景

`engine/` 目前同时承担五件事：调度、重试、门禁、业务判定（评审分级、EARS 校验）、
工件写入。结果是 41 个文件、1.7 万行，任何一处改动都可能影响另一处，
且无法替换执行内核——因为"内核"和"业务"长在一起。

同时你计划引入 LangGraph。若不做边界，接入方式只有一种：把业务判断一起搬进图节点，
届时图定义会变成第二个 `orchestrator.py`。

## 决策

**引入 `Harness` 契约，把「执行」从「判定」里切出来。**
`am-contracts` 定义类型，`am-harness` 提供实现，业务模块只依赖契约。

契约三方法：

```python
class Harness(Protocol):
    name: str
    async def execute(self, call: NodeInvocation) -> NodeResult: ...
    async def resume(self, run_id: str, decision: GateDecision) -> None: ...
    async def recover(self, run_id: str | None = None) -> RecoveryReport: ...
```

## 职责边界（这张表是本次决策的核心）

| 能力 | 归 Harness | 归 domains |
|---|---|---|
| 依赖就绪调度、super-step | ✅ | |
| 并发闸、超时、指数退避 | ✅ | |
| checkpoint、崩溃恢复 | ✅ | |
| 门挂起/唤醒（不占协程） | ✅ | |
| attempt 收据、心跳 | ✅ | |
| **EARS / 编号章节 / 验收条数校验** | | ✅ artifacts |
| **评审 blocker 是否阻塞、返工轮次** | | ✅ meetings |
| **驳回带 target_node 与下游级联重置** | | ✅ gates |
| **失效传播、最小重算集** | | ✅ planning |
| **工件写入与版本号** | | ✅ artifacts |
| **角色提示词与工具集** | | ✅ roles |

一句话判据：**"这段代码换个模型、换个图、换个框架还要不要？"**
要 → domains；不要 → harness。

## 关键取舍

**① 保留 `node_attempts`，不用 checkpoint 替代。**
LangGraph 的 checkpoint 是"图状态快照"，不是"这次尝试谁取消了、谁重试了几次、花了多少 token"。
审计能力必须自有。

**② `resume` 不承担重算。**
LangGraph 的 `interrupt()/Command(resume)` 语义是"从断点继续"，不是"丢弃旧产出重算"。
两者混用会产生"半新半旧的脏状态"。重算走 `invalidate + rerun`，另一条路径。

**③ State 只放指针。**
`RunState` 里是 `run_id / node_key / artifact_kind+version`，不放工件正文。
否则每次 super-step 都把 20KB 文档写进 checkpoint，几周后表就失控。

**④ 图的形状由 planning 编译，不由代码手写。**
模板 JSON → `GraphSpec` → `build_graph()`。这样"换内核"不改流程定义。

## 被否方案

**A. 直接重写：删掉 orchestrator，全量换 LangGraph。**
否决原因：无 A/B 对比基线，无法证明"换完行为等价"。且当前 62 个测试文件里
大量断言依赖现有事件序列，一次性替换等于放弃回归网。

**B. 保留自研，不引入框架。**
否决原因：checkpoint、interrupt、retry_policy、Send 扇出这四件事自研成本远高于接入，
且它们的正确性远比业务逻辑难验证。

**C. 业务逻辑直接写进图节点。**
否决原因：图定义会变成第二个巨型 orchestrator，且业务模块将无法脱离框架单测。

## 后果

**正面**
- domains 可先写、可独立测（有契约即可）；
- 新旧内核可 A/B：同一 `NodeInvocation`，比对事件序列与工件哈希；
- 删旧内核 = 删 `legacy.py` 与 `app/engine`，不是全仓手术。

**负面**
- 多一层适配，调试时多一次跳转（用 `LegacyHarness` 的薄实现把损耗压到最低）；
- `NodeResult` 若设计不足，将来加字段会波及所有实现（故一次性把 `reason_code`、
  `elapsed_s`、`cost_usd` 预留齐）。

## 验收

接 LangGraph 之前必须完成：

1. `Manifest` 表落地，每次 attempt 一条；
2. 3 条黄金用例（正常跑完 / 被驳回一次 / kill -9 后恢复）；
3. `planning` 能输出 `GraphSpec`（不依赖 DB）；
4. 双跑比对工具：同输入下比对两实现的 `(node_key, status, summary, artifact_hash)` 序列。
