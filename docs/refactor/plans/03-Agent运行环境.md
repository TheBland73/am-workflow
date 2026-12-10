状态：现行 ｜ 校准基线：e54055f

# 03 Agent 运行环境：把 55 分做到 90 分

## 1. 结论与目标分数

不换执行引擎：**执行面补齐到 17_group3 水平，控制面继续留在自建 loop**。控制面（压缩、预算、事件流、前缀缓存、门、证据判定）由 `backend/app/engine/agent_loop.py` 与 `backend/app/engine/orchestrator/` 承担，一行不改语义；缺口集中在四件事——工具太少且无权限分级、进程树杀不干净、`messages` 记不住"哪一步做到哪"、worktree/CLI/成本三线缺失。

四条不可退让的既有优势：① 压缩 `compact_at=0.80`/`compact_to=0.50`/`keep_recent=6`（`backend/app/conversation/policy.py:9-11`）；② 预算分段 5/10/25/30% + 输出预留 15%（`backend/app/llm/budget.py:7-13`）；③ 事件流 run 内 `seq` 单调 + `Last-Event-ID` 回放（`backend/app/engine/events.py:96-130`）；④ 冻结段逐字节不变以保前缀缓存（`backend/app/conversation/builder.py:21-46`）。

| 子项 | 上限 | 现状 | 目标 | 差距主线 |
| --- | ---: | ---: | ---: | --- |
| 工具面与权限边界 | 15 | 10 | 13 | 5 个工具、无分级、无危险命令拒绝 |
| 进程树回收 | 10 | 4 | 9 | 只 `proc.kill()`，孙进程泄漏 |
| 条目级 journal | 15 | 7 | 14 | `messages` 无 `item_key`/`kind`/`status` |
| 中断续跑 | 15 | 3 | 13 | 重扫 3 态置 failed 全量重跑 |
| worktree / 单实例 / 端口 | 15 | 9 | 13 | 每 run 一目录、无 git 锁、无 prune |
| CLI adapter + 模型白名单 | 12 | 9 | 11 | 只有 HTTP 协议、无白名单 |
| 成本双轨 | 10 | 6 | 9 | 只有 token，没有美元 |
| 可观测 | 8 | 7 | 8 | 事件齐，缺独占锁与随机端口 |
| **合计** | **100** | **55** | **90** | |

加总校验：10+4+7+3+9+9+6+7=55；13+9+14+13+13+11+9+8=90（+3/+5/+7/+10/+4/+2/+3/+1=+35）。

## 2. 现状 vs 17_group3 对照

| 能力 | 本仓现状（代码证据） | 17_group3 | 结论 |
| --- | --- | --- | --- |
| 工具面 | 5 个：`write_file`/`read_file`/`list_files`/`run_command`/`finish`（`backend/app/toolkit/registry.py:46-98`）；dev 与 verify 直接 `allow_shell=True`（`backend/app/engine/runners/dev.py:76`、`backend/app/engine/runners/verify.py:27`） | 14 只读 + 写 + 执行三类，权限分级 | 借扩容 + 分级 |
| 读取上限 | 单次 `MAX_READ=20000`、`MAX_OUTPUT=8000`（`backend/app/toolkit/registry.py:11-12`），截断头 70%/尾 25%（`backend/app/toolkit/registry.py:27-32`） | 按类别分档 + 独立截断 | 已有，改按工具分档 |
| 路径边界 | `_safe_path` 拒绝对路径、要求 `root in target.parents`（`backend/app/toolkit/registry.py:35-43`） | 规范化 + 白名单根 + 只读挂载 | 保留，加拒绝码 |
| 危险命令 | 无拒绝列表，`create_subprocess_shell` 直通（`backend/app/toolkit/registry.py:180-183`） | 拒绝列表 + 原因码 | 缺，R2 补 |
| 进程树 | 超时只 `proc.kill()`（`backend/app/toolkit/registry.py:190-193`）；`wait_for` 超时直接放行（`backend/app/engine/orchestrator/scheduling.py:202-210`） | `taskkill /T /F` + 进程组 SIGKILL + `pkill -P` | 缺，R3 补 |
| 上下文记录 | `Message` 只有 `node_id/attempt_id/role/content_json`（`backend/app/db/models/runs.py:154-164`），无条目键、无状态、无唯一约束 | 条目级 journal，唯一 `(turn,attempt,item_key)` | 缺，R4 补 |
| 中断续跑 | `recover()` 只扫 `created/running/waiting_human`，running attempt 一律置 failed 再回 pending（`backend/app/engine/orchestrator/recovery.py:31-54`） | 读 journal 重建上下文后续跑 | 缺，R5 补 |
| 工作区隔离 | 每 run 一个 `workspace_dir`，交付走 `clone --depth 1` + `push --force`（`backend/app/engine/github_delivery.py:169-215`） | 每 change 一棵 worktree + git 串行锁 + prune | 缺，R10 补 |
| 模型接入 | 3 个 HTTP 协议适配器（`backend/app/llm/providers/__init__.py:5`），`adapter_for` 按 `provider.protocol` 分派（`backend/app/llm/pool.py:87-95`），无 CLI 位 | `kind: http|cli` 双位 + CLI adapter | 缺，R7 补 |
| 成本 | 只有 `run.budget_tokens`，扣减在 `backend/app/engine/usage.py:31-41`；美元只在报表里算（`backend/app/engine/analytics.py:196-199`） | token + 美元双轨 | 缺美元轨，R9 补 |
| 可观测 | 事件 `emit` 带 seq 重试（`backend/app/engine/events.py:96-130`）；启动无独占锁，端口 `PUBLISH_PREF` 固定 8099 顺延（`tools/am.mjs:61`） | 独占锁 + 随机私有端口 | 缺，R11 补 |

