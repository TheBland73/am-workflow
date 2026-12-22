# ADR-143 · v2 MCP 接入：角色配置、工具治理与服务器生命周期

- 状态：accepted
- 日期：2026-12-22
- 关联：Issue #143、D-004、D-010、D-012、D-025、D-029、D-041、D-058、D-092、D-108
- 范围：`src/se/mcp/`（领域包 G-72，公开 API 仅在包根 `__init__.py`）、`src/se/roles/_internal/loader.py`、`src/se/orchestrator/_internal/orchestrator.py`、`src/se/__init__.py`、`tests/unit/test_mcp.py`、`tests/fixtures/mock_mcp_server.py`
- 取代：D-029 的「不接 MCP / 保留空 `mcp:` 字段」段、D-041 的「MCP 恒空且删除独立 `mcp:` 字段」段（其余条款仍有效）

## 1. 背景与约束

v1 按 D-029 / D-041 不接任何 MCP server：能力词表里只有 `mcp:<name>` 词条，`role.yaml` 不承载 server 配置，运行时不启动 server。Issue #143 要求在 v2 接入 MCP，并交付角色配置契约、适配器注册与版本锁定、权限边界、本地 server 生命周期、密钥隔离、manifest/events 观测，全部离线可测。

硬约束：

- **v1 零影响**：未配置 `mcp:` 的既有 `roles/*/role.yaml` 与 v1 `se run` 路径行为、事件序列、`state.json` 键集完全不变；所有既有测试必须 100% 通过。
- **不引入新依赖**：本地 stdio server 用 Python 标准库（`subprocess` / `threading` / `json` / `queue`）实现 JSON-RPC 2.0 客户端；Windows 进程树用已有 `psutil` + job object，POSIX 用 process group。
- **不联网、不依赖外部账号**：测试只用 `tests/fixtures/mock_mcp_server.py` 本地 stdio mock server。
- **单写者与封存只读**：MCP 审计事件只追加到 run 的 `events.jsonl`，manifest 快照只在 run 启动时写；`manifest.sealed_at` 非空后拒绝一切 MCP 调用与事件写入（G-35 / D-086）。
- **配置错误启动即拒绝**：未知 / 未授权的 MCP server 在角色加载期或 gateway 构造期显式拒绝（D-058），不静默忽略。

## 2. 配置契约（`role.yaml.mcp`）

`mcp:` 是 `role.yaml` 的可选顶层字段；缺省等价于空 server 集合。未知字段、未知枚举、未知传输适配器一律拒绝。

```yaml
executor: cli
capabilities:
  - fs:read
  - fs:write
  - shell
  - mcp:mock                       # 必须与本角色 mcp.servers 一一对应
mcp:
  servers:
    - name: mock                   # 小写 [a-z0-9_-]；= mcp:<name> 的 <name>
      transport: stdio             # 必须是已注册的传输适配器
      command: [python, server.py] # 非空字符串或字符串数组
      args: []                     # 仅字符串 command 可配
      version: "1.0.0"            # 版本锁定（必填）
      tools: ["echo"]             # 可选：角色级工具白名单；空/缺省 = 该 server 全部已发现工具
      resources: ["mock://echo"]  # 可选：角色级资源 URI 白名单；空/缺省 = 该 server 全部已发现资源
      timeout_s: 20                # 必填正数（缺省 20）
      env:                        # 可选：只能写 env:<HOST_VAR> 引用，禁止明文
        MOCK_TOKEN: env:MCP_TEST_SECRET
```

字段规则：

