# Harness 适配器指南（如何新增 harness 与四条接入验收）

> 状态：现行（2026-12-17，D-105 ~ D-108 / #153）｜ 实现：`src/se/runtime/_internal/harness_registry.py` + `capabilities.py`
> 公开入口：`se.runtime.harness_names()`、`se.runtime.capabilities_to_harness_args()`、`se.runtime.HarnessError`、`se.runtime.CliAgentExecutor.preflight()`
> 上游：[spec-runtime.md](spec-runtime.md) §4.1（执行载体）、[spec-execution.md](spec-execution.md)（harness / 能力）、[spec-infra.md](spec-infra.md) §1.3（配置）

本指南回答四件事：① 当前注册了哪些 CLI harness、各用什么参数；② 加入一个新 harness 要改什么；③ 接入前的**四条验收清单**怎么逐条验；④ 安装/版本前检、错误分类与版本记录写在哪。

---

## 1. 什么算 harness

**harness**（G-75）是 CLI 角色实际接入的命令行 agent 工具名（`claude` / `pi` / `dsh`）。一个已注册 harness 由一条 `HarnessSpec` 描述，**它的全部差异都在注册表里**：

| HarnessSpec 字段 | 作用 |
|---|---|
| `name` / `bin_key` / `args_key` | 注册名；`[harness]` 里 `<bin_key>`（可执行文件）与 `<args_key>`（追加 argv） |
| `headless_args` | 该 harness 的非交互/结构化输出旗标（放在 operator `*_args` 之前） |
| `capability_args` | 中立能力 → 原生参数（`capabilities.py` 的 mapper） |
| `model_flag` | 传角色 `model.cli` 的旗标（`--model`）；`None` 表示 harness 无模型旗标（dsh） |
| `parse_stdout` | 没有 `result.json` 时从 stdout 提取统一信封（D-026） |
| `version_args` / `min_version` / `min_version_text` | `--version` 探测与最低兼容版本（G-85） |
| `scrub_env` | 不得泄漏给子进程的宿主环境变量（叠加在全局 `BASE_SCRUBBED_ENV` 上） |
| `run_args(log_dir, command)` | 每票运行期追加参数：日志/session/结果目录（pi 的 `--session-dir`、dsh 的 `--add-dir`） |
| `note` | 约定说明（升级、兼容边界） |

执行载体（`CliAgentExecutor`）只做三件事：按注册表拼 argv、把输入包写到 `logs/<ticket>/input.json` 并喂给 stdin、收集 stdout/stderr/`result.json` 并解析统一信封；**不按 harness 名写 if 分支**。新增 harness = 加一条 spec + 一个能力 mapper + 测试/文档，不改编排器（D-010 / D-105）。

---

## 2. 当前已注册适配器（2026-12-17 基线）