一句话：**本仓强在控制面（压缩/预算/事件流/缓存），17_group3 强在执行面（工具/边界/回收/journal/worktree/CLI）**；本计划只搬执行面。

## 3. 目标形态

### 3.1 工具面：5 → 15，四类分离

权限级别：`R0` 只读（无副作用，任何角色可用）、`R1` 写工作区（需 `writable`）、`R2` 执行（需 `allow_shell`）、`R3` 交付（需门或 finish 语义）。

| 工具 | 签名 | 权限 | 超时 | 输出上限 | 失败语义 |
| --- | --- | --- | --- | --- | --- |
| `read_file` | `(path, start=1, limit=400)` | R0 | 10s | 20000 字符 | `E_PATH_ESCAPE`/`E_NOT_FOUND` |
| `list_files` | `(path=".", depth=2)` | R0 | 10s | 200 条 | `E_PATH_ESCAPE` |
| `search_text` | `(pattern, glob="**/*", max_hits=50)` | R0 | 20s | 50 条 | `E_BAD_REGEX` |
| `git_status` | `()` | R0 | 15s | 4000 字符 | `E_NO_GIT` |
| `git_diff` | `(path=None, staged=False)` | R0 | 15s | 8000 字符 | `E_NO_GIT` |
| `read_artifact` | `(kind)` | R0 | 10s | 20000 字符 | `E_ARTIFACT_MISSING` |
| `plan_read` | `()` | R0 | 10s | 8000 字符 | — |
| `write_file` | `(path, content)` | R1 | 10s | 回执 2000 字符 | `E_PATH_ESCAPE`/`E_READONLY_NODE` |
| `apply_patch` | `(path, old, new, replace_all=False)` | R1 | 10s | 回执 2000 字符 | `E_PATCH_NO_MATCH` |
| `move_file` | `(src, dst)` | R1 | 10s | 回执 500 字符 | `E_PATH_ESCAPE` |
| `delete_file` | `(path)` | R1 | 10s | 回执 500 字符 | `E_PROTECTED_PATH` |
| `git_commit` | `(message)` | R3 | 30s | 4000 字符 | `E_GATE_REQUIRED` |
| `run_command` | `(command, timeout_s=180)` | R2 | ≤300s | 8000 字符 | `E_DENY_CMD`/`E_TIMEOUT`/非零退出 |
| `run_tests` | `(target="", timeout_s=300)` | R2 | ≤300s | 8000 字符 | 同上 |
| `finish` | `(summary)` | R3 | — | — | 未调用即判未完成 |

- 只读节点（`review`/`judge` 的评审面）**只挂 R0**：过滤点在 `Toolbox.schemas()`（`backend/app/toolkit/registry.py:108-109`），靠 schema 不给，不靠提示词约束。
- `run_command`/`run_tests` 只进 `allow_shell` 节点；`finish` 只进 dev/doc 类节点。
- `run_tests` 不接任意命令：按工作区类型查固定命令表（本仓 = `cd backend` + `..\.venv\Scripts\python.exe -m pytest`），`target` 只允许填测试文件名。
- 灰度开关 `AM_TOOLSET_V2`，默认 `1`（2026-12-10 灰度闭环后切换；`0` → 5 工具，行为逐字等价）。

### 3.2 执行边界：路径判定 + 拒绝列表 + 只读挂载 + 截断

