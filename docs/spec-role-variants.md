# spec · v2 角色变体与角色包机制（E 域扩展）

> 状态：v2 扩展定稿（2026-12-15）｜ 依据：[DECISIONS.md](DECISIONS.md) D-105、D-106；上游基线：[spec-execution.md](spec-execution.md)（D-023、D-025、D-037、D-040、D-041）、[spec-ui.md](spec-ui.md) §2.3（D-075）
> 兼容原则：v1 根目录 `roles/` 严格保持七个基础角色（`architect`、`coder`、`fixer`、`planner`、`pm`、`reviewer`、`tester`）；未显式开启 `[roles]` 配置时，任何行为与冻结基线零变化。

---

## 1. 目标与边界

1. **核心原则**：在不改核心编排器状态机、调度循环与熔断/隔离判定逻辑的前提下，支持通过独立目录定义**角色变体（G-82）**与**角色包（G-83）**（例如更严格的审查者、语言栈专长编码者、带附加检查清单的领域专家）。
2. **显式 Opt-in**：变体目录独立于 `roles/`（例如 `examples/role-variants/` 或项目自定义目录），由 `se.toml` `[roles]` 显式指定；默认 `variants_dir` 未配置且 `enabled = []`，不默认混入 v1 七个基础角色（D-105）。
3. **不破基线**：已有七角色配置、`tools/verify/ticket_23.py` 冻结 prompt 校验，以及历史已封存 `runs/<run-id>/manifest.json` 快照保持完全兼容。

---

## 2. 目录布局与角色发现

### 2.1 角色包目录结构

角色包是一个独立根目录，下面每个直接子目录对应一个角色变体：

```text
<variants_dir>/
  reviewer-strict/
    role.yaml            # 必填：声明 extends、version 及需要覆盖的字段
    prompt.md            # 可选：replace 或 append 到基础角色提示词
    output.schema.json   # 可选：省略时继承基础角色的 output.schema.json
  coder-python/
    role.yaml
    prompt.md
```

### 2.2 命名与发现规则

- 变体目录名即变体代码 `code`，必须满足 `^[a-z][a-z0-9-]*$`（全小写，防止 Windows 大小写不敏感目录碰撞；D-041）。
- 变体代码**不得**与基础七角色重名（`architect` / `coder` / `fixer` / `planner` / `pm` / `reviewer` / `tester`）。
- 启动发现规则（`se.toml` `[roles]`）：
  - `variants_dir` 未设置：`enabled` 必须为空，仅加载 v1 七角色。
  - `variants_dir` 已设置且 `enabled` 为空：自动发现并严格校验 `variants_dir` 下所有直接子目录；若目录不存在则启动失败。
  - `variants_dir` 已设置且 `enabled` 非空：按 `enabled` 显式清单加载指定变体；声明了不存在或重复的变体名即启动失败。

---

## 3. `role.yaml` 继承、合并与兼容性校验

变体 `role.yaml` 允许字段集合为 v1 顶层七字段（`executor`、`harness`、`model`、`capabilities`、`inputs`、`outputs`、`skills`）加上四个变体元字段（D-106）：

| 字段 | 必填 | 校验与合并规则 |
|---|---|---|
| `extends` | 是 | 必须直接等于基础七角色之一（单跳基础继承，禁止指向另一个变体或自继承，避免继承链歧义与环） |
| `version` | 是 | 非空语义化版本号字符串（`MAJOR.MINOR.PATCH[-prerelease]`，如 `1.0.0`） |
| `min_se_version` | 否 | 兼容的最低 `se` 版本（同 SemVer 校验）；若高于当前 `se` 版本则启动拒绝 |
| `prompt_mode` | 否 | `replace`（默认）或 `append`；设为 `append` 时同目录必须提供非空 `prompt.md` |
| `executor` | 否 | 默认继承基础角色；若显式声明，必须与基础角色的 `executor` 完全一致，严禁 `direct` ↔ `cli` 跨类改写（D-037） |
| `harness` | 否 | `cli` 变体可覆盖为非空 harness 名（默认继承基础角色）；`direct` 变体禁止声明 `harness` |
| `model` | 否 | 默认继承基础角色 `model`；若覆盖，必须校验与 `executor` 对应的命名空间（`model.direct` 或 `model.cli`） |
| `capabilities` | 否 | 默认继承基础角色能力词表；若显式声明则整体替换并过能力封闭词表校验，`direct` 变体仍必须为 `[]` |
| `inputs` | 否 | 默认继承基础角色切片段；若显式声明则整体替换并过八名封闭词表与字段校验 |
| `outputs` | 否 | 默认继承基础角色产物类型；若显式声明则整体替换并过封闭产物词表校验 |
| `skills` | 否 | 默认继承基础角色技能列表；若显式声明则校验 `skills/<name>/SKILL.md` 存在性 |

