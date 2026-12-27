# SE Workflow

**多智能体编排 × 外接 Harness 的可视化工作流**

把想法变成可运行的软件项目：过程看得见，痕迹留得住，质量有依据。

[![CI 状态](https://github.com/TheBland73/se-workflow/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/TheBland73/se-workflow/actions/workflows/ci.yml)
![版本 0.1.0](https://img.shields.io/badge/version-0.1.0-blue?style=flat-square)
![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB?style=flat-square&logo=python&logoColor=white)
![Node.js 22.12+](https://img.shields.io/badge/Node.js-22.12%2B-5FA04E?style=flat-square&logo=nodedotjs&logoColor=white)

[界面预览](#界面预览) · [快速开始](#快速开始) · [架构与目录](#架构与目录) · [运行模式与配置](#运行模式与配置) · [贡献](#贡献) · [English](README.en.md)

![SE Workflow 的评价档案界面](docs/evidence/ticket-18/screenshots/packaged/06-packaged-evaluation.png)

*评价档案：把每一轮取舍的依据留在工作台里。图为打包版 E2E 测试数据。*

## 项目定位与核心能力

SE Workflow 是一个面向真实软件交付的本地多智能体工作台。它把一句话想法拆成计划与任务，交由外部编码 Harness 执行具体编码票，并在评价规则与人工裁决的共同约束下推进返工或收敛。它不只生成代码，也留下每次取舍的依据。

- **多智能体编排**：仓库内置 8 个角色配置，覆盖规划、架构、编码、测试、审查、评价与修复等职责。编码票交给外部 Harness，编排器负责上下文、依赖、返工与状态收敛。
- **过程可视**：本地工作台提供运行总览、流程图与树、节点检查器、时间线、评价档案、证据文件与待处理干预。
- **痕迹可查**：每次运行都会在 `runs/<run-id>/` 写入状态、事件、流程图与阶段产物；封存后，已批准文档转为冻结状态，并补齐缺失的 `CHANGELOG.md`。
- **质量可守**：契约检查、评价规则、人工裁决与封存是彼此独立的环节。“运行结束”不会被自动当作“通过验收”。
- **调用可审计**：规划默认离线运行；只有显式开启 `SE_PROVIDER` 才会调用真实模型。编码票始终由 `[harness]` 指向的外部 Harness 执行。

## 界面预览

以下截图来自仓库内的真实工作台与打包版 E2E 场景，均使用测试数据。

| 流程与检查器 | 证据文件 | 人工确认 |
| --- | --- | --- |
| ![流程图与节点检查器](docs/assets/flow-workbench-tree.png) | ![证据文件预览](docs/evidence/ticket-18/screenshots/packaged/07-packaged-evidence-preview.png) | ![人工操作二次确认](docs/evidence/ticket-18/screenshots/packaged/04-packaged-confirm.png) |
| 在流程图与树之间切换，定位节点并查看检查结果。 | 查看当前 run 的阶段产物与证据文件。 | 对关键操作二次确认，明确目标、后果与理由。 |

## 架构与目录

一次运行从想法出发，经过规划与编排，把编码票交给 Harness，再由评价与人工裁决决定是否返工。所有阶段共用同一份运行目录；工作台读取它，并通过受控通道提交人工操作。

```mermaid
flowchart LR
    Idea(["一句话想法"]) --> Plan["规划与模型"]
    Plan --> Orchestrator["编排器"]
    Orchestrator --> Harness["外接 Harness"]
    Harness --> Gate["评价与人工裁决"]
    Gate -->|修订| Orchestrator
    Orchestrator --> Run[("运行产物")]
    Gate --> Run
    Run --> Workbench["本地工作台<br/>Web · Electron"]
```

| 路径 | 职责 | 关键入口 |
| --- | --- | --- |
| [src/se/](src/se/) | Python 运行层：配置、契约、编排、角色、执行、评价与 CLI | `src/se/cli/`、`src/se/orchestrator/` |
| [src/ui/](src/ui/) | React + Vite 本地工作台与页面服务 | `src/ui/src/modules/`、`src/ui/server/index.ts` |
| [src/desktop/](src/desktop/) | Electron 主进程、预加载、渲染入口与打包脚本 | `src/desktop/src/main/`、`src/desktop/scripts/` |
| [roles/](roles/) | 角色职责与提示词配置 | `roles/*/role.yaml` |
| [docs/](docs/) | 设计规格、决策索引、快速上手、术语与验收证据 | [docs/README.md](docs/README.md) |
| [tests/](tests/) | Python 单元、契约与端到端测试 | `tests/e2e/` |
| [tools/](tools/) | 独立校验脚本与辅助工具 | `tools/verify/` |

`runs/` 与 `.se/` 是本地运行产物与工作树隔离区，已被 `.gitignore` 忽略。

## 快速开始

### 环境要求

| 依赖 | 要求 | 用途 |
| --- | --- | --- |
| Python | 3.13（见 `.python-version`） | 运行层与 CLI |
| uv | 使用仓库的 `uv.lock` | 安装与运行 Python 依赖 |
| Node.js | 22.12+ | 构建 Web UI 与 Electron；页面服务最低要求 22.6，这里按桌面构建要求准备 |
| npm | 随 Node.js 安装 | 安装前端与桌面依赖 |
| Git | 可用的 `git` 命令 | `se run` 的工作树隔离与 Git 操作 |

### 安装依赖

在仓库根执行：

```bash
uv sync --locked
npm ci --prefix src/ui
npm ci --prefix src/desktop
```

只使用 Web 工作台时，可以跳过最后一条。三条命令均按锁文件安装，成功后分别生成 `.venv/`、`src/ui/node_modules/` 与 `src/desktop/node_modules/`。

### Web 工作台

先按“使用示例”获得一个 `run-id`，再把 `<run-id>` 替换为实际值并在仓库根执行：

```bash
RUN_ID="<run-id>"
npm --prefix src/ui run build
npm --prefix src/ui run serve -- --run "$RUN_ID" --port 4173
```

看到 `page server listening on http://127.0.0.1:4173` 后，用浏览器打开该地址，按 `Ctrl+C` 停止服务。端口被占用时改用 `--port 4174` 或 `--port 0`；使用 `--port 0` 时，以终端输出的实际地址为准。

### Electron 桌面端

开发模式会先重建 UI，再启动桌面窗口：

```bash
npm --prefix src/desktop run dev
```

Electron 窗口会连接应用内启动的本机后端，不需要另行启动页面服务。

生产构建与启动：

```bash
npm --prefix src/desktop run build
npm --prefix src/desktop run start
```

打包 Windows x64 安装包与便携包：

```bash
npm --prefix src/desktop run package:win
```

产物写入 `src/desktop/dist/`，不进入版本库。当前打包范围仅限 Windows x64，且未配置代码签名。

### 验证安装

以下三条命令均在仓库根执行：

```bash
npm --prefix src/ui run build
npm --prefix src/desktop run typecheck
uv run pytest tests/e2e/test_run_full_flow.py -q
```

期望：构建输出 `✓ built in ...`，类型检查无诊断输出且退出码为 0，测试输出 `1 passed` 且退出码为 0。

## 使用示例

### 示例一：真实模型闭环

仓库自带的 [se.toml](se.toml) 已配置 OpenAI 兼容协议并指向 DeepSeek（`deepseek-chat`），密钥变量为 `DEEPSEEK_API_KEY`。只有显式开启 `SE_PROVIDER` 才会调用真实模型。以下命令在仓库根执行，先把 `<your-api-key>` 替换为真实密钥。

Bash / zsh：

```bash
export SE_PROVIDER=1
export DEEPSEEK_API_KEY="<your-api-key>"
RUN_ID="$(uv run se run --idea "做一个最小待办清单")"
uv run se check "$RUN_ID"
uv run se seal "$RUN_ID"
uv run se gc --all-sealed --dry-run
```

PowerShell：

```powershell
$env:SE_PROVIDER = '1'
$env:DEEPSEEK_API_KEY = '<your-api-key>'
$RUN_ID = uv run se run --idea "做一个最小待办清单"
uv run se check $RUN_ID
uv run se seal $RUN_ID
uv run se gc --all-sealed --dry-run
```

- `se run --idea <text>`：成功结束时，stdout 输出新的 `run-id`，日志写入 stderr；运行产物位于 `runs/<run-id>/`。
- `se check <run-id>`：只读运行 schema、词表与引用检查。没有 finding 时无输出并退出 0；每个 finding 输出一行 `{file, rule, path, message}` JSON，并以 1 退出。
- `se seal <run-id>`：仅对 `completed` / `failed` 状态的运行生效，输出 `sealed <run-id> at <timestamp>`，写入 `manifest.sealed_at`，冻结已批准文档并生成缺失的 `CHANGELOG.md`；重复执行保持幂等。
- `se gc --all-sealed --dry-run`：只打印已封存运行的清理计划，不删除任何内容。实际删除必须显式加 `--yes`；未封存运行永远不会被清理。

真实模型只接管规划、评审与评价中的模型调用；编码票仍由 `[harness]` 指向的外部 Harness 执行，默认是 Claude Code CLI。若本机没有可用的 Claude Code CLI 或未完成授权，编码票会停在等待人工处理的状态。密钥只放环境变量，不要写入 `se.toml`、文档或提交历史。

### 示例二：无需密钥验证完整链路

只想验证安装、不配置模型与密钥时，运行仓库的离线端到端用例：

```bash
uv run pytest tests/e2e/test_run_full_flow.py -q
```

期望输出：

```text
.                                                                        [100%]
1 passed in 13.86s
```

耗时随机器变化，关键是 `1 passed` 与退出码 0。该用例通过 CLI 入口，在临时目录使用假 Harness 完成一个最小项目：最终状态为 `completed`，评价为 `accepted`，规划任务与编码票均为 `DONE`，`graph.json`、`events.jsonl`、`manifest.json` 与 `artifacts/CHANGELOG.md` 均已生成。全程不调用模型 API，也不会在仓库根的 `runs/` 下留下记录。

## 运行模式与配置

`se run` 有两个彼此独立的执行层：模型调用由 `SE_PROVIDER` 与 `[model]` 控制，编码票由 `[harness]` 执行。开启真实模型不会替换 Harness，更换 Harness 也不会改变规划模式。

| 模式 | 启用方式 | 模型层行为 | 密钥 |
| --- | --- | --- | --- |
| 默认离线规划 | 不设 `SE_PROVIDER`，或其值不是真值 | `PlanningExecutor`，确定性、不访问模型 API | 不需要 |
| 真实 Anthropic | `SE_PROVIDER` 为真值，且协议为 `anthropic` | `DirectModelExecutor`，使用官方 Anthropic SDK | 由 `[model].api_key_env` 或 SDK 默认读取 |
| 真实 OpenAI 兼容 | `SE_PROVIDER` 为真值，且协议为 `openai` | `OpenAICompatibleExecutor`，访问 `base_url` | 由 `[model].api_key_env` 或 SDK 默认读取 |

`SE_PROVIDER` 的真值为 `1`、`true`、`yes`、`on`，不区分大小写。`SE_MODEL_PROVIDER` 只覆盖协议选择（`anthropic` / `openai`），不补全 endpoint、模型名或密钥变量；切换协议时须同步修改 `[model]` 的 `provider`、`base_url`、`name` 与 `api_key_env`。仓库自带的 [se.toml](se.toml) 已选择 OpenAI 兼容协议；使用仓库默认配置时，只需设置 `SE_PROVIDER` 与 `DEEPSEEK_API_KEY`。

**环境变量**

| 变量 | 是否必填 | 默认 | 作用 |
| --- | --- | --- | --- |
| `SE_PROVIDER` | 仅真实模型时 | 未设置（关闭） | 显式开关；非真值时一律走离线规划 |
| `SE_MODEL_PROVIDER` | 否 | `[model].provider` | 只覆盖协议，不覆盖其他字段 |
| `DEEPSEEK_API_KEY` | 使用仓库默认真实配置时 | 无 | `[model].api_key_env` 指向的密钥变量 |
| `ANTHROPIC_API_KEY` | 切换到 Anthropic 时 | 无 | 由 Anthropic 配置的 `api_key_env` 或 SDK 默认读取；仅设置该变量不会切换协议与模型 |

**`se.toml` 常用字段**

| 配置项 | 仓库现值 | 默认值与说明 |
| --- | --- | --- |
| `[model].provider` | `"openai"` | 默认 `"anthropic"`；取值为 `anthropic` 或 `openai` |
| `[model].base_url` | `https://api.deepseek.com/v1` | 未设置；为空时由所选 SDK 使用自身默认端点 |
| `[model].name` | `"deepseek-chat"` | 未设置（执行器提供回退值）；用于规划、评审与评价的模型调用，也是 Harness 模型映射键 |
| `[model].api_key_env` | `"DEEPSEEK_API_KEY"` | 未设置；由该环境变量名读取密钥，未设置时走 SDK 默认凭据链，本项不保存密钥本身 |
| `[model].max_tokens` | `16384` | 默认 `8192`；单次模型回复的输出上限 |
| `[harness].default` | 未覆盖 | 默认 `"claude"`；编码票使用的 Harness 配置 |
| `[harness].claude_bin` / `claude_args` | 未覆盖 | 默认 `"claude"` 与空列表；用于定位 Claude Code CLI 并附加启动参数，也可指向离线假 CLI |
| `[harness.claude_models]` | `"deepseek-chat" = "deepseek-v4.1-flash"` | 默认空映射；把 `[model].name` 映射为 Harness 侧的模型标识 |
| `[evaluation].max_revisions` | 未覆盖 | 默认 `2`；评价返工预算 |
| `[evaluation].author_revision_chunk_chars` | `10000` | 默认 `8000`；作者修订时单段字符预算 |

**Web 工作台启动参数**

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--run <run-id>` | 必填 | 要查看的 run-id，必须是单个合法的路径段 |
| `--port <port>` | `4173` | 监听端口；`0` 表示由系统分配空闲端口 |
| `--runs-dir <path>` | `runs` | 运行根目录；相对路径以仓库根为基准解析 |
| `--assets-dir <path>` | `src/ui/dist` | 已构建的前端静态资源目录 |

页面服务只监听 `127.0.0.1`。未封存运行可以通过受控端点提交人工干预并保存布局；封存后页面仍可阅读，但写入请求会返回 `409`。

## 已知边界与路线图

- **执行依赖外部 Harness**：规划可以完全离线，但编码票始终交给 `[harness]`。默认的 Claude Code CLI 需要本机安装并完成授权，否则运行会等待人工处理。
- **真实模型需要显式选择**：默认配置与 CI 都不调用真实模型；真实模型调用需要 `SE_PROVIDER`、可用的模型端点与密钥，并受网络与配额影响。
- **离线验证不等于模型质量评估**：确定性 E2E 用假 Harness 与离线规划验证流程、契约和界面，不衡量真实模型的输出质量。
- **桌面交付范围**：已验证 Windows x64 的 Electron 构建、安装包与便携包；当前未配置代码签名与自动更新，安装包不随 Git 分发。
- **本地优先**：页面服务只绑定回环地址，运行数据保存在本机目录，当前形态不是托管式多人协作服务。

| 路线图方向 | 当前状态与下一步 |
| --- | --- |
| UI 工程门禁 | 目前为构建与 Vitest；后续补齐 UI 的 lint、typecheck 与 schema 生成检查，再接入正式门禁 |
| 桌面发布链路 | 开发、构建、打包与离线 E2E 已有；后续补代码签名、自动更新与正式发布渠道 |
| 真实模型回归 | GitHub CI 当前只跑离线用例；后续增加由环境密钥显式触发的真实 provider 回归 |

路线图描述工程方向，不代表承诺的交付时间。

## 贡献

欢迎通过 GitHub Issues 报告问题，或提交 Pull Request。仓库的 [CODEOWNERS](.github/CODEOWNERS) 将全仓库指定给 [@TheBland73](https://github.com/TheBland73) 负责审核与维护。

- 从独立分支开始改动，分支命名为 `feat/<no>-<slug>`，不要直接向 `main` 推送。
- 每个 PR 只解决一个可独立验收的问题，并把接口、文档与测试一起更新。
- 在 PR 中附上实际执行的验证命令与输出，不要只写“本地通过”。

提交前在仓库根运行完整门禁：

```bash
npm --prefix src/ui run build
uv run ruff check .
uv run ruff format --check .
uv run mypy src/se
uv run pytest -q
npm --prefix src/ui test
```

先构建 UI，再运行全量 `pytest`。默认配置会执行除 `live` 外的全部 Python 测试，包括离线 E2E；UI 当前的门禁是生产构建与 Vitest。

桌面端验证：

```bash
npm --prefix src/desktop run typecheck
npm --prefix src/desktop test
npm --prefix src/desktop run build
npm --prefix src/desktop run test:e2e
```

桌面端的类型检查、Vitest、构建与 E2E 目前需在本机执行，GitHub CI 尚未接入这些步骤。GitHub Actions 在推送到 `main`、Pull Request 与手动触发时运行 Python（Ubuntu + Windows）、UI 与离线 E2E 任务，配置见 [ci.yml](.github/workflows/ci.yml)。

## 延伸阅读

| 文档 | 内容 |
| --- | --- |
| [快速上手](docs/QUICKSTART.md) | 干净环境的安装、构建、测试、CLI 与本地 UI |
| [设计文档索引](docs/README.md) | 范围、运行时、编排、执行、契约、可观测性与基建规格 |
| [UI 规格](docs/spec-ui.md) | 可观测数据、页面信息架构与人机交互边界 |
| [流程工作台](docs/flow-workbench.md) | 流程图、树视图、节点检查器、布局持久化与封存只读边界 |
| [桌面端 E2E 与打包](docs/step18-e2e-package.md) | Electron 真实链路场景、Windows 安装包与验收证据 |
| [术语表](docs/glossary.md) | 项目统一术语与概念边界 |

## 许可证与联系

本项目以 [MIT License](LICENSE) 开源，版权归 © 2026 TheBland73 所有。

- 维护与代码审查：[@TheBland73](https://github.com/TheBland73)，详见 [CODEOWNERS](.github/CODEOWNERS)。
- 仓库地址：[github.com/TheBland73/se-workflow](https://github.com/TheBland73/se-workflow)。
- 问题与建议：请提交到 GitHub Issues 或 Pull Requests。
- English version: [README.en.md](README.en.md)。