```python
PROTECTED = {".git/config", "data/secret.key", "am.db"}
DENY_SUFFIXES = {".key", ".pem", ".pfx"}

def resolve_in_workspace(root: Path, raw: str, writable: bool) -> Path:
    p = Path(raw)
    if p.is_absolute() or p.drive:
        raise ToolError("E_ABS_PATH", raw)
    target = (root / p).resolve(strict=False)
    if target != root and root not in target.parents:
        raise ToolError("E_PATH_ESCAPE", raw)
    rel = target.relative_to(root).as_posix()
    if rel.startswith((".git/", "data/", "runs/")) or rel in PROTECTED:
        raise ToolError("E_PROTECTED_PATH", rel)
    if target.suffix.lower() in DENY_SUFFIXES:
        raise ToolError("E_PROTECTED_PATH", rel)
    if not writable:
        raise ToolError("E_READONLY_MOUNT", rel)
    return target
```

危险命令拒绝列表（正则命中即拒，不做 shell 解析，码 `E_DENY_CMD`）：

| 类别 | 模式（节选） |
| --- | --- |
| 递归删除/格式化 | `rm\s+-rf?\s+(/|~)`, `del\s+/s\s+/q\s+[A-Za-z]:`, `format\s+[A-Za-z]:`, `Remove-Item .*-Recurse .*-Force [A-Za-z]:` |
| 提权/系统改写 | `net\s+user\s+\S+\s+/add`, `net\s+localgroup`, `reg\s+add\s+HKLM`, `bcdedit`, `sc\s+config`, `takeown`, `icacls .*/grant` |
| 关机/杀进程 | `shutdown`, `Restart-Computer`, `Stop-Computer`, `taskkill\s+/f\s+/im` |
| 远程执行 | `curl .*\|\s*(ba)?sh`, `iwr .*\|\s*iex`, `Invoke-Expression` |
| 仓库破坏 | `git\s+push .*--force`, `git\s+reset\s+--hard`, `git\s+clean\s+-[a-z]*f`, `git\s+checkout\s+--\s+\.` |
| 持久化 | `schtasks\s+/create`, `crontab\s+-`, `Add-MpPreference`, `Set-MpPreference` |

拒绝原因码（回给模型，不抛栈）：`E_ABS_PATH`、`E_PATH_ESCAPE`、`E_PROTECTED_PATH`、`E_READONLY_MOUNT`、`E_READONLY_NODE`、`E_DENY_CMD`、`E_TOOL_PERM`、`E_OUTPUT_LIMIT`、`E_TIMEOUT`、`E_PATCH_NO_MATCH`；拒绝也落 journal（`kind=tool_error`）并 `emit("tool_denied")`。

截断沿用头 70% + 尾 25%（`backend/app/toolkit/registry.py:27-32`），另加**单命令字节上限 1MB**（超了只读前 1MB 再截断），防一条 `cat` 读爆进程。灰度开关 `AM_EXEC_GUARD`，默认 `1`（2026-12-10 切换；`0` 退回旧执行边界）。

### 3.3 进程树回收

现状只杀直接子进程（`backend/app/toolkit/registry.py:190-193`），`sh → python → pytest` 三层时孙进程变孤儿。目标四步：

1. spawn 就建可整组杀的进程：POSIX `start_new_session=True`，Windows `creationflags=CREATE_NEW_PROCESS_GROUP|CREATE_NO_WINDOW`（改 `backend/app/toolkit/registry.py:180-183` 调用点）。
2. 终止三段式：`terminate()` → 宽限 2500ms → 树杀。Windows `taskkill /PID <pid> /T /F`；POSIX `os.killpg(os.getpgid(pid), SIGKILL)`，再 `pkill -P <pid>` 兜底。
3. 收尾三件事：关闭 pipe transport、取消读 stdout/stderr 任务、`await proc.wait()` 取退出码（防 fd 与僵尸泄漏）。
4. `backend/app/engine/orchestrator/scheduling.py:202-210` 的 `wait_for` 超时路径调同一个 `kill_tree()`，不再只 `task.cancel()`。

"杀干净"验证（残留进程数必须为 0）：

- Windows：`Get-CimInstance Win32_Process -Filter "ParentProcessId=$pid"` 行数 = 0；`tasklist /FI "IMAGENAME eq pytest.exe"` 无本次启动时间戳。
- POSIX：`ps -o pid= --ppid $pid | wc -l` = 0，且 `pgrep -g <pgid>` 为空。
- 测试内断言：`assert not psutil.Process(pid).children(recursive=True)`。

灰度开关 `AM_PROC_KILL_TREE`，默认 `1`（`0` 退回单 pid kill）。

### 3.4 条目级 journal：`messages` 升级

`attempt_id` 已存在（`backend/app/db/models/runs.py:159-161`），只加缺的列与索引：