附加文件合并：
- **`prompt.md`**：若缺失，直接继承基础角色 `prompt`（`prompt_mode: replace` 时有效）；若存在，不得为空白；`prompt_mode: append` 时将变体文本追加在基础角色 `prompt` 之后。
- **`output.schema.json`**：若缺失，继承基础角色 schema；若存在，必须是合法 JSON 对象。
- **Fail-fast 启动拒绝**：未知字段、非法 `extends`、`executor` 越权变更、未知切片/产物/能力/技能、非法 `version` 或版本不兼容均在 `load_roles()` / `Orchestrator.start()` 启动阶段抛 `ValueError`，派发前即阻断（D-058）。

---

## 4. 配置开关、图引用与执行流接线

### 4.1 `se.toml` `[roles]` 配置节

```toml
[roles]
variants_dir = "examples/role-variants"
enabled = ["reviewer-strict", "coder-python"]
coding_role = "coder-python"      # 可选：覆盖 coding.v1 / test-code.v1 初始执行节点角色
rework_role = "fixer"             # 可选：覆盖 rework 返工节点角色
review_role = "reviewer-strict"   # 可选：覆盖 N_review 审查节点角色
```

全部字段均默认未启用（`variants_dir = None`、`enabled = []`、`*_role = None`），对 v1 运行零影响。

### 4.2 图与 Playbook / 票级引用

1. **图冻结（`GraphBuilder`）**：初始化 `workflow` 时，若配置了 `role_overrides`（来自 `[roles]` 的 `coding_role` / `rework_role` / `review_role`），则将对应 `N_code` / `N_code_test`、`N_fix` / `N_fix_test`、`N_review` 节点的 `role` 冻结写入 `graph.json`。未覆盖时保持 `coder` / `fixer` / `reviewer`，产物与 v1 逐字节一致。
2. **任务级显式指定**：`GraphBuilder.seal_tasks()` 支持任务可选 `role` 字段（未指定时不写入该键，保持兼容性）；派发器按 `task.role -> entry_node.role -> 默认角色` 顺序解析。
3. **统一解析，不改核心编排器**：
   - `direct` 变体（如 `reviewer-strict`）在 `_run_review()` 中按节点声明角色查找 `self._roles()`，传递变体 `model`、`prompt`、`output_schema`，并在票事件及 `review/<task-id>.md` 的 `author_role` 记录变体名。
   - `cli` 变体（如 `coder-python`）由 `_harness_executor(config)` 与 `_dispatch_coding_attempt()` 传递变体 `capabilities`、`model`、`harness` 与 `prompt`，并在 `changelog.ndjson` 的 `agent_role` 如实记录变体代码。
   - 执行期发现节点或任务引用的角色缺失或 `executor` 不匹配票型时，抛出配置错误或 `DispatchConfigError`，不消耗重试预算。

---

## 5. Manifest 快照与 UI 展示

- **Manifest 快照**：`Orchestrator.start()` 将本次加载的完整角色表（含已启用变体）序列化为 `manifest.json` 的 `roles[]`。每项严格保留 [spec-ui.md](spec-ui.md) §2.3 冻结字段 `role` / `model` / `executor`（D-075），并为变体额外附加可选字段 `extends` / `version` / `harness` / `capabilities`。
- **只读 UI 展示**：本地 UI 从 `/data/manifest.json` 只读渲染 `roles[]`（含基础角色与变体的 `role`、`executor`、`model`，以及变体的 `extends` / `version`），不在前端推断或回读 `roles/` 文件系统。
- **隔离保证**：已封存 run 只读自己的 `manifest.json` 快照，后续增删变体不会回溯影响历史 run。

---

## 6. 示例与验证入口

- 仓库提供最小示例角色包 `examples/role-variants/`（不默认开启）：
  - `reviewer-strict`（继承 `reviewer`，`version: "1.0.0"`，`prompt_mode: append`）
  - `coder-python`（继承 `coder`，`version: "1.0.0"`，展示 CLI 变体声明与独立 `prompt.md`）
- 启动与运行期校验覆盖：
  - `se.roles.load_roles(variants_root=..., enabled_variants=...)` 单元测试（继承/覆盖、负面拒绝、`ticket_23.py` 兼容）
  - 通过 `Orchestrator` / `se run` 实际执行包含角色变体的 `review` 票与 `coding` 票端到端集成测试。