| 字段 | 必填 | 规则 |
|---|---|---|
| `name` | 是 | 小写 `[a-z0-9][a-z0-9_-]*`，同角色内不得重复；跨角色同名 server 定义必须一致 |
| `transport` | 否 | 缺省 `stdio`；启动前必须已注册到传输适配器注册表 |
| `command` | 是 | 非空字符串或非空字符串数组（argv）；空串、空数组拒绝 |
| `args` | 否 | 字符串数组；只能与字符串 `command` 一起用，未知组合拒绝 |
| `version` | 是 | 非空字符串；与 server `initialize` 返回的 `serverInfo.version` 必须完全相等 |
| `tools` | 否 | 工具名数组，去重；空集或缺省表示该 server 全部已发现工具 |
| `resources` | 否 | 资源 URI 数组，去重；空集或缺省表示该 server 全部已发现资源 |
| `timeout_s` | 否 | 正数（`0` 非法），单次请求（initialize / tools/list / resources/list / tools/call / resources/read / ping）上限 |
| `env` | 否 | 映射 `子进程变量名 -> env:<HOST_VAR>`；任何明文值在加载期拒绝 |

**双向显式授权**：

1. `capabilities` 里的 `mcp:<name>` 必须能在本角色 `mcp.servers[].name` 找到；否则启动拒绝（未配置 / 未知 server）。
2. `mcp.servers[].name` 必须出现在本角色 `capabilities` 的 `mcp:<name>` 词条中；否则启动拒绝（未授权 server）。
3. `direct` 角色按 D-041 `capabilities` 必须为 `[]`，因此不能携带 MCP server。
4. 角色间对同名 server 给出不同配置 → gateway 构造期 `McpConfigError`（配置冲突）。

**适配器注册与版本锁定**：

- 传输适配器注册表 `register_mcp_adapter(name, factory)` / `registered_mcp_adapters()`；`stdio` 由包根导入时注册。未知传输在 `parse_mcp_server` 阶段即 `McpConfigError`。
- 工厂签名 `(McpServerSpec) -> McpConnection`；连接对象实现 `start` / `list_tools` / `call_tool` / `ping` / `stop` 与 `pid` 属性。
- 协议版本固定为 MCP `2024-11-05`（`PROTOCOL_VERSION`，stdio 传输：一行一条 JSON-RPC 2.0 消息，无内嵌换行）。
- 版本锁定失败（`serverInfo.version` 缺失或不等于 `version`）→ `McpVersionError`，server 被停止并记 `mcp_server_failed`（`phase: "version"`）。

## 3. 权限边界与工具治理

- **角色级**：`capabilities` 的 `mcp:<name>` 授予该 server；`mcp.servers[].tools` 非空时进一步限制为白名单工具名。
- **ticket 级**：ticket 可选字段 `mcp_tools`（`mcp:<server>.<tool>` 限定名数组，或可唯一解析的裸工具名）只能**收窄**角色授权，不能扩大授权。缺省 / `null` 表示不额外收窄；显式空数组表示拒绝全部 MCP 工具。资源侧对称：ticket 可选 `mcp_resources`（URI 或 `mcp:<server>#<uri>` 数组）只收窄资源读取。跨出角色白名单或 ticket 边界的调用直接拒绝并记 `mcp_call_denied`，抛 `McpPermissionError`。
- **调用入口**：`se.mcp.McpGateway.call_tool(role_code, tool, arguments, ticket=...)`、`read_resource(role_code, uri, ticket=...)`；编排器内通过 `Orchestrator.call_mcp_tool(...)` 调用工具，并在返程前把审计事件落盘。
- **发现**：`start_all()` 对每个唯一配置的 server 做 `initialize` + `tools/list` + `resources/list`（server 不支持资源时 `resources/list` 返回协议错误按空集处理），结果缓存在 gateway；`tools_for(role_code)` / `resources_for(role_code)` 返回该角色可见的 `McpTool` / `McpResource`（含限定名 `id`）。
- **未知 server / 未授权 server / 未授权工具**：一律拒绝，不尝试降级或猜测；未知角色拒绝。
- **server 不可用**：工具已发现但连接已崩溃 / 启动失败 → `McpStartError` 并记 `mcp_tool_failed`（`error_kind: "server_unavailable"`），不挂死调用方。