```sql
ALTER TABLE messages ADD COLUMN item_key TEXT NOT NULL DEFAULT '';
ALTER TABLE messages ADD COLUMN kind TEXT NOT NULL DEFAULT 'assistant_text';
ALTER TABLE messages ADD COLUMN status TEXT NOT NULL DEFAULT 'ok';
ALTER TABLE messages ADD COLUMN seq INTEGER NOT NULL DEFAULT 0;
ALTER TABLE messages ADD COLUMN superseded_by_attempt_id INTEGER
    REFERENCES node_attempts(id) ON DELETE SET NULL;
CREATE UNIQUE INDEX ux_messages_item ON messages(node_id, attempt_id, item_key);
CREATE INDEX ix_messages_node_seq ON messages(node_id, item_key, seq);
```

`item_key` = 确定性串 `{step_index}:{kind}:{tool_call_id|hash(content)[:8]}`；写入一律 `INSERT ... ON CONFLICT(node_id, attempt_id, item_key) DO NOTHING`，同一 attempt 重放不产生第二条。

| kind | 说明 | kind | 说明 |
| --- | --- | --- | --- |
| `system` | system 段快照摘要 | `step_limit_notice` | 步数耗尽强制收尾提示 |
| `user` | 用户/上游 prompt | `compaction_summary` | 压缩摘要（替换历史段） |
| `assistant_text` | 模型正文 | `compaction_marker` | 压缩边界标记 |
| `assistant_tool_calls` | 工具调用批 | `finish` | 完成声明（含 summary） |
| `tool_result` | 工具成功结果 | `usage` | 本轮 token / 美元 |
| `tool_error` | 拒绝或异常（带原因码） | `evidence_ref` | 证据引用（文件/命令/产物） |
| `retry_notice` | 重试与返工提示 | — | — |

合计 13 种 kind（上表逐项列出，无遗漏）。7 种 status 迁移矩阵（`→` 允许，空白不变）：

| from \ to | running | ok | error | superseded | abandoned | skipped |
| --- | --- | --- | --- | --- | --- | --- |
| `pending` | → | — | — | — | → | → |
| `running` | — | → | → | → | → | — |
| `ok` | — | — | — | → | — | — |
| `error` | — | — | — | → | → | — |
| `superseded` | — | — | — | — | — | — |
| `abandoned` | — | — | — | — | — | — |
| `skipped` | — | — | — | — | — | — |

规则：**只有 `ok` 可被重放**；`ok → superseded` 仅在"新 attempt 要求重做该条目"时发生；三个终态（`superseded`/`abandoned`/`skipped`）不再迁出。status 只活在条目域，不进 Run/Plan/Node 三个状态机。

灰度开关 `AM_JOURNAL_V2`，默认 `1`（2026-12-10 切换；`0` → `_save_message`（`backend/app/engine/agent_loop.py:40-54`）走原语义，新列填默认值）。

### 3.5 中断续跑

现状把 running attempt 全置 failed、node 回 pending（`backend/app/engine/orchestrator/recovery.py:42-54`），等于从头再跑。目标算法：

1. 取 run 的节点拓扑序，过滤 `status in (pending, running, failed)`。
2. 每节点取有效 attempt：`superseded_by_attempt_id IS NULL` 的最大 `attempt_no`（`NodeAttempt`，`backend/app/db/models/runs.py:61-78`）。
3. 读该节点 journal 中 `status='ok'` 的条目，按 `seq` 排序 → "已完成条目集合"。
4. 判断断点：集合含 `kind='finish'` 且 `ok` → 节点已完成，跳过；否则断点 = 最后一个 `ok` 条目之后。
5. 新建 `attempt_no+1`：上一 attempt 的 `running/pending` 条目置 `abandoned`，`ok` 条目原样保留（不复制、不改 `attempt_id`）。
6. 重建上下文：system 段重算（模板 + memory），frozen 段沿用已落盘产物哈希，history 段由 `ok` 条目重放，末尾追加一条 `retry_notice`（"从第 N 步续跑"）。
7. `emit("run_resumed", {resumed_from_step, replayed_items, dropped_items, attempt_no})` 后 `self.start()`。

幂等三保证：① 条目键确定性——同一步骤同一次工具调用必然同一 `item_key`，唯一索引挡重复；② 副作用只重放 `R0`，`R1/R2` 先查 journal 已 `ok` 就不重做，`git_commit` 由门控不自动重放；③ attempt 只增不改历史，旧条目永久保留。

灰度开关 `AM_RESUME_FROM_JOURNAL`，默认 `1`（2026-12-10 切换；`0` → 保留现有"重扫 3 态补门"）。

### 3.6 worktree 隔离

