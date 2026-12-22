# D · 编排器

> 状态：**已定稿（2026-12-11）**；D1–D9 → [DECISIONS.md](DECISIONS.md) D-042 ~ D-059；独立 spec：[spec-orchestrator.md](spec-orchestrator.md)
> 上游：[B-runtime.md](B-runtime.md)（载体）｜ 同层：[E-execution.md](E-execution.md)（谁干活）
> 下游：F（渲染什么）、C（task/test/review 的字段）

## 0. 本域要回答的问题

1. Twin Graph 的 JSON 到底长什么样？
2. 图和状态谁说了算：LLM 生成一次就冻结，还是运行时可变？
3. 依赖满足后怎么派发，并发多少，怎么防踩踏？
4. 失败后怎么返工（重写还是打补丁），几次熔断？
5. 怎么防漂移（越权改文件、自称完成但没测过）？

## 1. 素材

### 五种节点 — L29-31
Agent 节点（智能推理）｜ Tool / 执行节点 ｜ Router / Control 节点（逻辑）｜ Data / State 节点 ｜ Human-in-the-loop 节点。

### 节点 · 边 · 状态 — L607-609
用节点执行具体动作，用边控制逻辑流向，用状态传递数据。

### Twin Graph（双子图） — L615-702
- **左：Task Graph（业务视图）** — 按 Phase 与 Module 分组，含 id、name、status（TODO / IN_PROGRESS / DONE）。
  > 素材三值仅示意；v1 任务状态取 G-56 的 7 值，由编排器派生并写入 `state.json.tasks[].status`（D-046；A7）。
- **右：Logic Graph（控制流视图）** — 底层状态机，节点类型：`PASSNODE`（开始 / 结束 / 流转）、`VERIFYNODE`（输入规格校验）、`GATESNODE`（质量门控，Lint / Test）、`DECISIONNODE`（条件分流 PASS / FAIL）、`RESTORENODE`（回滚，触发 git reset 或重构）。
- 边：支持条件分支（`condition: "PASS"` / `"FAIL"`）。
- 关联：业务任务节点用 `linked_logic_node` 指向右图对应节点。
- 三条落地建议：别让大模型一次性全写，按"先 JSON 结构 → 再画图 → 最后 Controller"三步走；界面大概率是 React Flow 或 X6；核心不在画图，在数据驱动——JSON 能准确表达状态、依赖、门控规则，系统就成功 80%。

### Agent 藏在节点后面 — L704-792
- 图上的方块不是 agent，是"岗位 / 动作"：`RESTORE (DEV)` → 唤醒 Coder / Fixer 重写；`JQA Audit` → Junior-QA（原文示例挂豆包模型）；`SQA Review` → Senior-QA（更强模型做 Rubric 审查）。
- QA 梯队：`Pre-QA Selfcheck`（编码后自带 Linter）→ `JQA Audit`（初级探针）→ `SQA Review`（Rubric 深审）。
- agent 之间不直接聊天：JQA 只把结论变成 PASS / FAIL 交给 `DECISIONNODE`，`DECISIONNODE` 再路由到 `RESTORE (DEV)`。
- 结论：**节点是固定的流程规则，agent 是可随时替换的算力资源**。
> **已被 D-030 / A12 修正**：`JQA Audit` 是工具节点名，不是角色；`Junior-QA` / `Senior-QA` 只是岗位别名，v1 角色固定 7 个。F 不得照抄素材岗位名。

### 流程与资源分离 — L794-802
Twin Graph 管流程（定规矩），Team Configuration 管资源（配大脑：角色 / 模型 / Prompt / 可用工具，存在 DB 或 JSON 里）。绝不能把流程和模型写死在一起。

### 返工 loop — L462-482
四步：
1. **拦截与阻断**：测试退出码非 0，或 Reviewer 返回 `{status: "NOT_CONFIRMED", evidence: ...}`。
2. **打包"犯罪现场"**：只打包三样——原始任务、代码 diff、错误证据。不给整个项目。
3. **指派 Fixer**（或唤醒原 Coder）：prompt 形如"你执行 T2.1.1 时交的代码没通过测试，这是报错日志，这是 Reviewer 意见，请修复"。
4. **验证与重试上限**：必须设上限（如 3 次）。超了强制打 `needs_human`，暂停并报警——绝不让 agent 死循环烧 token。
- 原则（L464）：对模型来说**重构比修改快**，所以倾向回滚重写而不是打补丁。

### Controller 防漂移四招 — L495-543
1. **边界锁死**：派发时明确"你只能改 `src/login.py`"，写了别的立刻中断报错。靠 task 的 `design-section` 限制上下文与权限。
2. **周期性状态对齐**：每跑完一步就问"这符合当前节点的验收标准吗"，偏离就重做，或把 design 重新塞回 prompt。
3. **强制熔断**：连续失败 / 达到最大重试 → kill 进程，标 FAILED 或 needs_human。
4. **物理级校验**：只认 `git diff` 和测试退出码，不认"我已经完美修复了所有问题"。

Controller 用**纯代码**写——代码没有幻觉，不会漂移。伪代码（L515-543）：
```
while retry < 3:
    diff = call_coder_agent(task)
    if not is_within_allowed_files(diff, task.allowed_files): return "FAILED_DRIFT"
    r = run_test(task.test_cases)
    if r == "PASSED":
        review = call_reviewer_agent(diff, task.design_section)
        if review.status == "CONFIRMED": return "SUCCESS"
        task.feedback = review.evidence
    else:
        task.feedback = r.error_log
    retry += 1
    git_reset_hard()          # 重置环境，防上下文污染
return "NEEDS_HUMAN"
```