## 4. 生命周期与异常处理

- **启动**：`Orchestrator.start()` 加载角色快照 → 把 MCP 配置快照写入 `manifest.json.mcp` → 若存在 server 则构造 `McpGateway` 并 `start_all()`（单次启动每个唯一 server，跨角色共享连接）→ 把启动 / 发现 / 失败审计事件写入 `events.jsonl`。单个 server 启动失败**不中断整个 run**，只标记该 server 不可用并审计。
- **健康检查**：`McpGateway.health_check()` 对每个已连接 server 发 `ping`；失败 / 进程已退出 → 停止连接、标记失败、记 `mcp_server_crashed` 或 `mcp_server_failed`。
- **停止**：`run_to_completion()` 在所有正常出口调用 `_stop_mcp_events()` / `_stop_and_persist_mcp()`，并在包装层 `finally` 兜底 `_cleanup_mcp()`；`_fail()` 在写 `run_failed` 前停止并收集事件。停止时会先杀进程树再释放句柄，`stop_all()` 幂等。
- **超时**：任何 JSON-RPC 请求在 `timeout_s` 内无匹配响应 → 杀整棵进程树（Windows job object / POSIX `killpg` / `psutil` 递归兜底），有界 `wait`，抛 `McpTimeoutError`，记 `mcp_server_timeout` + `mcp_tool_called(ok:false)` + `mcp_tool_failed`。调用方最坏等待 `timeout_s + 常数`，不会挂死。
- **中途崩溃**：stdout EOF / 管道断开 / 进程退出 → `McpCrashError`，回收连接并标记失败，记 `mcp_server_crashed`；后续调用返回 `server_unavailable`，`restart_server(name)` 可显式重启。
- **工具错误**：JSON-RPC error → `McpProtocolError`；`result.isError == true` → `McpToolError`。二者都记 `mcp_tool_failed`，server 保持存活可继续调用（超时 / 崩溃则按上条回收）。
- **资源清理**：stdin/stdout/stderr 在停止时关闭；读取线程为 daemon；进程树杀灭后有界等待，无孤儿进程；`McpGateway` 支持上下文管理器。
- **无自动无限重试**：启动失败与工具失败不进入隐藏重试循环；由调用方 / 编排器现有尝试与熔断机制决定后续动作。
- **v1 兼容**：未配置 `mcp:` 时 `start()` 不创建任何子进程、不写任何 MCP 事件；`state.json` 键集不变；manifest 只增补 `mcp` 空快照字段。

## 5. 命名冲突检测与优先级规则

- MCP 工具限定名固定为 `mcp:<server>.<tool>`（server 名不含 `.`；工具名 `[A-Za-z0-9_.-]+`）。裸工具名只有在角色已授权工具中**唯一**匹配时才解析到 MCP；多台 server 同名时拒绝并提示使用限定名（`McpConfigError`）。
- 解析入口 `resolve_tool_reference(reference, *, skills, mcp_tools, builtin_tools)`，优先级固定为：
  1. 显式 `mcp:...` 只命中 MCP 命名空间；未授权 / 不存在直接拒绝；
  2. 显式 `skill:...` 只命中 skill 命名空间；
  3. 裸名：**内置工具（harness 能力映射）> skill > 唯一 MCP 工具**；都不命中则拒绝。
- skill 名称限制为小写 `[a-z0-9][a-z0-9_-]*`（`validate_skill_name`），不能含 `:` / `.` / 路径分隔符，因此无法伪造 `mcp:` 命名空间；角色内重复 server 名、重复工具白名单项、server 间同名不同配置均在加载 / 构造期拒绝。
- MCP 工具永远不会覆盖内置能力映射（`fs:read` / `fs:write` / `shell` -> Claude `--allowedTools`）；`capabilities_to_claude_args` 仍按 v1 拒绝 `mcp:` 词条，`se.run` 在映射前过滤 MCP 词条，由 gateway 单独治理。