- 命名 `<repo>-<run前8位>-<rand4>`，落盘 `RUNS_DIR/wt/`（`backend/app/config.py:15` 已有 `RUNS_DIR`，**不新增顶层目录**）。
- 创建 `git worktree add --detach <path> <base_sha>`；同仓 `add/remove/prune/commit` 全部串行，锁文件 `RUNS_DIR/git.lock`（Windows `msvcrt.locking`、POSIX `fcntl.flock`），进程内再叠 `asyncio.Lock`（单进程假设，跨进程锁只防手滑）。
- 回收：run 终态 + 24h + `git status --porcelain` 为空 → `git worktree remove --force`；`git worktree prune` 纳入 `am.cmd`——`tools/am.mjs:1045` 的 `switch (cmd)` 增 `clean`（清 run 目录）与 `prune`（清失效 worktree），`usage()`（`tools/am.mjs:1084-1086`）同步列出。
- 与 `github_delivery.py` 共存的取舍：配了 `delivery.repo_url` 时仍走 `seed_workspace` 克隆（`:169-185`）与 `push_branch` 的 URL 内嵌 token（`:203-215`），因为 worktree 共用主仓 `.git/config`，塞 token 会污染全局凭据；没配 `repo_url` 时从本仓 HEAD 开 worktree，只承担"并行 run 不互踩工作树"。`AM_WORKTREE_PUSH` 默认 `1`（2026-12-10 切换），从 worktree 直接 push（`-c http.extraheader` 单次注入，不落盘）；`0` 退回 URL 内嵌 token 的旧路径。
- 灰度开关 `AM_WORKTREE_ISOLATION`，默认 `1`（2026-12-10 切换；`0` 退回旧路径）。

### 3.7 CLI adapter

模型位加 `kind`：`ModelEntry.kind: "http" | "cli"`（`backend/app/db/models/providers.py:42-57` 加列，走 `_ensure_columns` 的 `ALTER TABLE ... ADD COLUMN`，`backend/app/db/base.py:195`）。`pool.adapter_for()` 分派（现逻辑 `backend/app/llm/pool.py:87-95`）：

```python
def adapter_for(model: ModelInfo) -> Adapter:
    if model.kind == "cli":
        return CliAdapter(model)        # 不查 ADAPTERS
    return ADAPTERS[model.provider.protocol]
```

CLI adapter 与 HTTP adapter 同构，避免第二套调用面：

```python
class CliAdapter:
    kind = "cli"
    def __init__(self, model: ModelInfo) -> None: ...
    async def stream(self, *, messages: list[dict], tools: list[dict] | None,
                     timeout_s: float) -> AsyncIterator[Chunk]: ...
    async def complete(self, *, messages: list[dict], tools: list[dict] | None,
                       timeout_s: float) -> Completion: ...
    def usage(self, raw: dict) -> Usage: ...      # 无回报时标 estimated
```

- spawn：`create_subprocess_exec(*argv, cwd=<worktree>, env=<白名单环境>, stdin=PIPE, stdout=PIPE, stderr=PIPE, start_new_session=True)`；环境只透传 `PATH/HOME/AM_*`，不透传 `*_API_KEY`。
- 结构化输出：优先逐行 JSON（`stream-json`），解析失败退回纯文本累加，原文尾部进 `raw_tail`（8000 字符截断）。
- 超时与树杀统一走 3.3 的 `kill_tree()`，超时码 `E_CLI_TIMEOUT`，attempt 可重试。
- 成本：CLI 回报 usage 时按 `analytics.cost` 同口径（`backend/app/engine/analytics.py:196-199`）；不回报按 `len(prompt)//4` 估算并标 `usage_estimated=true`，估算值只进报表、不触发预算硬门。

### 3.8 节点 → 执行路径对照

| 节点 / 角色 | 路径 | 理由 |
| --- | --- | --- |
| `agent.task` → `dev`（`backend/app/engine/roles/catalog/specs_exec.py:11`） | **CLI** | 长时程、多轮读写、需要真实 shell 与仓库工具链 |
| `agent.task` → `specialist` / `tool_call` | **CLI** | 同上，工具密度高 |
| 文档类 Agent（`backend/app/engine/node_types/dispatch.py:47-53` 的 else 分支） | **CLI** | 大批量文件读写，HTTP 工具面撑不住 |
| `agent.review` / judge / verify 评审面 | **HTTP** | 短调用、要结构化 JSON、要可复算的自建预算与压缩 |
| `meeting.protocol`（组会，`backend/app/meeting/runner.py`） | **HTTP** | 多轮发言、发言顺序由引擎控制，进程模型会夺走控制流 |
| planner / 计划生成 | **HTTP** | 与既有计划编译强耦合，流程短 |
| 压缩摘要（`backend/app/conversation/compact.py`） | **HTTP** | 冻结段前缀缓存收益最高处 |
| memory 提取 / 角色支持（`backend/app/engine/roles/support.py:88`） | **HTTP** | 单次小调用，起进程纯亏 |
| `verify.command`（`backend/app/engine/runners/verify.py:22-46`） | 不调模型 | 只跑 `config.command`，与 CLI 无关 |
| `core.taskgraph` 扇出 / `core.decision` / `PASS` | 不调模型 | 纯控制流 |