| 项 | `claude` | `pi` | `dsh` |
|---|---|---|---|
| 配置键 | `harness.claude_bin` / `claude_args` | `harness.pi_bin` / `pi_args` | `harness.dsh_bin` / `dsh_args` |
| headless argv（注册旗标） | `-p --output-format json --permission-mode acceptEdits` | `-p --mode json --no-mcp` | `--profile headless --json --approval-policy never` |
| 提示词投递 | stdin（`\n\n` 后为 `input.json` 内容） | 同左 | 同左 |
| 模型 | `--model <role.model.cli>`；`claude_args` 已含 `--model` 时以 operator 为准 | 同左 | **不注入**（模型由 DSH profile 决定，无 `--model` 旗标） |
| 能力映射（D-025 / D-106） | `fs:read`→`--allowedTools Read,Glob,Grep`；`fs:write`→`Write,Edit,NotebookEdit`；`shell`→`Bash`；空→无 | `fs:read`→`read`；`fs:write`→`write,edit`；`shell`→`bash`；合并 `--tools read,write,edit,bash`；空→`--no-tools` | 含 `fs:write` 或 `shell`→`--permission-mode workspace-write`；否则→`read-only` |
| 版本探测 / 最低兼容版本 | `--version` ≥ **2.0.0** | `--version` ≥ **1.8.0**（本机验证 1.8.0） | `--version` ≥ **0.3.0**（本机验证 0.3.0-rc.3） |
| 运行期附加参数 | 无 | `--session-dir <logs>/<ticket>/pi-session`（operator 已给 `--session-dir` 或 `--no-session` 时不再加） | `--add-dir <logs>/<ticket>`（workspace-write 下允许写 `result.json`） |
| stdout 结果提取 | `--output-format json` 的 `result` / `envelope` 字段（v1 原语义） | JSONL 事件流：最后一条 assistant `message_end` / `turn_end` 的 text（`agent_end.messages` 兜底） | JSONL 事件流：`final.text`（缺失时拼接 `text` 事件） |
| 宿主环境清理 | `ANTHROPIC_DEFAULT_*_MODEL`（全局常量） | 无额外 | 额外清理 `DSH_SESSION_ID` / `DSH_PROFILE` / `DSH_PROFILE_DIR` / `DSH_SHELL` / `DSH_WEB_URL`；保留 `DSH_HOME` 与凭据 env |
| 过程日志落点 | `logs/<ticket>/stdout.log`、`stderr.log`、`input.json`、`result.json` | 同左 + `pi-session/<timestamp>_<uuid>.jsonl` | 同左（`stdout.log` 即完整 `--json` NDJSON） |
| 备注 | v1 首个 harness（D-010）；行为与 v1 逐字节一致 | 第二适配器（spec-execution）；`--no-mcp` 维持 v1 无 MCP 边界（D-041） | 模型与工具面由 DSH profile 决定；`--approval-policy never` 保证非交互 |

> 输出信封优先级（所有 stdin harness 相同）：`logs/<ticket>/result.json`（bare envelope 或 `{"envelope": ...}`）优先；没有时才用该 harness 的 stdout 解析器。解析器能从纯 JSON、代码围栏或前后带说明文字的最终回答中提取统一信封（`files_modified` / `evidence` / `payload` / `self_report`）。
> 显式 argv（`claude_bin = <python>` + `claude_args = [script]` 或 `CliAgentExecutor([...])`）仍走"追加输入路径、自定义脚本自己写 `result.json`"的旧契约，**不**注入注册旗标/模型/能力参数，也不参与版本记录。

---

## 3. 四条接入验收清单（D-010 准入）

任何 harness 在登记进 `HARNESS_SPECS` 之前，必须四条全过。每条都给可复现的验证方式（当前 DSH / pi 的 live 记录见 `DEVLOG.md`，#153 的验收脚本为 `tools/verify/ticket_153f.py`）。

| # | 检查项 | 合格标准 | 怎么验 |
|---:|---|---|---|
| 1 | 非交互一条命令跑完并退出 | 不需要交互输入、不等人确认；单条命令执行任务后自行退出（退出码可判） | `echo "Reply with exactly: OK" \| <harness 的非交互命令>`（如 `dsh headless --json`、`pi -p --mode json`、`claude -p`）→ 看退出码 0 并在有限时间内结束 |
| 2 | 可指定工作目录 | 子进程的 cwd 生效：写文件落在指定 worktree，而不是启动目录 | 在临时目录运行 `<harness>`，令其创建 `src/app.py`；断言文件在目标 cwd 且 `CliAgentExecutor.with_cwd(worktree)` 后 `record.cwd == worktree` |
| 3 | 可拿到退出码 + 最终结果 | 进程退出码可判；最终结果可结构化取得（统一信封），不只在对话里 | 走 `CliAgentExecutor.run(ticket, run_dir)`：退出码 0、`outcome["result"]` 为含四个信封键的映射；不写 `result.json` 时 stdout 解析也必须能取到 |
| 4 | 过程日志能落到指定路径 | 输入包、stdout、stderr、结果文件（及 harness 自带 session）落在 `runs/<run-id>/logs/<ticket>/` | 断言 `logs/<ticket>/input.json`、`stdout.log`、`stderr.log`、`result.json`（或 session 子目录）存在；DSH/pi 分别断言 `--add-dir` / `--session-dir` 指向该目录 |

补充门槛（D-107 / D-108）：`<harness> --version` 可解析出版本串（预发布后缀保留在记录中，数字核心参与最低版本比较）；当前基线：claude ≥ 2.0.0、pi ≥ 1.8.0、dsh ≥ 0.3.0。无法解析版本不阻塞接入，但只记录 harness 名。