## 6. 观测、快照与密钥隔离

### manifest 快照（run 启动时一次写入）

```json
"mcp": {
  "protocol_version": "2024-11-05",
  "servers": [
    {"name": "mock", "transport": "stdio", "command": ["python", "..."],
     "version": "1.0.0", "tools": ["echo"], "timeout_s": 20.0,
     "env": {"MOCK_TOKEN": "env:MCP_TEST_SECRET"}}
  ],
  "versions": {"mock": "1.0.0"},
  "roles": {"coder": ["mock"]}
}
```

- `servers` 是 secret-free 公开形态：`env` 只保留 `env:<VAR>` 引用名，**不包含解析后的值**；`versions` 是版本锁定值；`roles` 是角色 → 授权 server 列表。manifest 启动后再改 `role.yaml` 不影响本 run（D-041 快照语义）。

### 审计事件（`events.jsonl`，只追加）

| 事件 | 触发 | 关键字段 |
|---|---|---|
| `mcp_server_started` | initialize + version 校验 + tools/list 成功 | `server`、`transport`、`version`、`pid`、`tool_count` |
| `mcp_tools_discovered` | 发现完成 | `server`、`tools`（限定名数组） |
| `mcp_resources_discovered` | 资源发现完成 | `server`、`resources`（限定名数组） |
| `mcp_server_failed` | 启动 / 版本校验 / ping 失败 | `server`、`transport`、`phase`、`error_kind`、`reason` |
| `mcp_server_timeout` | 请求超时并杀树 | `server`、`tool`、`timeout_s` |
| `mcp_server_crashed` | 中途退出 / 管道断开 | `server`、`tool`、`pid`、`reason` |
| `mcp_server_stopped` | 正常停止 | `server` |
| `mcp_tool_called` | 每次实际调用（成功或失败） | `role`、`ticket_id`、`tool`、`server`、`ok`、`argument_keys`、`duration_ms` |
| `mcp_tool_failed` | 工具错误 / 超时 / 崩溃 / server 不可用 | `role`、`ticket_id`、`tool`、`server`、`error_kind`、`reason` |
| `mcp_resource_read` | 资源读取成功摘要 | `role`、`ticket_id`、`resource`、`uri`、`server`、`ok`、`duration_ms` |
| `mcp_resource_failed` | 资源读取失败 / server 不可用 | `role`、`ticket_id`、`resource`、`uri`、`server`、`error_kind`、`reason` |
| `mcp_call_denied` | 越权 / 未知 / ticket 边界拒绝 | `role`、`ticket_id`、`tool` 或 `resource`、`reason` |
| `mcp_config_rejected` | 启动期 MCP 配置被拒绝 | `reason`（随 `run_failed` 一起封存） |

### 密钥隔离

- 角色配置的 `env` 只接受 `env:<HOST_VAR>` 引用；字面量在 `parse_mcp_server` 阶段拒绝，密钥不进入 `role.yaml` 快照与 manifest。
- 解析后的值只注入 MCP 子进程环境；stderr 尾部与异常 `reason` 在记录前用 `***` 替换所有已知密钥值；事件只记 `argument_keys`，不记参数值；`McpToolResult` 返回给调用方但不落事件 / manifest。
- `manifest.sealed_at` 非空后 `call_mcp_tool` 直接抛错且不写任何文件；`_persist_mcp_event_list` 也再次检查封存门。

## 7. 异常处理映射