判据不是"节点类型"，是**是否长时程 + 是否需要真实工具链**：执行面切 CLI，控制面留 HTTP。

### 3.9 模型白名单

```python
ALLOWED_ROUTES = frozenset({
    "openai:gpt-4.1-mini",
    "anthropic:claude-sonnet-4",
    "cli:claude-code",
})

def guard_route(provider: str, model: str) -> None:
    if not settings.model_allowlist_strict:          # AM_MODEL_ALLOWLIST_STRICT，默认 1
        return
    if f"{provider}:{model}" not in ALLOWED_ROUTES:
        raise HTTPException(403, detail={
            "code": "E_ROUTE_NOT_ALLOWED",
            "route": f"{provider}:{model}",
            "allowed": sorted(ALLOWED_ROUTES),
        })
```

三个拒绝点（缺一处即可绕过）：① 建模型 `POST /models`（`backend/app/api/model_entries.py:40`）；② 连通性测试 `POST /providers/{id}/test`（`backend/app/api/providers.py:184`）；③ 运行期 `adapter_for()` 之前（`backend/app/llm/pool.py:87-95` 的调用方），防"库里已有、之后才收紧"的旧行。

配置：`AM_MODEL_ALLOWLIST`（逗号分隔 route，默认上述 3 条 + 本地 mock 演示路由 `openai:mock-fast`）+ `AM_MODEL_ALLOWLIST_STRICT`（默认 `1`，2026-12-10 切换；`0` 只登记不拦截）。403 只拦新建/测试/调用，不删既有行。

### 3.10 成本控制：token + 美元双轨

- 数据：`Run.budget_tokens` 已有（扣减 `backend/app/engine/usage.py:31-41`）；新增 `Run.budget_usd` 与 `NodeAttempt.usd`。
- 记账：attempt 结束把 token 与美元都写进 `usage` 条目与 `node_attempts.usd`；美元口径复用 `analytics.cost`（`backend/app/engine/analytics.py:196-199`），单价来自 `ModelEntry.price_in/price_out`。
- 超限不再直接失败，改开 `budget_extension` 门（复用 `request_gate()`/`decide_gate()`）：payload 含 `used_tokens/limit_tokens/used_usd/limit_usd/requested_extra`；approve → 加额度并 `emit("budget_extended")`，reject → 走既有 pause/stop。
- token 轨保留原硬行为：`BudgetExceededError` 仅在美元轨关闭时保持"直接失败"。
- 灰度开关：`AM_DEFAULT_BUDGET_USD=0`（0 = 不限）、`AM_BUDGET_USD=1`（2026-12-10 切换；`0` 只记 token）。

### 3.11 可观测：单实例独占锁 + 随机私有端口

- 独占锁 `RUNS_DIR/instance.lock` 写 `{pid, port, started_at}`，`msvcrt.locking(LK_NBLCK)`/`fcntl.flock(LOCK_EX|LOCK_NB)` 非阻塞取锁；拿不到 → 打印已有 pid/端口后 `exit 1`；锁内 pid 已不存在视为陈旧锁自动接管。
- 端口：`AM_PORT_RANDOM=1` 默认（2026-12-10 切换）直接在 `49152–65535` 随机重试 20 次；`=0` 时仍首选 `PUBLIC_PREF=8099`（`tools/am.mjs:61`），被占才随机。**host 一律不改**，仍是 `127.0.0.1`（`tools/am.mjs:650`、`tools/am.mjs:656`、`tools/am.mjs:698`）。
- 新事件全部走 `emit()`（`backend/app/engine/events.py:96`）：`run_resumed`、`budget_extended`、`tool_denied`、`proc_tree_killed`。
- 灰度开关：`AM_SINGLE_INSTANCE` 默认 `1`、`AM_PORT_RANDOM` 默认 `1`（2026-12-10 切换）。

## 4. 三阶段任务（对齐 REVIEW §6.2）

