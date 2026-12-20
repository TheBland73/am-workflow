# QUICKSTART · 干净环境上手

本文从一台只装有前置工具的新机器开始，走通安装、构建、测试、离线 CLI 与本地 UI。文中命令均不依赖本机残留的 `.venv`、`node_modules`、`.se/` 或 `runs/`。

## 1. 前置工具

- Python **3.13**（仓库根 `.python-version` 固定为 `3.13`）
- uv（Python 环境与锁文件 `uv.lock` 管理）
- Node.js **22**（建议 22.6+）与 npm（UI 锁文件 `src/ui/package-lock.json`）

检查版本：

```bash
python --version
uv --version
node --version
npm --version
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

## 4. 离线运行 CLI

默认（不设置 `SE_PROVIDER`）时，`se run` 的规划阶段使用确定性假规划器 `PlanningExecutor`：**完全离线、不联网、不需要 API key**。先看帮助，再做一次离线 run：

```bash
uv run se --help
uv run se run --idea "做一个最小待办清单"
```

`se run` 会输出新的 `run-id`，并把运行产物写到当前目录的 `runs/<run-id>/`；需要编码阶段的完整离线演练时，可在 `se.toml` 的 `[harness]` 里把 `claude_bin` / `claude_args` 指向本地假 CLI（参见 `tests/conftest.py` 的 `fake_harness_toml` 与 `tests/e2e/test_run_full_flow.py`），全程不访问网络、不需要真实 key。

拿到 `<run-id>` 后可运行其余三条命令：

```bash
uv run se check <run-id>
uv run se seal <run-id>
uv run se gc --all-sealed --dry-run
uv run se gc --all-sealed --yes
```

- `se check <run-id>`：只读运行 `check-schema`、`check-vocab`、`check-refs`，每条 finding 输出一行 `{file, rule, path, message}` JSON；干净退出 0，有问题退出 1。
- `se seal <run-id>`：只对 `completed` / `failed` run 生效；幂等补写 `manifest.sealed_at`（最后写入）、把已批准文档转为 `frozen` 并生成缺失的 `CHANGELOG.md`；已封存 run 为 no-op。
- `se gc`：只清理 `manifest.sealed_at` 非空且 `state.status` 为 `completed` / `failed` 的整 run 目录。`--dry-run` 只打印计划；实际删除必须显式加 `--yes`；未封存 run 永不删除，损坏 run 会被跳过并报告。`--older-than <N>d|h|m` 与 `--all-sealed` 二选一。

## 5. 启动本地 UI

先确保已构建 `src/ui/dist/`，然后：

```bash
npm --prefix src/ui run serve -- --run <run-id> --port 4173
```

页面服务绑定 `127.0.0.1:4173`（`--port` 可覆盖，常用端口为 4173），打开 `http://127.0.0.1:4173/` 查看该 run 的只读视图；关闭终端或 Ctrl+C 结束进程。

## 6. 真实模型 provider（仅在显式开启时）

只有显式设置 `SE_PROVIDER=1` 才会切换到真实模型 provider（`DirectModelExecutor` / `OpenAICompatibleExecutor`），并由用户自己的环境变量提供 key；默认不需要也不需要设置 key。

```bash
SE_PROVIDER=1 ANTHROPIC_API_KEY="<your-api-key>" uv run se run --idea "做一个最小待办清单"
```

或使用仓库 `se.toml` 自带的 OpenAI 兼容 provider：

```bash
SE_PROVIDER=1 DEEPSEEK_API_KEY="<your-api-key>" uv run se run --idea "做一个最小待办清单"
```

请只通过环境变量提供真实 key，不要写入 `se.toml`、文档或提交到 git。`SE_PROVIDER=true` / `yes` / `on` 等价于 `1`。

## 7. 清理与忽略目录

`runs/` 与 `.se/` 是运行产物和隔离区，由 `.gitignore` 忽略。清理已封存 run 只使用 `se gc`（整 run 目录删除），不要手工裁剪 run 内部文件；`.se/worktrees/` 不由 `se gc` 触碰。