> 离线验证优先（D-104）：参数（argv / env / 权限 / 模型名）用脚本化假 harness（临时 `pi.cmd` / `dsh.cmd` / `claude.cmd` 包装 python 脚本，读 stdin、写 `src/app.py` 与 `result.json`、按对应事件流打印）在 `tests/` 与 `tools/verify/ticket_153a–f.py` 中验证；真实 harness + 真实模型只用于最终 live 验收。

---

## 4. 安装 / 版本前检与错误分类

**前检时机**（G-84 / D-107，公开入口 `se.runtime.CliAgentExecutor.preflight()`）：

1. **run 创建前**：`se.run` → `Orchestrator.run_to_completion` 在 `start()` 之前调用 `preflight()`；失败即抛 `HarnessError`，**不创建 `runs/<run-id>`**。CLI `python -m se run` 捕获后向 stderr 打印一行明确错误（无 traceback）并返回非 0。
2. **编码票派发前**：每次 `_dispatch_coding_attempt` 前复检；若 harness 在运行中变得不可用，按**派发期配置错误**（D-058）处理——`config_error` 事件（`phase: "dispatch"`）、任务 `NEEDS_HUMAN`、不消耗 attempt、不落普通 `FAIL_CONTRACT` 三次重试。
3. **子进程启动失败**：`run()` 里 `Popen` 抛 `OSError` → `HarnessError(kind="launch_failed")`。

**错误分类**（`se.runtime.HarnessError`，G-86）：

| `kind` | 触发 | 消息要点 |
|---|---|---|
| `not_installed` | 可执行文件在 PATH / PATHEXT 与现存路径都找不到（或显式 argv 的可执行文件不存在） | `harness '<name>' 不可用（not_installed）：找不到可执行文件 ...；... 用 harness.<name>_bin 指定可执行文件路径` |
| `version_incompatible` | `--version` 核心版本低于最低兼容版本 | `当前版本 X 低于最低支持版本 Y（要求 >= Y；可执行文件：...）。请升级 ... 后重试` |
| `launch_failed` | 前检通过后 `Popen` 仍失败（二进制被删/无执行权限等） | `harness '<name>' 不可用（launch_failed）：子进程启动失败：...` |

**版本记录规则**（D-107 / D-108）：

- `manifest.json` 的 `versions.harness` = `"<name> <version>"`（如 `"pi 1.8.0"`、`"dsh 0.3.0-rc.3"`；已注册但版本不可解析时为 `<name>`，如 `"claude"`；**显式 argv 自定义 harness 不写该键**）。
- `events.jsonl` 第一行 `run_started` 事件含同值 `harness` 字段（显式 argv 无该字段；`_seed` 路径有标签时同样带上）。
- `state.json` 顶层键集合不变（12 键）；`versions.se` 保留。
- 界面展示仍以 `manifest.json` 为唯一来源（`F-observability.md` §读取契约）。

---

## 5. 如何新增一个 harness（步骤）

以 `foo` 为例：

