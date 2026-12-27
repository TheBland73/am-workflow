# SE Workflow

**Multi-agent orchestration × visual workflows for external coding harnesses**

Turn an idea into a working software project — with a visible process, durable records, and evidence behind every quality decision.

[![CI status](https://github.com/TheBland73/se-workflow/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/TheBland73/se-workflow/actions/workflows/ci.yml)
![Version 0.1.0](https://img.shields.io/badge/version-0.1.0-blue?style=flat-square)
![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB?style=flat-square&logo=python&logoColor=white)
![Node.js 22.12+](https://img.shields.io/badge/Node.js-22.12%2B-5FA04E?style=flat-square&logo=nodedotjs&logoColor=white)

[Interface preview](#interface-preview) · [Quick start](#quick-start) · [Architecture and layout](#architecture-and-layout) · [Run modes and configuration](#run-modes-and-configuration) · [Contributing](#contributing) · [中文](README.md)

![SE Workflow evaluation dossier](docs/evidence/ticket-18/screenshots/packaged/06-packaged-evaluation.png)

*Evaluation dossier: the rationale behind every decision stays in the workbench. Screenshot from packaged E2E test data.*

## What SE Workflow does

SE Workflow is a local multi-agent workbench for real software delivery. It turns a one-line idea into plans and tasks, delegates coding tickets to an external coding harness, and moves through revisions or convergence under evaluation rules and human decisions. It does more than generate code: it keeps the reasoning and evidence behind every trade-off.

- **Multi-agent orchestration**: eight built-in role configurations cover planning, architecture, coding, testing, review, evaluation, and repair. Coding tickets go to an external harness; the orchestrator owns context, dependencies, revision loops, and state convergence.
- **Visible process**: the local workbench includes a run overview, flow diagram and tree, node inspector, timeline, evaluation dossier, evidence files, and pending interventions.
- **Durable records**: every run writes state, events, flow diagrams, and stage artifacts to `runs/<run-id>/`. On sealing, approved documents are frozen and any missing `CHANGELOG.md` is generated.
- **Guarded quality**: contract checks, evaluation rules, human decisions, and sealing are separate steps. A finished run is never automatically treated as accepted.
- **Auditable model use**: planning runs offline by default; real model calls require `SE_PROVIDER` to be enabled explicitly. Coding tickets are always executed by the external harness selected under `[harness]`.

## Interface preview

All screenshots below come from the real workbench or packaged E2E scenarios and use test data.

| Flow and inspector | Evidence files | Human confirmation |
| --- | --- | --- |
| ![Flow diagram and node inspector](docs/assets/flow-workbench-tree.png) | ![Evidence file preview](docs/evidence/ticket-18/screenshots/packaged/07-packaged-evidence-preview.png) | ![Confirmation for a human action](docs/evidence/ticket-18/screenshots/packaged/04-packaged-confirm.png) |
| Switch between the flow diagram and tree, locate a node, and inspect its check results. | Inspect stage artifacts and evidence files for the current run. | Confirm consequential operations and see the target, consequences, and reason. |

## Architecture and layout

A run starts with an idea. Planning and orchestration turn it into coding tickets for the harness; evaluation and human decisions then trigger revision or convergence. Every stage shares the same run directory. The workbench reads that directory and submits human actions through a controlled channel.

```mermaid
flowchart LR
    Idea(["Idea"]) --> Plan["Planning & model"]
    Plan --> Orchestrator["Orchestrator"]
    Orchestrator --> Harness["External harness"]
    Harness --> Gate["Evaluation & human review"]
    Gate -->|Revise| Orchestrator
    Orchestrator --> Run[("Run artifacts")]
    Gate --> Run
    Run --> Workbench["Local workbench<br/>Web · Electron"]
```

| Path | Responsibility | Key entry points |
| --- | --- | --- |
| [src/se/](src/se/) | Python runtime: configuration, contracts, orchestration, roles, execution, evaluation, and CLI | `src/se/cli/`, `src/se/orchestrator/` |
| [src/ui/](src/ui/) | React + Vite local workbench and page server | `src/ui/src/modules/`, `src/ui/server/index.ts` |
| [src/desktop/](src/desktop/) | Electron main process, preload, renderer entry, and packaging scripts | `src/desktop/src/main/`, `src/desktop/scripts/` |
| [roles/](roles/) | Role responsibilities and prompt configuration | `roles/*/role.yaml` |
| [docs/](docs/) | Design specifications, decision index, quick start, glossary, and acceptance evidence | [docs/README.md](docs/README.md) |
| [tests/](tests/) | Python unit, contract, and end-to-end tests | `tests/e2e/` |
| [tools/](tools/) | Independent verification and helper tools | `tools/verify/` |

`runs/` and `.se/` hold local run artifacts and the worktree isolation area; both are ignored by `.gitignore`.

## Quick start

### Requirements

| Dependency | Requirement | Purpose |
| --- | --- | --- |
| Python | 3.13 (see `.python-version`) | Runtime and CLI |
| uv | Uses the repository's `uv.lock` | Install and run Python dependencies |
| Node.js | 22.12+ | Build the Web UI and Electron; the page server needs at least 22.6, while desktop builds use the higher requirement here |
| npm | Installed with Node.js | Install frontend and desktop dependencies |
| Git | A working `git` command | Worktree isolation and Git operations in `se run` |

### Install dependencies

Run from the repository root:

```bash
uv sync --locked
npm ci --prefix src/ui
npm ci --prefix src/desktop
```

For the Web workbench alone, skip the last command. All three commands install from lockfiles; after they succeed, `.venv/`, `src/ui/node_modules/`, and `src/desktop/node_modules/` are present.

### Web workbench

First obtain a `run-id` from [Usage examples](#usage-examples). Then replace `<run-id>` with that value and run from the repository root:

```bash
RUN_ID="<run-id>"
npm --prefix src/ui run build
npm --prefix src/ui run serve -- --run "$RUN_ID" --port 4173
```

When you see `page server listening on http://127.0.0.1:4173`, open that address in a browser and press `Ctrl+C` to stop. If the port is in use, try `--port 4174`, or use `--port 0` and open the address printed in the terminal.

### Electron desktop app

Development mode rebuilds the UI and then opens the desktop window:

```bash
npm --prefix src/desktop run dev
```

The Electron window connects to a backend started inside the app, so no separate page server is needed.

Production build and launch:

```bash
npm --prefix src/desktop run build
npm --prefix src/desktop run start
```

Package the Windows x64 installer and portable build:

```bash
npm --prefix src/desktop run package:win
```

Artifacts are written to `src/desktop/dist/` and are not committed. Packaging currently targets Windows x64 only and has no code signing configured.

### Verify the installation

Run these three commands from the repository root:

```bash
npm --prefix src/ui run build
npm --prefix src/desktop run typecheck
uv run pytest tests/e2e/test_run_full_flow.py -q
```

Expected results: the build ends with `✓ built in ...`, type checking prints no diagnostics and exits 0, and the E2E test prints `1 passed` and exits 0.

## Usage examples

### Example 1: End-to-end run with a real model

The repository's [se.toml](se.toml) already uses the OpenAI-compatible protocol with DeepSeek (`deepseek-chat`) and reads its key from `DEEPSEEK_API_KEY`. Real model calls happen only when `SE_PROVIDER` is enabled explicitly. Run these commands from the repository root after replacing `<your-api-key>`.

Bash / zsh:

```bash
export SE_PROVIDER=1
export DEEPSEEK_API_KEY="<your-api-key>"
RUN_ID="$(uv run se run --idea "Build a minimal todo list")"
uv run se check "$RUN_ID"
uv run se seal "$RUN_ID"
uv run se gc --all-sealed --dry-run
```

PowerShell:

```powershell
$env:SE_PROVIDER = '1'
$env:DEEPSEEK_API_KEY = '<your-api-key>'
$RUN_ID = uv run se run --idea "Build a minimal todo list"
uv run se check $RUN_ID
uv run se seal $RUN_ID
uv run se gc --all-sealed --dry-run
```

- `se run --idea <text>`: on success, stdout contains only the new `run-id`; logs go to stderr and artifacts to `runs/<run-id>/`.
- `se check <run-id>`: read-only schema, vocabulary, and reference checks. With no findings it prints nothing and exits 0; each finding is one line of `{file, rule, path, message}` JSON, and the command exits 1 when findings exist.
- `se seal <run-id>`: applies only to `completed` or `failed` runs. It prints `sealed <run-id> at <timestamp>`, writes `manifest.sealed_at`, freezes approved documents, and generates a missing `CHANGELOG.md`. Repeating it is idempotent.
- `se gc --all-sealed --dry-run`: prints the cleanup plan for sealed runs without deleting anything. Actual deletion requires `--yes`, and unsealed runs are never cleaned up.

Real models handle only the model calls used for planning, review, and evaluation. Coding tickets still go to the harness selected under `[harness]`, which defaults to the Claude Code CLI. If the CLI is missing or has not completed authorization, coding tickets wait for human handling. Keep keys in environment variables only; never put them in `se.toml`, documentation, or commit history.

### Example 2: Verify the full pipeline without an API key

To verify the installation without configuring a model or key, run the repository's offline end-to-end test:

```bash
uv run pytest tests/e2e/test_run_full_flow.py -q
```

Expected output:

```text
.                                                                        [100%]
1 passed in 13.86s
```

Timing varies by machine; `1 passed` and exit code 0 are the checks that matter. The test goes through the CLI entry point and uses a temporary directory and fake harness to complete a minimal project. The final state is `completed`, evaluation is `accepted`, all planning tasks and coding tickets are `DONE`, and `graph.json`, `events.jsonl`, `manifest.json`, and `artifacts/CHANGELOG.md` are present. No model API is called, and nothing is left in the repository's `runs/` directory.

## Run modes and configuration

`se run` has two independent execution layers: model calls are controlled by `SE_PROVIDER` and `[model]`, while coding tickets are executed according to `[harness]`. Enabling a real model does not replace the harness, and changing the harness does not change the planning mode.

| Mode | How to enable | Model-layer behavior | Key |
| --- | --- | --- | --- |
| Default offline planning | Leave `SE_PROVIDER` unset or set it to a non-truthy value | `PlanningExecutor`: deterministic, with no model API calls | Not required |
| Real Anthropic | Set `SE_PROVIDER` to a truthy value and use the `anthropic` protocol | `DirectModelExecutor` using the official Anthropic SDK | Read via `[model].api_key_env` or the SDK default |
| Real OpenAI-compatible | Set `SE_PROVIDER` to a truthy value and use the `openai` protocol | `OpenAICompatibleExecutor` calling `base_url` | Read via `[model].api_key_env` or the SDK default |

Truthy values for `SE_PROVIDER` are `1`, `true`, `yes`, and `on`, case-insensitive. `SE_MODEL_PROVIDER` overrides only the protocol (`anthropic` or `openai`); it does not supply an endpoint, model name, or key variable. When switching protocols, update `provider`, `base_url`, `name`, and `api_key_env` under `[model]` together. The repository's [se.toml](se.toml) already uses the OpenAI-compatible protocol, so the bundled configuration needs only `SE_PROVIDER` and `DEEPSEEK_API_KEY` for real model calls.

**Environment variables**

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `SE_PROVIDER` | Only for real models | Unset (off) | Explicit switch; non-truthy values always use offline planning |
| `SE_MODEL_PROVIDER` | No | `[model].provider` | Overrides only the protocol, not the other model fields |
| `DEEPSEEK_API_KEY` | For real calls with the bundled configuration | None | Key variable named by `[model].api_key_env` |
| `ANTHROPIC_API_KEY` | When switching to Anthropic | None | Read via the Anthropic configuration's `api_key_env` or the SDK default; setting it alone does not switch protocol or model |

**Common `se.toml` fields**

| Field | Repository value | Default and purpose |
| --- | --- | --- |
| `[model].provider` | `"openai"` | Defaults to `"anthropic"`; allowed values are `anthropic` and `openai` |
| `[model].base_url` | `https://api.deepseek.com/v1` | Unset; when empty, the selected SDK uses its own default endpoint |
| `[model].name` | `"deepseek-chat"` | Unset (the executor supplies a fallback); model used for planning, review, and evaluation calls, and the key for harness model mappings |
| `[model].api_key_env` | `"DEEPSEEK_API_KEY"` | Unset; names the environment variable holding the key, falling back to the SDK's default credential chain when unset, and never stores the key itself |
| `[model].max_tokens` | `16384` | Defaults to `8192`; output token limit for a single model response |
| `[harness].default` | Not overridden | Defaults to `"claude"`; harness configuration used for coding tickets |
| `[harness].claude_bin` / `claude_args` | Not overridden | Default to `"claude"` and an empty list; locate the Claude Code CLI and add startup arguments, or point to an offline fake CLI |
| `[harness.claude_models]` | `"deepseek-chat" = "deepseek-v4.1-flash"` | Empty mapping by default; maps `[model].name` to the harness-side model identifier |
| `[evaluation].max_revisions` | Not overridden | Defaults to `2`; evaluation revision budget |
| `[evaluation].author_revision_chunk_chars` | `10000` | Defaults to `8000`; per-chunk character budget for author revisions |

**Web workbench arguments**

| Argument | Default | Description |
| --- | --- | --- |
| `--run <run-id>` | Required | Run to display; must be a single valid path segment |
| `--port <port>` | `4173` | Listening port; `0` lets the operating system pick a free port |
| `--runs-dir <path>` | `runs` | Root directory for runs; relative paths resolve from the repository root |
| `--assets-dir <path>` | `src/ui/dist` | Built frontend static assets |

The page server binds only to `127.0.0.1`. Unsealed runs accept human interventions and saved layouts through controlled endpoints; sealed runs remain readable, and write requests receive `409`.

## Known boundaries and roadmap

- **Coding depends on an external harness**: planning can run fully offline, but coding tickets are always delegated to `[harness]`. The default Claude Code CLI must be installed and authorized on the machine; otherwise the run waits for human handling.
- **Real models are opt-in**: neither the default configuration nor CI calls real models. Real calls need `SE_PROVIDER`, an available model endpoint, and a key, and are subject to network and quota limits.
- **Offline verification is not model-quality evaluation**: the deterministic E2E suite uses a fake harness and offline planning to verify flow, contracts, and the interface. It does not measure the quality of real model output.
- **Desktop delivery scope**: Electron build, installer, and portable package are verified on Windows x64. Code signing and automatic updates are not configured, and installers are not distributed through Git.
- **Local-first**: the page server binds only to loopback and run data stays in local directories. This is not a hosted, multi-user collaboration service.

| Roadmap area | Current state and next step |
| --- | --- |
| UI engineering gates | Build and Vitest today; add UI lint, typecheck, and generated-schema checks before making them formal gates |
| Desktop release pipeline | Development, build, packaging, and offline E2E exist; add code signing, automatic updates, and an official release channel |
| Real-model regression | GitHub CI currently runs offline tests only; add explicit, environment-key-gated regression runs against real providers |

The roadmap describes engineering direction, not committed delivery dates.

## Contributing

Report problems through GitHub Issues or open a Pull Request. The repository's [CODEOWNERS](.github/CODEOWNERS) assigns the entire repository to [@TheBland73](https://github.com/TheBland73) for review and maintenance.

- Work on a dedicated branch named `feat/<no>-<slug>`; do not push directly to `main`.
- Keep each PR focused on one independently verifiable change, including its interfaces, documentation, and tests.
- Include the verification commands you actually ran and their output in the PR; “works locally” is not evidence.

Run the full gate from the repository root before submitting:

```bash
npm --prefix src/ui run build
uv run ruff check .
uv run ruff format --check .
uv run mypy src/se
uv run pytest -q
npm --prefix src/ui test
```

Build the UI before running the full `pytest` suite. The default configuration runs all Python tests except those marked `live`, including offline E2E. The current UI gate is the production build plus Vitest.

Desktop verification:

```bash
npm --prefix src/desktop run typecheck
npm --prefix src/desktop test
npm --prefix src/desktop run build
npm --prefix src/desktop run test:e2e
```

Desktop typecheck, Vitest, build, and E2E are currently local steps; GitHub CI does not run them yet. GitHub Actions runs Python (Ubuntu + Windows), UI, and offline E2E jobs on pushes to `main`, Pull Requests, and manual dispatch. See [ci.yml](.github/workflows/ci.yml).

## Further reading

| Document | Contents |
| --- | --- |
| [Quick start](docs/QUICKSTART.md) | Installation, builds, tests, CLI, and local UI in a clean environment |
| [Design document index](docs/README.md) | Specifications for scope, runtime, orchestration, execution, contracts, observability, and infrastructure |
| [UI specification](docs/spec-ui.md) | Observable data, page information architecture, and human interaction boundaries |
| [Flow workbench](docs/flow-workbench.md) | Flow diagram, tree view, node inspector, saved layouts, and sealed read-only boundaries |
| [Desktop E2E and packaging](docs/step18-e2e-package.md) | Real Electron scenarios, Windows installers, and acceptance evidence |
| [Glossary](docs/glossary.md) | Shared project terminology and conceptual boundaries |

## License and contact

This project is released under the [MIT License](LICENSE), copyright © 2026 TheBland73.

- Maintenance and code review: [@TheBland73](https://github.com/TheBland73), see [CODEOWNERS](.github/CODEOWNERS).
- Repository: [github.com/TheBland73/se-workflow](https://github.com/TheBland73/se-workflow).
- Questions and suggestions: open a GitHub Issue or Pull Request.
- Chinese version: [README.md](README.md).