| 场景 | 抛出 | 审计事件 | 资源处理 |
|---|---|---|---|
| 未知 / 未授权 server / 未知传输 / 非法字段 | `McpConfigError`（加载期 `ValueError`） | 启动期写 `mcp_config_rejected` | 不创建子进程 |
| server 无法启动 / 启动超时 / 版本不符 | `McpStartError` / `McpTimeoutError` / `McpVersionError` | `mcp_server_failed`（phase start/version） | 已建连接立即 `stop()` |
| 工具越权 / ticket 收窄拒绝 | `McpPermissionError` | `mcp_call_denied` | 不发起调用 |
| 工具返回 `isError` / JSON-RPC error | `McpToolError` / `McpProtocolError` | `mcp_tool_failed` | server 保持可用 |
| 调用超时 | `McpTimeoutError` | `mcp_server_timeout` + `mcp_tool_failed` | 杀进程树、标记不可用 |
| 调用中途崩溃 | `McpCrashError` | `mcp_server_crashed` + `mcp_tool_failed` | 回收进程、标记不可用 |
| 封存后调用 | `RuntimeError` | 不写 | 拒绝，保持只读 |

## 8. 放弃方案

1. **把 MCP server 配置放进 `capabilities` 的单个词条或全局 `se.toml`**：`capabilities` 是权限词表不是 server 定义；全局配置无法按角色差异化授权与快照，违背 D-041 的单一 `role.yaml` 契约。
2. **直接让 CLI agent 自带 MCP 配置（如 `--mcp-config`）而不做编排器侧治理**：权限边界、版本锁定、事件审计与密钥隔离都不可观测，也无法在无 harness 的 direct 路径复用。
3. **未知 / 未授权 server 静默忽略**：配置漂移会变成"看起来跑通但工具没了"，违反 D-041 未知字段启动拒绝与 D-058 配置错误语义。
4. **启动失败 / 超时后无限重启或阻塞等待**：会让编排器挂死并放大资源泄漏；明确采用有界超时 + 进程树杀灭 + 标记不可用 + 显式 `restart_server`。
5. **把 `env` 明文写进 `role.yaml` 或事件**：密钥会进入 git 与 run 快照；改为 `env:VAR` 引用 + 记录前脱敏。
6. **引入第三方 MCP SDK / 常驻守护进程**：增加依赖与进程生命周期面，违背离线可测与 D-014 闭集；最小 JSON-RPC stdio 客户端足够。

## 9. 验收与测试映射

| 验收项 | 离线测试（`tests/unit/test_mcp.py`） |
|---|---|
| 角色配置发现并调用本地 mock stdio MCP 工具 | `test_role_config_loads_mcp_and_snapshot_contains_no_secret`、`test_gateway_discovers_and_calls_local_stdio_tools` |
| 越权调用 / 未知或未授权 server 拒绝并产生审计事件 | `test_unknown_and_unauthorized_mcp_servers_are_rejected`、`test_role_allowlist_and_ticket_boundary_are_enforced`、`test_orchestrator_rejected_mcp_config_leaves_audit_event` |
| 超时 / 返回错误 / 启动失败 / 中途崩溃不挂死、清理资源并审计 | `test_start_failure_and_version_lock_failure_do_not_hang`、`test_start_timeout_returns_and_cleans_up`、`test_tool_error_is_audited_and_server_stays_alive`、`test_tool_timeout_kills_process_tree_and_is_audited`、`test_mid_call_crash_is_audited_and_reaped` |
| 配置快照、版本锁定、命名冲突 / 优先级规则 | `test_adapter_registration_is_explicit_and_persistent`、`test_tool_reference_priority_and_conflicts`、`test_duplicate_server_names_are_rejected`、`test_skill_names_cannot_shadow_mcp_namespace`、`test_orchestrator_snapshots_mcp_and_audits_tool_calls` |
| 资源发现与权限边界 | `test_resource_discovery_and_permission_boundaries` |
| 密钥隔离（日志 / events / manifest） | `test_secret_never_leaks_into_events`、`test_orchestrator_snapshots_mcp_and_audits_tool_calls` |
| 封存 run 只读、v1 未启用 MCP 零影响 | `test_orchestrator_snapshots_mcp_and_audits_tool_calls`（封存后拒绝且 `events.jsonl` 字节不变）＋全量既有回归 |