### 颗粒度 — L17-19、L330-332
任务尽可能细；分解颗粒度要细。理由：微上下文绑定——一票只喂它需要的章节和用例，别给全局。

### 协作机制 — L554-605
本域取其中两条：中央调度（只跟 Controller 单线）、契约式接口（交接靠填表不靠说话）。另两条（黑板 / Git）归 B。

### 坐标 PROCESS / LEVEL — L103-109
- **PROCESS**：按什么顺序做——谁先写、谁后测、谁审批。
- **LEVEL**：有多复杂——复合组件需要多 Agent 协作，单文件则不需要。本域拿它来决定"这张票要不要再拆、要不要走多角色流水线"。

## 2. 议程与结论（已结案）

| # | 问题 | 结论 |
|---|---|---|
| D1 | Twin Graph JSON schema：node 必填哪些字段 | **已定 → D-043 / D-044 / D-045**：代码生成模板 + 任务项；封闭节点 / 边 / 任务字段；`allowed-files` 由 Planner 写入 `task.md` |
| D2 | 图和状态的冻结时机 | **已定 → D-043**：代码生成；两段式冻结（run 初始化冻结模板 + 规划任务项，`task.md` 校验后追加 coding 任务项并封存） |
| D3 | 任务状态取值集；与文档六态是一套还是两套 | **已定 → D-046**：票 7 值、run 5 值、任务状态派生 7 值并由编排器写入 `tasks[].status`；文档状态 `doc:` 独立（取值由 D-061 改为三态） |
| D4 | 返工策略：重构重写 vs 打补丁 | **已定 → D-052 / D-056**：一律干净重写；最后一次失败进只读隔离区供裁决 |
| D5 | 熔断阈值：每票 / 每 gate / 连续失败 | **已定 → D-053**：每任务项 3 次；门不单独计次；单个 `NEEDS_HUMAN` 局部阻塞；2 个同时 → 全局 `paused` |
| D6 | 并发上限、互斥粒度 | **已定 → D-011**（B 域）：编码 3 槽 + `allowed_files` 互斥；文档票独立限流 |
| D7 | 谁决定"下一票是什么" | **已定 → D-047**：纯代码确定性调度；LLM 不选票 |
| D8 | HITL 闸门放哪几个节点 | **已定 → D-054**：运行中唯一强制 HITL 是 `needs_human` 裁决 |
| D9 | 重试时的上下文 | **已定 → D-055**：角色正常切片 + `prior_diff` / `prior_evidence` |

## 3. 已定要点（权威在 DECISIONS.md）

- 运行层分两层：**任务项**（业务 / 验收 / 回滚单位）与**票**（一次执行器调用）；任务项按剧本展开成票链。（D-042）
- `graph.json` 由代码生成，**两段式冻结**：run 初始化冻结模板 + 规划任务项；`task.md` 校验后一次性追加 coding 任务项并封存。（D-043）
- `graph.json` 只含 `workflow`（nodes / edges / playbooks）、`tasks[]` 与冻结元数据；节点类型封闭词表；运行时状态只进 `state.json`。（D-044）
- `allowed-files` 由 Planner 写进 `task.md`；编码票缺它即 `task.md` 校验失败。（D-045）
- 票状态 7 值沿用 spec-runtime；run 状态 5 值；任务状态由编排器派生并写入 `state.json.tasks[].status` 派生视图（A7）；文档状态 `doc:` 独立，v1 取三态 `draft/approved/frozen`。（D-046、D-061）
- 纯代码确定性调度；`phase` 只是分组；ready 空但有未终结任务 → `needs_human`。（D-047）
- 运行时不拆任务项；`task.md` 颗粒度即最终颗粒度。（D-048）
- 规划 playbook：`discussion → proposal → requirement → spec → {design, test} → task`；proposal 每次产出。（D-049、D-051）
- 讨论是原子子 playbook，内部循环；外层图保持 DAG。（D-050）
- 返工一律干净重写；每任务项 3 次；单个 `NEEDS_HUMAN` 只阻塞下游；2 个同时 → `paused`。（D-052、D-053）
- 运行中唯一强制 HITL 是 `needs_human` 裁决；不设 proposal / 合并前审批。（D-054）
- 返工输入 = 正常切片 + `prior_diff` / `prior_evidence`；最后一次失败进只读隔离区供裁决。（D-055、D-056）
- run 状态按“还能不能派活”判定；`completed` 只表示全部成功。（D-057）
- 配置错误：启动期 → `failed`；派发期 → `NEEDS_HUMAN`，不消耗 attempt。（D-058）
- 中断的尝试计入一次失败。（D-059）

## 4. 收尾清单

- [x] D1–D9 → [DECISIONS.md](DECISIONS.md)（D-042 ~ D-059；Q-08 ~ Q-12、Q-14 结案）
- [x] 新术语（任务项 / 票 / 流程模板 / 剧本 / 尝试 / 隔离区 / 两段式冻结 / 任务状态 / 运行状态 / 配置错误 / 人工接受）→ [glossary.md](glossary.md)（G-49 ~ G-59，状态待确认）
- [x] 产出 [spec-orchestrator.md](spec-orchestrator.md)
