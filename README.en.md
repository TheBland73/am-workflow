<p align="center">
  <img src="docs/assets/se-workflow-mark.svg" width="120" height="120" alt="SE Workflow brand mark: an oblique S-shaped river on an electric-blue rounded tile, with a white main current and a sky-blue companion widening toward the near edge">
</p>

<h1 align="center">SE Workflow</h1>

<p align="center"><strong>Multi-agent orchestration × visual workflows for external coding harnesses</strong></p>

Turn an idea into a working software project through structured multi-agent discussion, independent proposal evaluation, and evidence behind every quality decision.

[![CI status](https://github.com/TheBland73/se-workflow/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/TheBland73/se-workflow/actions/workflows/ci.yml)
![Version 0.1.0](https://img.shields.io/badge/version-0.1.0-blue?style=flat-square)
![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB?style=flat-square&logo=python&logoColor=white)
![Node.js 22.12+](https://img.shields.io/badge/Node.js-22.12%2B-5FA04E?style=flat-square&logo=nodedotjs&logoColor=white)

[Key design choices](#key-design-choices) · [Interface preview](#interface-preview) · [Quick start](#quick-start) · [Architecture and layout](#architecture-and-layout) · [Planning and evaluation](#multi-agent-planning-and-evaluation) · [Run modes and configuration](#run-modes-and-configuration) · [Contributing](#contributing) · [中文](README.md)

![SE Workflow evaluation dossier](docs/assets/evaluation-dossier.png)

*Evaluation dossier: the rationale behind every round stays in the workbench. Body, status, and section text use a restrained type scale; screenshot from a real local run in the current workbench.*

## Overview

SE Workflow is a local multi-agent workbench for real software delivery. Eight role configurations cover product, architecture, planning, coding, testing, review, repair, and evaluation. It turns a one-line idea into a reviewable proposal and executable tasks, then delegates implementation to an external coding harness. The process is built around explicit constraints, evaluation, and evidence rather than code generation alone.

## Key design choices

These design choices run through multi-agent discussion, proposal evaluation, delivery, and run records.

| Mechanism | Common approach | What SE Workflow does |
| --- | --- | --- |
| Structured multi-agent discussion | Open-ended chat summarized by one model | `pm → architect → planner` speak in a fixed order. Every speech is a validated document ticket with `claim`, `evidence`, `risk`, `response_to`, and `stop`. The discussion ends on any stop or a risk-free round, runs for at most 3 rounds, and carries unresolved risks in `open_questions`. |
| Three independent evaluation seats with a rule gate | Voting among models, or a lead reviewer deciding | `requirement`, `feasibility`, and `delivery` are called independently in the same round and never see one another's drafts. A pure-code rule engine returns `pass`, `revise`, or `needs_human`; a valid blocker is never outvoted by a majority. |
| Evaluate the proposal before entering implementation | Quality checks run after code is complete | Goal and proposal are frozen as immutable snapshots. Only a valid `AcceptanceRecord` bound to the matching version and hash unlocks requirements and downstream planning; stale acceptance records are rejected. |
| A traceable evidence chain | Only a chat transcript or the latest files are kept | Goal, proposal revisions, three-seat reviews, automatic decisions, author responses, human decisions, and acceptance records are retained and hash-linked. Formal records use atomic writes and never overwrite earlier rounds. |
| Planning models decoupled from the coding harness | Locked to one model or one agent runtime | Planning, review, and evaluation support Anthropic and OpenAI-compatible protocols, while coding tickets go to the external `[harness]`. Default offline planning plus a fake harness replays the full E2E path deterministically; real models are explicit opt-in. |
| A visible process with controlled human intervention | Only terminal logs and final outputs are observed | The local Web/Electron workbench presents run overview, flow diagram and tree, node inspector, timeline, evaluation dossier, evidence files, and pending interventions. In the desktop app, Home can also switch the run viewing source, restore the default, and reopen recent directories. Consequential actions require confirmation; sealed runs become read-only. |

Automated tests and offline E2E cover these mechanisms. [`tools/verify/`](tools/verify/) holds independent verification scripts written outside the implementation, and key fixes have "break it and red, restore it and green" mutation evidence. [`docs/evidence/`](docs/evidence/) archives real Chromium/CDP runs and packaged Windows desktop runs. See [Interface preview](#interface-preview), [Multi-agent planning and evaluation](#multi-agent-planning-and-evaluation), and [Desktop E2E and packaging](docs/step18-e2e-package.md).

## Interface preview

The screenshots below show current workbench views: Home comes from the Electron desktop app reading local run records, while Run overview and the Evaluation dossier use the read-only pages for that same real run.

| Home and run source | Run overview |
| --- | --- |
| ![Home run-record source selection](docs/assets/home-runs-source.png) | ![Run overview and health track](docs/assets/run-overview.png) |
| Choosing a project directory reads its `runs/` folder automatically; a run-record directory can also be chosen directly. | The goal uses body text size, and a project-name summary that duplicates the goal is hidden. |

### Run-state summaries and reading density

The workbench reads formal artifacts from the selected run directory and keeps large runs readable:

- A `state.json` larger than 2 MiB is read through a streaming summary that retains only the fields needed for status and counts; embedded ticket evidence is never loaded wholesale into the page. A truncated or unparseable file still shows an unknown status, and the workbench never guesses from a valid prefix.
- Run overview renders the goal at body size and hides a project-name summary that duplicates it, while keeping independent short project names. The evaluation dossier preserves its full wording and line breaks, with its title and key figures capped at 18px, primary body copy at 14px, and status and section headings at 16px.

## Architecture and layout

A run starts with an idea. Multi-agent discussion first shapes the goal and proposal, and three independent evaluation seats plus a rule gate decide whether to proceed. Once accepted, the work becomes requirements, a specification, design, tests, and a task list, with coding tickets delegated to the harness; verification, review, and human decisions then trigger rework or convergence. Every stage shares the same run directory. The workbench reads that directory and submits human actions through a controlled channel.

```mermaid
flowchart LR
    subgraph Planning["Planning & model: document tickets"]
        direction TB
        Discussion["Multi-agent discussion<br/>PM · Architect · Planner"] --> Proposal["Frozen goal and proposal"]
        Proposal --> Eval{"Three independent seats<br/>+ rule gate"}
        Eval -->|Revise| Proposal
        Eval -->|Valid acceptance record| Docs["Requirements → specification → design/tests → tasks"]
    end
    Idea(["Idea"]) --> Discussion
    Docs --> Orchestrator["Orchestrator"]
    Orchestrator --> Harness["External harness"]
    Harness --> Gate["Verification, review & human decisions"]
    Gate -->|Rework| Orchestrator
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

This page server still serves one explicit `--run` and has no desktop source picker or recent-directory history; those belong to the Electron desktop app and do not change the Web launch above.

### Electron desktop app

Development mode rebuilds the UI and then opens the desktop window:

```bash
npm --prefix src/desktop run dev
```

The Electron window connects to a backend started inside the app, so no separate page server is needed.

On Home, the run-records card provides a folder picker for switching sources. Selecting a project directory automatically recognizes its `runs/` folder; you can also choose a run-records directory directly. The choice is stored in Electron's local `userData/runs-source.json` and survives restarts. Home can restore the default and offer up to six recent directories (excluding the default and current source) for quick reselection. A missing saved directory or unreadable preference falls back to the default with a notice. Switching changes only where the workbench reads: it does not modify project files or redirect where newly started or already running jobs write.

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

## Multi-agent planning and evaluation

With real models enabled, planning is made up of multiple document tickets, not one model call that generates every document. Multi-agent collaboration takes two distinct forms here: discussion lets roles respond and refine in a defined order; proposal evaluation requires three independent seats whose reviews feed a deterministic rule engine. Neither is an open-ended group chat, and neither is a majority vote.

| Stage | Participants and responsibilities | How they collaborate | Convergence or handoff |
| --- | --- | --- | --- |
| Multi-agent discussion | `pm` proposes a direction; `architect` checks feasibility and architectural risk; `planner` assesses executability and ticket-splitting cost. | Each round speaks in `pm → architect → planner` order. Each speech is its own document ticket and returns a structured record with `claim`, `evidence`, `risk`, `response_to`, and `stop`. Later speakers can respond to existing records; a claim without `evidence` fails validation, and only validated speeches are appended to `artifacts/discussion.md`. | The round loop stops when any speaker sets `stop: true` or when the whole round records no risks; otherwise it runs for at most 3 rounds. Unresolved risks, with a default choice, recheck trigger, and rechecker, go into `open_questions` instead of disappearing. |
| Goal and proposal | `pm` produces the goal and proposal from the discussion. | The goal is frozen as a snapshot, then the proposal is frozen by version. These snapshots are fixed references for evaluation; revisions never overwrite older versions. | Requirements and tasks open only after the proposal is accepted. |
| Three-seat evaluation | `evaluator` reviews the proposal independently from requirements and scope (`requirement`), technical feasibility and risk (`feasibility`), and delivery and verification (`delivery`); `pm` responds as the author. | In each round, every seat gets its own model call and context and cannot see the other seats' drafts. A rule engine with no model call combines the three valid reviews and returns `pass`, `revise`, or `needs_human`. The seats do not vote, and no single valid blocker is overridden by a majority. | On `revise`, the author answers each point, produces a new proposal version, and the same seats re-review. The default budget is at most 2 proposal revisions. No progress, unresolved disagreement, exhausted budget, or a decision reserved for the user goes to a human; automation does not choose `terminate`. |
| Document expansion and handoff | Planning roles produce requirements, specification, design, tests, and a task list in order. | Only a valid acceptance record bound to the accepted proposal version unlocks downstream planning documents; tasks advance in dependency order. | Coding tickets then go to the orchestrator and external harness; results enter verification, review, and human decisions. |

Models are used for speeches, proposal documents, reviews, and revisions; code implementation still belongs to the external harness. In the default offline mode, a deterministic planning executor drives the same orchestration path but does not measure the quality of real-model discussion or review. Real model calls require explicitly enabling `SE_PROVIDER`. See the [evaluation specification](docs/spec-evaluation.md) and [execution specification](docs/spec-execution.md) for the full rules.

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
- **Run-source switching is desktop-only**: choosing a run-record source on Home, persisting it, and listing recent directories rely on the Electron native folder picker and local `userData`. The standalone Web page server still reads one run specified by `--run`. Switching affects only what the workbench reads; it does not move or rewrite run artifacts.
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