| 阶段 | 编号 | 动作 | 涉及文件 | 工时 | 依赖 |
| --- | --- | --- | --- | --- | --- |
| 1 | R1 | 工具 5 → 15，按 R0/R1/R2/R3 分级，`schemas()` 按角色过滤 | `backend/app/toolkit/registry.py` | 2.5d | — |
| 1 | R2 | 边界升级：`resolve_in_workspace` + 拒绝列表 + 只读挂载 + 1MB 上限 | `registry.py`、新增 `backend/app/toolkit/guard.py` | 2.0d | R1 |
| 1 | R3 | 进程树回收：进程组 + `taskkill /T /F` / `killpg` / `pkill -P` | `registry.py`、新增 `backend/app/toolkit/procs.py`、`backend/app/engine/orchestrator/scheduling.py` | 1.5d | R1 |
| 1 | R4 | 条目级 journal：5 列 + 2 索引 + `_save_message` 改造 | `backend/app/db/models/runs.py`、`backend/app/db/base.py`、`backend/app/engine/agent_loop.py` | 3.0d | R1 |
| 1 | R5 | 中断续跑：读 journal 重建上下文 | `backend/app/engine/orchestrator/recovery.py`、新增 `backend/app/engine/orchestrator/resume.py` | 3.0d | R4 |
| 1 | R6 | 阶段 1 回归：4 个测试文件 + 文档三件套 | `backend/tests/`、`docs/architecture/02-运行模型.md` | 1.5d | R1–R5 |
| 2 | R7 | CLI adapter：`kind` 列 + `adapter_for` 分派 + spawn/解析/超时/树杀/计费 | `backend/app/db/models/providers.py`、`backend/app/llm/pool.py`、新增 `backend/app/llm/providers/cli/` | 4.0d | R3 |
| 2 | R8 | 模型白名单：三处 403 + 配置项 | `backend/app/config.py`、`backend/app/api/model_entries.py`、`backend/app/api/providers.py` | 1.5d | R7 |
| 2 | R9 | 成本双轨：`budget_usd` + `attempts.usd` + `budget_extension` 门 | `backend/app/engine/usage.py`、`backend/app/engine/analytics.py`、`backend/app/db/models/runs.py` | 2.5d | R7 |
| 3 | R10 | worktree：每 run 一棵 + git 串行锁 + prune 进 `am.cmd` | 新增 `backend/app/engine/worktree.py`、`backend/app/engine/github_delivery.py`、`tools/am.mjs` | 3.0d | R5 |
| 3 | R11 | 单实例锁 + 随机端口 | `tools/am.mjs`、新增 `tools/instance_lock.mjs` | 1.5d | — |
| 3 | R12 | 端到端联调 + 灰度开关矩阵 + 文档收口 | `backend/tests/test_e2e_demo_script.py`、`docs/guides/01-本地开发与运维.md` | 2.5d | R1–R11 |

合计 29.5 人日（阶段 1 14.5d / 阶段 2 8.0d / 阶段 3 7.0d）。每个 R 都带默认关的开关，主分支始终可 `am.cmd start`。

## 5. 验收（可执行命令 + 断言）

```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest -q tests/test_toolbox_guard.py       # R2
..\.venv\Scripts\python.exe -m pytest -q tests/test_proc_tree.py           # R3
..\.venv\Scripts\python.exe -m pytest -q tests/test_journal_items.py       # R4
..\.venv\Scripts\python.exe -m pytest -q tests/test_resume_journal.py      # R5
..\.venv\Scripts\python.exe -m pytest -q tests/test_cli_adapter.py         # R7
..\.venv\Scripts\python.exe -m pytest -q tests/test_model_allowlist.py     # R8
..\.venv\Scripts\python.exe -m pytest -q tests/test_budget_usd.py          # R9
..\.venv\Scripts\python.exe -m pytest -q tests/test_worktree.py            # R10
..\.venv\Scripts\python.exe -m pytest -q tests/test_recover.py tests/test_durability.py
cd ..
.\.venv\Scripts\python.exe tools\docs_check.py --strict
.\.venv\Scripts\python.exe tools\structure_audit.py --strict
```

| # | 断言 | 判定 |
| --- | --- | --- |
| A1 | `read_file("../x")`、`read_file("C:/x")`、`write_file(".git/config")` 全部返回拒绝码且零副作用 | 三次调用后 `git status --porcelain` 不变 |
| A2 | `rm -rf /`、`git push --force`、`taskkill /f /im python.exe` 均 `E_DENY_CMD` 且未 spawn 子进程 | `psutil` 子进程计数不变 |
| A3 | `run_command("sh -c 'sleep 300 &'")` 超时后**残留进程数 = 0** | `Get-CimInstance Win32_Process -Filter "ParentProcessId=$pid"` 空 / `ps --ppid $pid` 空 |
| A4 | 同一 `item_key` 并发写 2 次，`count(*) == 1`；同 attempt 重放 3 次行数不增 | 唯一索引生效，无重复 `tool_result` |
| A5 | **kill -9 后重启必须从中断 step 续跑**：跑到第 6 步 `Stop-Process -Id <pid> -Force` → `am start` → 出现 `run_resumed`，`resumed_from_step == 6`，`attempt_no` 递增 1 | 重做步数 = 0 |
| A6 | 白名单：`curl -s -o NUL -w "%{http_code}" -X POST http://127.0.0.1:PORT/api/models -d "{...gpt-5...}"` 返回 `403`，detail 含 `E_ROUTE_NOT_ALLOWED` | 3 条 route 之外全 403 |
| A7 | 双轨预算：`budget_usd` 置 0.01 跑一轮 → 出现 `budget_extension` 门，run 停 `waiting_human` 而非 `failed` | 门实体落库，重启后仍在 |
| A8 | 两 run 并行 `git worktree list` 显示两棵独立树；终态后 `am.cmd prune` 只剩主仓 | 无 `prunable` 残留 |
| A9 | 连开两次 `am start`，第二次退出码非 0 且输出已有 pid/端口 | 只有一个 uvicorn |
| A10 | `am url` 给出 `127.0.0.1:<49152..65535>` 时，`netstat -ano` 中该端口绑定仍是 `127.0.0.1` | 未变 `0.0.0.0` |
| A11 | 开 journal 后同一 run 两次调用 frozen 段哈希一致（`builder.frozen_changed` 返回空） | 前缀缓存零 diff |

