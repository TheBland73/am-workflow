# SE Workflow

本仓库是 SE 多智能体软件工程系统的 v1 离线编排器、文档契约检查器、评价门与本地可视化界面。

## 前置条件

- Python **3.13**（见 `.python-version`）
- [uv](https://docs.astral.sh/uv/) 与 `uv.lock` 锁文件
- Node.js **22**（建议 22.6 或更新，供 Vitest 与 `node --experimental-strip-types` 页面服务使用）

## 安装与构建

```bash
uv sync --locked
npm ci --prefix src/ui
npm --prefix src/ui run build
```

## 质量门禁

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src/se
uv run pytest -q
npm --prefix src/ui test
```

完整本地/CI 等价步骤见 [`docs/QUICKSTART.md`](docs/QUICKSTART.md)。CI 配置在 `.github/workflows/ci.yml`，包含 Python Ubuntu + Windows 矩阵、UI job 与离线 e2e job。

## CLI 命令

```bash
uv run se --help
uv run se run --idea "做一个最小待办清单"
uv run se check <run-id>
uv run se seal <run-id>
uv run se gc --all-sealed --dry-run
```

- `se run --idea <text>`：创建 run 并驱动计划/编码/评价闭环；默认使用确定性的 `PlanningExecutor`，**默认离线、不联网、不需要 API key**。完整离线演练可把 `se.toml` 的 `[harness]` 指向本地假 CLI（参见 `tests/conftest.py` / `tests/e2e/test_run_full_flow.py`）。
- `se check <run-id>`：只读运行 C 域的 `check-schema` / `check-vocab` / `check-refs`，每条 finding 输出为一行 `{file, rule, path, message}` JSON，退出码 0/1。
- `se seal <run-id>`：只对 `completed` / `failed` run 生效，幂等补写 `manifest.sealed_at`、把已批准文档转 `frozen` 并生成缺失的 `CHANGELOG.md`；已封存 run 为 no-op。
- `se gc`：只清理已封存的整 run 目录；只打印计划，实际删除必须同时显式给出 `--yes`。

## 真实模型 provider（显式开关）

**默认（不设置 `SE_PROVIDER`）** 时，`se.run` 使用确定性假规划器 `PlanningExecutor`，完全离线、不联网、不需要 API key。

只有显式设置 `SE_PROVIDER=1`（也接受 `true` / `yes` / `on`）才会启用真实模型 provider（`DirectModelExecutor` 或 `OpenAICompatibleExecutor`）；真实 provider 通过用户环境变量提供的 API key/凭据访问模型，例如：

```bash
# Anthropic provider 需要用户自行通过环境变量提供 key
SE_PROVIDER=1 ANTHROPIC_API_KEY="<your-api-key>" uv run se run --idea "做一个最小待办清单"
```

仓库自带的 `se.toml` 的 `[model]` 使用 OpenAI 兼容配置（`api_key_env = "DEEPSEEK_API_KEY"`），对应方式：

```bash
SE_PROVIDER=1 DEEPSEEK_API_KEY="<your-api-key>" uv run se run --idea "做一个最小待办清单"
```

不要把真实 key、token 或凭据写进仓库文件；文档与提交历史中只允许出现环境变量名或占位符。

## 本地 UI

先构建 UI，再启动本地页面服务（只绑定 `127.0.0.1:4173`）：

```bash
npm --prefix src/ui run build
npm --prefix src/ui run serve -- --run <run-id> --port 4173
```

打开 `http://127.0.0.1:4173/` 查看该 run 的只读视图。`runs/` 与 `.se/` 是运行层与隔离区产物，已被 `.gitignore` 忽略，不随仓库提交。

## 文档与边界

- 快速上手：[`docs/QUICKSTART.md`](docs/QUICKSTART.md)
- 域规格与决策索引：[`docs/README.md`](docs/README.md)
- 规格中尚未实现的 UI lint / typecheck / 分层测试脚本与 schema 生成流水线登记在 `BACKLOG.json` #67 / #68，CI 不为缺失命令伪装绿灯。
- 阶段 5 只做离线验证；真实模型调用与教务系统端到端验收留在后续阶段。
