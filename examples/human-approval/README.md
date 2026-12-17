# 示例：合并前人工审批（human 模板节点）

本示例覆盖一个真实模板场景：编码任务通过评审后、合入 `project/main` 之前，run 停在 `waiting_human`，由人通过 `control/` 文件或页面服务决定同意、拒绝或补充信息；超时策略可以自动执行默认动作或升级给其他角色。

## 配置

`se.toml` 开启 `[human]`，默认在 `coding.v1` / `test-code.v1` 的 review 决策通过之后、merge 之前插入 `N_human_merge`：

```toml
[human]
enabled = true
playbooks = ["coding.v1", "test-code.v1"]
approval_type = "approval"
materials = ["diff", "design_section", "review"]
actions = ["approve", "reject", "supplement"]
allowed_roles = ["operator", "reviewer"]
timeout_s = 3600.0
on_timeout = "escalate"
default_action = "reject"
escalate_roles = ["lead"]
```

默认配置（不写 `[human]` 或 `enabled = false`）不改变旧模板：生成的 `graph.json` 与 v1 逐项一致，旧 run 的模板不受影响。

## 运行

在仓库根用公开入口加载示例配置（离线 PlanningExecutor）：

```python
from pathlib import Path
from se.config import load_config
from se.orchestrator import Orchestrator
from se.runtime import PlanningExecutor

config = load_config("examples/human-approval/se.toml")
orch = Orchestrator(
    "runs",
    config=config,
    executor=...,  # 你的 CLI carrier（测试可用本地假执行器）
    direct_executor=PlanningExecutor(),
    doc_verify=PlanningExecutor.verify,
    probe=...,
)
run_dir = orch.run_to_completion("demo", wait_for_control=True)
```

真实 CLI 可在 `se.toml` 中保留项目默认 `[harness]` 配置；把本示例的 `[human]` 节合入后执行 `uv run se run --idea "..."`（CLI 自动使用常驻模式）。

## 人工操作

run 到达 human 节点后 `state.json` 出现：

```json
{
  "status": "waiting_human",
  "tasks": [{"id": "T1.1", "status": "WAITING_HUMAN"}],
  "human": {
    "requests": [{
      "request_id": "T1.1-a1-N_human_merge",
      "task_id": "T1.1",
      "node_id": "N_human_merge",
      "status": "waiting",
      "actions": ["approve", "reject", "supplement"],
      "allowed_roles": ["operator", "reviewer"],
      "materials": [{"type": "diff", "ref": "diff", "content": "..."}],
      "deadline_at": "2026-12-16T01:00:00Z"
    }]
  }
}
```

把下列命令文件（`<uuid>.json` 可换任意文件名）放进 `runs/<run-id>/control/`：

- 同意：`control-approve.json`

  ```json
  {"type":"resolve-human","task_id":"T1.1","node_id":"N_human_merge","action":"approve","reason":"reviewed diff","role":"operator","actor":"alice"}
  ```

- 拒绝：`control-reject.json`

  ```json
  {"type":"resolve-human","task_id":"T1.1","node_id":"N_human_merge","action":"reject","reason":"missing migration","role":"operator"}
  ```

- 补充信息：`control-supplement.json`

  ```json
  {"type":"resolve-human","task_id":"T1.1","node_id":"N_human_merge","action":"supplement","reason":"add acceptance note","role":"operator","input":"接受当前实现，但需记录遗留风险"}
  ```

同意 / 补充信息后编排器完成 `--no-ff` merge、写入 changelog、任务 DONE、run completed 并封存；拒绝使任务 FAILED、下游 BLOCKED、run failed 封存且不产生 merge/changelog。命令处理完成移入 `control/done/`；被拒命令与原因进 `control/rejected/`：

- `INVALID_COMMAND`：JSON 字段缺失/非法；
- `NOT_WAITING_HUMAN`：无匹配 pending 请求；
- `ACTION_NOT_ALLOWED`：action 不在节点 `actions`；
- `ROLE_NOT_ALLOWED`：role 不在 `allowed_roles`；
- `TASK_RUNNING`：该任务存在 RUNNING 票。

## 超时与升级

本示例 `timeout_s = 3600`、`on_timeout = "escalate"`、`escalate_roles = ["lead"]`、`default_action = "reject"`：首次超时发出 `human_node_timeout(action="escalate")`，把 `lead` 加入 `allowed_roles` 并重置超时窗口；再次超时按 `default_action` 自动 reject。若设 `on_timeout = "default"`，首次超时直接按 `default_action` 收口（`human_node_resolved` 的 `role="timeout"`、`via="timeout"`）。

## UI

启动页面服务：

```bash
npm --prefix src/ui run build
npm --prefix src/ui run serve -- --run <run-id>
```

打开 `http://127.0.0.1:4173` 可看到 `status: waiting_human`、pending 人工请求的展示材料、允许操作、角色选择与 `reason` / `input` 表单，以及 `human_node_waiting` / `human_node_resolved` / `human_node_timeout` 事件时间线与被拒命令原因。
