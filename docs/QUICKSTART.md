# QUICKSTART · 干净环境上手

本文从一台只装有前置工具的新机器开始，走通安装、构建、测试、离线 CLI 与本地 UI。文中命令均不依赖本机残留的 `.venv`、`node_modules`、`.se/` 或 `runs/`。

## 1. 前置工具

- Python **3.13**（仓库根 `.python-version` 固定为 `3.13`）
- uv（Python 环境与锁文件 `uv.lock` 管理）
- Node.js **22**（必须 22.6 或更新；`node --experimental-strip-types` 页面服务与 Vitest 需要）与 npm（UI 锁文件 `src/ui/package-lock.json`）
- Git（`se run` 的 worktree 隔离与合并回 `main` 需要）

检查版本：

```bash
python --version
uv --version
node --version
npm --version
git --version
```

## 2. 安装依赖与构建

在仓库根执行：

```bash
uv sync --locked
npm ci --prefix src/ui
npm --prefix src/ui run build
```

`uv sync --locked` 只按 `uv.lock` 安装；`npm ci --prefix src/ui` 只按 `src/ui/package-lock.json` 安装；`npm --prefix src/ui run build` 生成 `src/ui/dist/`（页面服务与 pytest UI e2e 都需要它）。

## 3. 质量门禁与测试

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src/se
uv run pytest -q
npm --prefix src/ui test
```

- `uv run pytest -q` 运行全量 Python 测试（含离线 e2e；`live` 标记由配置默认排除）。
- `npm --prefix src/ui test` 运行 Vitest 前端/页面服务测试。
- 当前仓库没有实现 UI `lint` / `typecheck` / `gen:check` 等脚本，也尚未建立 schema 生成流水线；这些规格差异登记在 `BACKLOG.json` #67 / #68，CI 不会用占位或吞错命令假装通过。

## 4. 离线规划与 CLI

默认（不设置 `SE_PROVIDER`）时，`se run` 的规划阶段使用确定性假规划器 `PlanningExecutor`：不调用模型 API、不联网、不需要 API key。先看帮助，再执行默认规划入口：

```bash
uv run se --help
uv run se run --idea "做一个最小待办清单"
```

注意：`se run` 的编码票仍由 `se.toml` 的 `[harness]` 指定的本地 CLI 执行，仓库默认 `claude` 需要本机安装并授权该 CLI；若要完全离线跑完整 `se run`，先把 `[harness]` 的 `claude_bin` / `claude_args` 指向本地离线假 CLI（参考 `tests/conftest.py` 的 `fake_harness_toml` 与 `tests/e2e/test_run_full_flow.py`，例如把命令指向最小假脚本并保持无网络），否则编码票会进入等待人工处理而常驻。成功时 `se run` 输出新的 `run-id`，运行产物写到当前目录 `runs/<run-id>/`。

拿到 `<run-id>` 后可运行只读检查与封存：

```bash
uv run se check <run-id>
uv run se seal <run-id>
uv run se gc --all-sealed --dry-run
```

- `se check <run-id>`：只读运行 `check-schema`、`check-vocab`、`check-refs`，每条 finding 输出一行 `{file, rule, path, message}` JSON；干净退出 0，有问题退出 1。
- `se seal <run-id>`：只对 `completed` / `failed` run 生效；幂等补写 `manifest.sealed_at`（最后写入）、把已批准文档转为 `frozen` 并生成缺失的 `CHANGELOG.md`；已封存 run 为 no-op。
- `se gc --all-sealed --dry-run`：只打印将删除 / 跳过的 run，不实际删除。`--all-sealed` 与 `--older-than <N>d|h|m` 必须二选一；未封存 run 永不删除，损坏 run 跳过并最终退出 1；实际删除必须显式加 `--yes`（缺少时打印计划并退出 2）。

## 5. 启动本地 UI

先确保已构建 `src/ui/dist/`，然后：

```bash
npm --prefix src/ui run serve -- --run <run-id> --port 4173
```

页面服务绑定 `127.0.0.1:4173`（`--port` 可覆盖，常用端口为 4173），打开 `http://127.0.0.1:4173/` 查看该 run 的只读视图；关闭终端或 Ctrl+C 结束进程。

## 6. 真实模型 provider（仅在显式开启时）

只有显式设置 `SE_PROVIDER=1`（也接受 `true` / `yes` / `on`）才会切换到真实模型 provider（`DirectModelExecutor` / `OpenAICompatibleExecutor`），并由用户通过自己的环境变量提供 key；默认不需要也不需要设置 key。

真实 provider 的协议、endpoint、模型名与 `api_key_env` 由 `se.toml` 的 `[model]` 决定：仓库自带 `se.toml` 是 OpenAI 兼容配置（`provider = "openai"`、`base_url = "https://api.deepseek.com/v1"`、`name = "deepseek-chat"`、`api_key_env = "DEEPSEEK_API_KEY"`）。使用仓库自带配置的显式开关示例：

```bash
SE_PROVIDER=1 DEEPSEEK_API_KEY="<your-api-key>" uv run se run --idea "做一个最小待办清单"
```

`SE_MODEL_PROVIDER` 只覆盖协议选择；若要切换到 Anthropic 等其它协议，需同时修改 `se.toml` `[model]` 的 `provider`、`base_url`、`name` 与 `api_key_env`，再通过对应环境变量提供 key。请只通过环境变量提供真实 key，不要写入 `se.toml`、文档或提交到 git。

## 7. 可选清理与忽略目录

`runs/` 与 `.se/` 是运行产物和隔离区，由 `.gitignore` 忽略。清理已封存 run 只使用 `se gc`（整 run 目录删除），不要手工裁剪 run 内部文件；`.se/worktrees/` 不由 `se gc` 触碰。

**警告：** 以下命令会删除所有已封存 run（包括刚才用于查看 UI 的 `<run-id>`），只在确认不再需要这些 run 时执行：

```bash
uv run se gc --all-sealed --yes
```

需要按时间清理时改用 `--older-than <N>d|h|m`（例如 `--older-than 7d`），同样先 `--dry-run` 查看计划。