A8 的回收半段（终态后 `am.cmd prune` 只剩主仓）已由
`backend/tests/test_worktree.py::test_am_prune_cli_recycles_old_clean_worktree` 自动化：
真跑 `node tools/am.mjs prune` 经 Python 模块删旧树、留新树；并行建树半段仍看全开 e2e 记录。

A5 的真实进程半段已由
`backend/tests/test_resume_journal.py::test_real_kill9_then_restart_resumes_from_step_six`
自动化：独立解释器里的真 `run_agent` 把 journal 写到第 6 步后，父用例 `Popen.kill()`
（Windows TerminateProcess / POSIX SIGKILL，等价 kill -9）；随后另一个全新进程重新打开库、
走启动恢复路径，断言 `run_resumed` 的 `resumed_from_step == 6`、`attempt_no == 2`，
并且 attempt 2 从第 7 步开始续跑、已完成步骤的工具调用零重做。

## 6. 风险与回退

| 风险 | 触发信号 | 回退动作（默认值） |
| --- | --- | --- |
| 工具扩容放大误写 | 出现非预期 `write_file` | `AM_TOOLSET_V2=0` 回 5 工具（默认 1） |
| 树杀误伤 | 杀完主进程后 IDE/终端异常 | `AM_PROC_KILL_TREE=0` 回单 pid kill（默认 1） |
| journal 迁移错乱 | `ux_messages_item` 建失败或 `item_key` 空串堆积 | 先备份 `am.db`；`AM_JOURNAL_V2=0`；回填 `item_key='m'||id` 可重跑 |
| 续跑重复副作用 | 同文件写两次、commit 翻倍 | 只重放 R0，`git_commit` 不自动重放；`AM_RESUME_FROM_JOURNAL=0` 回旧补门 |
| CLI 路由不稳 | CLI 非零退出率 > 20% | `AM_CLI_ROUTES=0` 全量回 HTTP；白名单闸单独开关 |
| worktree 与 clone/push 冲突 | push 冲突或 token 混入 `.git/config` | 默认 `AM_WORKTREE_PUSH=1` 从 worktree 直推（extraheader 单次注入）；冲突时 `=0` 退回 clone + URL-token，再 `git config --unset http.extraheader` |
| 美元预算误杀 | 单价缺失导致 USD 虚高 | `AM_BUDGET_USD=0`（默认开）；单价缺失跳过美元轨并告警 |
| 单实例锁误拦 | 异常退出留陈旧锁 | 锁内 pid 探活自动接管；`am start --force-unlock` |
| 新文件触顶 600 行 | `structure_audit.py --strict` 红 | `registry.py` 到 450 行先拆 `guard.py`/`procs.py`，不申请例外 |

## 7. 明确不做的事

1. **不把 judge / meeting / planner 换成 CLI**：短调用 + 要结构化结果，进程模型会夺走"控制流归引擎"。
2. **不上第二个状态机**：13 kind / 7 status 只活在条目域；Run 七态、Plan 九态、Node 状态不加成员、不交叉复用。
3. 不引入多进程/任务队列/Redis/Postgres：不用 `uvicorn --workers`，不换 SQLite；并发只靠短事务 + 信号量（`backend/app/llm/pool.py:169-175` 的 `slot()`）。
4. 不改监听与认证模型：仍只听 `127.0.0.1`，不加 token/CSRF/限流，不做对外服务。
5. 不做通用沙箱（容器/VM/AppContainer）：边界只做路径 + 命令 + 权限三层。
6. 不新增顶层目录：新文件都落既有 `backend/app/**` 与 `tools/`，worktree 落 `RUNS_DIR`。
7. 不为 CLI 造第二套事件协议：新事件仍走 `emit()`（`backend/app/engine/events.py:96`）。
8. 不做跨平台抽象层：Windows 优先（`taskkill`/`msvcrt`），POSIX 只给最小分支（`killpg`/`flock`）。
9. 不做 worktree 双向同步：只从 worktree 单向 push，主仓与 worktree 不同步。