1. **能力映射**（`src/se/runtime/_internal/capabilities.py`）：实现 `capabilities_to_foo_args(capabilities)`，沿用 `_granted()` 的 v1 闭集校验（拒绝 `network` / `mcp:*` / 未知词）；把 `foo` 登记进 `_MAPPERS`。若该 harness 有不安全默认工具集，空能力必须显式收口（参照 pi 的 `--no-tools`）。
2. **HarnessSpec**（`src/se/runtime/_internal/harness_registry.py`）：新增 `_FOO = HarnessSpec(...)`（headless argv、stdin 契约、`model_flag` / `None`、`parse_stdout`、`min_version`、`scrub_env`、`run_args`），登记进 `HARNESS_SPECS`。`harness_names()` 会自动包含它。
3. **输出解析**：实现 `result_from_foo_stdout(stdout)`：从该 harness 的 JSON/JSONL 输出取最终答案文本，交给 `extract_envelope()`；若 harness 能按提示写 `result.json`，解析器只是兜底。不要在此做"尽力解析"之外的放宽——信封键缺失仍由既有契约派生 `FAIL_CONTRACT`。
4. **配置槽**（`src/se/config/__init__.py`）：若 harness 需要独立可执行文件/追加参数，新增 `_HarnessConfig.foo_bin`（默认命令名）与 `foo_args`（默认 `()`），并加入 `_build` 的数组归一化列表；`harness.default="foo"` 即可选中。
5. **测试**（`tests/unit/test_harness_adapters.py` / `tests/e2e/test_harness_adapters_e2e.py` 同款）：
   - 构造：`CliAgentExecutor("foo")` 的 argv（旗标 / 模型拼接顺序 / 能力参数在末尾）、`with_cwd` 克隆；
   - 运行：脚本化假 `foo`（读 stdin、写 `src/app.py` + `result.json` 或仅 stdout 信封）、记录 argv/cwd/env、断言日志与 `--add-dir` / `--session-dir` 等动态参数；
   - 前检：`--version` 的通过 / 过低 / 不可解析 / 缺可执行文件；
   - 端到端：`se.toml` `default="foo"` + `foo_bin=<临时 foo.cmd>` 跑 `se run` 到 `completed`，断言 `manifest.versions.harness` 与 `run_started.harness`。
6. **verify 与 live 验收**：独立 verify-author 写 `tools/verify/ticket_<no>.py`；真 harness 的 live 记录（命令、退出码、run-id、T1.1 状态、日志路径）进 `DEVLOG.md`，并更新 `PROGRESS.md`；升级 harness 版本后重跑基线（D-010）。
7. **文档**：更新本指南的适配器表、`docs/glossary.md`（新术语按顺序登记）、`docs/DECISIONS.md`（新决策按顺序追加）、必要时 `docs/spec-runtime.md` / `spec-execution.md` / `spec-infra.md`。

**Windows 启动差异（必须验）**：
- npm / pip 安装的 harness 常暴露 `.cmd` / `.bat` / `.exe` shim；`CreateProcess` 不会替裸名补 `.CMD`，所以 `resolve_executable()` 用 `shutil.which`（查 PATH + PATHEXT）解析后以完整路径作为 `argv[0]`；`harness.<name>_bin` 可以是裸名、`pi.CMD` 或绝对路径。
- 版本探测同样走解析后的完整路径（`<resolved> --version`），stdin 关闭、15 秒上限。
- 参数经 `.cmd` 转发时避免传入需要二次转义的裸 `%` / 引号；提示词走 stdin，不占命令行长度与转义预算。路径含中文/空格已在 DSH `--add-dir` 与 pi `--session-dir` 上验证。
- 宿主环境清理：`BASE_SCRUBBED_ENV`（`ANTHROPIC_DEFAULT_*_MODEL`）对所有子进程生效；DSH 额外清理宿主会话变量（清单见第 2 节）。

---

## 6. 与 Benchmark 的关系

issue #153 提到"需要时通过 Benchmark 比较 harness 的质量与成本"：Benchmark 体系（#138 / #139，基准任务库与评分引擎）在独立 PR 在途，本指南与 `HARNESS_SPECS` 不依赖它；待其合入后，同一 `HarnessSpec` 可被 Benchmark 的 harness 维度直接复用做质量/成本对比，无需改适配器。当前 live 验收只记录四条验收结果与版本基线，不做跨 harness 评分对比（避免与在途 PR 冲突）。

---

## 7. 相关文档

- 运行时契约与版本基线：[spec-runtime.md](spec-runtime.md) §4.1
- 角色 / 能力 / 输出契约：[spec-execution.md](spec-execution.md)
- 配置项与测试策略：[spec-infra.md](spec-infra.md) §1.3 / §3
- 可观测与 manifest 展示：[F-observability.md](F-observability.md)；事件字段：[spec-ui.md](spec-ui.md) §1.2
- 决策：D-010、D-025、D-041、D-104、D-105 ~ D-108；术语：G-75、G-76、G-83 ~ G-86
- 验收脚本：`tools/verify/ticket_153a.py` ~ `ticket_153f.py`（`SE_LIVE_HARNESS=1` 开启真实 harness live 验收）
