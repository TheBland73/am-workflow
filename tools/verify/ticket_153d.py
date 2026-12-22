#!/usr/bin/env python3
"""#153d 验收：安装/版本前检、错误分类与版本写入 manifest/events。

独立 Verify Author 编写（D-098），实现方只读。只用公开入口：
``se.runtime.CliAgentExecutor.preflight`` / ``HarnessError``、``se.run``、
``se.orchestrator.Orchestrator``（公开 API，用于派发前复检这一无 hook 的窗口）、
``se.config.load_config`` 与真实 ``python -m se run`` 子进程。离线、不联网。

覆盖（对应 BACKLOG 153d acceptance）：

1. ``preflight()`` 返回 {harness, version, executable, mode}；已注册 harness 解析
   可执行文件（PATH/PATHEXT），版本不可解析→version=None 不阻塞；显式 argv 为
   mode=explicit、harness=None/version=None，不存在→not_installed；
2. 版本兼容：claude<2.0.0 / pi<1.8.0 / dsh<0.3.0 → HarnessError(kind=
   version_incompatible)，消息含当前版本、最低版本、可执行文件路径；0.3.0-rc.3
   满足 0.3.0 且原始串保留；``--version`` 里先出现 ``Node v22.19.0`` /
   ``python 3.15.3`` 等运行时 banner 时忽略 banner 行，取 harness 版本行；
3. ``se.run`` 在创建 run 目录之前前检：not_installed / version_incompatible 均
   抛 HarnessError，且不产生 runs/<run-id>；CLI 打印单行错误到 stderr、非 0、
   无 Traceback；
4. 版本写入：成功 run 的 manifest.versions.harness = "<name> <version>"，
   run_started.harness 同值；版本不可解析时 = "<name>"；显式 argv 不写
   harness 键；state.json 顶层键仍 12 个、versions.se 保留；
5. 派发前复检：run 启动前检通过后、编码票派发前删除 harness 可执行文件 →
   config_error(phase=dispatch)、T1.1 NEEDS_HUMAN、attempt 不消耗（0 次尝试、
   无 ticket/worktree、无 3 次重试）；
6. 启动失败分类：显式 argv 的 run() 子进程无法启动 → HarnessError(kind=
   launch_failed)，不是裸 OSError。
"""

from __future__ import annotations

import contextlib
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _harness_153_helper as H  # noqa: E402

import se  # noqa: E402
from se.config import load_config  # noqa: E402
from se.orchestrator import Orchestrator  # noqa: E402
from se.probe import ProbeRunner  # noqa: E402
from se.runtime import (  # noqa: E402
    CliAgentExecutor,
    HarnessError,
    PlanningExecutor,
    harness_names,
)

PREFLIGHT_KEYS = {"harness", "version", "executable", "mode"}
EXPLICIT_SCRIPT = """
import json
import os
import sys
from pathlib import Path

request = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
Path(request["run_dir"], "explicit-cwd.txt").write_text(os.getcwd(), encoding="utf-8")
Path("src").mkdir(exist_ok=True)
Path("src/app.py").write_text("print('explicit')\\n", encoding="utf-8")
envelope = {
    "files_modified": [{"path": "src/app.py", "change": "created"}],
    "evidence": [{"type": "artifact", "ref": "src/app.py", "summary": "created"}],
    "payload": {},
    "self_report": "explicit argv 153d",
}
Path(request["result_path"]).write_text(json.dumps(envelope), encoding="utf-8")
"""


@contextlib.contextmanager
def _patched_env(values: dict[str, str]) -> Iterator[None]:
    old = {key: os.environ.get(key) for key in values}
    try:
        os.environ.update(values)
        yield
    finally:
        for key, previous in old.items():
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous


def _expect_harness_error(fn: Any, label: str) -> HarnessError:
    try:
        fn()
    except HarnessError as error:
        return error
    except BaseException as error:  # noqa: BLE001 - report the raw exception type in the failure
        raise AssertionError(
            f"{label}：应抛 HarnessError，实际抛 {type(error).__name__}: {error}"
        ) from error
    raise AssertionError(f"{label}：应抛 HarnessError，实际没有抛")


def _check_error_contract() -> None:
    H._assert(issubclass(HarnessError, RuntimeError), "HarnessError 应是 RuntimeError 子类")
    for name in ("kind", "harness", "executable", "version"):
        H._assert(hasattr(HarnessError("not_installed", "x"), name), f"HarnessError 缺属性 {name}")
    for name in ("claude", "pi", "dsh"):
        H._assert(name in harness_names(), f"harness_names() 缺 {name}：{harness_names()!r}")


def _expect_not_installed_message(error: HarnessError, harness: str, binary: Path) -> None:
    message = str(error)
    H._assert("not_installed" in message, f"not_installed 消息缺 kind 字样：{message}")
    H._assert(harness in message, f"not_installed 消息缺 harness 名 {harness}：{message}")
    H._assert(binary.name in message, f"not_installed 消息缺可执行文件名 {binary.name}：{message}")
    hint = f"harness.{harness}_bin" in message or (
        f"{harness}_bin" in message and "harness" in message
    )
    H._assert(hint, f"not_installed 消息缺 harness.{harness}_bin 配置提示：{message}")
    H._assert(error.kind == "not_installed", f"kind 应为 not_installed：{error.kind!r}")
    H._assert(error.harness == harness, f"harness 属性异常：{error.harness!r}")
    H._assert(error.version is None, f"not_installed 的 version 应为 None：{error.version!r}")


# --------------------------------------------------------------------------- #
# 1. preflight success: registered harness, PATH/PATHEXT, explicit argv
# --------------------------------------------------------------------------- #


def _check_preflight_success(tmp: Path) -> None:
    work = tmp / "preflight_ok"
    work.mkdir()
    versions = {"claude": "2.9.0", "pi": "1.8.0", "dsh": "0.3.0-rc.3"}
    fakes: dict[str, H.FakeHarness] = {}
    for name, version in versions.items():
        fake = H.write_fake_harness(work, name, version=version)
        fakes[name] = fake
        preflight = CliAgentExecutor(str(fake.wrapper), timeout_s=10).preflight()
        H._assert(PREFLIGHT_KEYS <= set(preflight), f"{name} preflight 缺键：{preflight!r}")
        H._assert(preflight["harness"] == name, f"{name} preflight.harness 异常：{preflight!r}")
        H._assert(preflight["version"] == version, f"{name} preflight.version 异常：{preflight!r}")
        H._assert(preflight["mode"] == "registered", f"{name} preflight.mode 异常：{preflight!r}")
        H._assert(
            Path(preflight["executable"]).resolve() == fake.wrapper.resolve(),
            f"{name} preflight.executable 不是解析到的可执行文件：{preflight!r}",
        )
    H._assert(
        versions["dsh"] == "0.3.0-rc.3" and fakes["dsh"].harness == "dsh",
        "测试前提：0.3.0-rc.3 预发布串应被保留",
    )

    # Bare name resolves through PATH / PATHEXT to the temp pi.cmd (prepended).
    old_path = os.environ.get("PATH", "")
    os.environ["PATH"] = os.pathsep.join([str(fakes["pi"].wrapper.parent), old_path])
    try:
        bare = CliAgentExecutor("pi", timeout_s=10).preflight()
    finally:
        os.environ["PATH"] = old_path
    H._assert(bare["mode"] == "registered", f"PATH 解析的 pi preflight.mode 异常：{bare!r}")
    H._assert(
        Path(bare["executable"]).resolve() == fakes["pi"].wrapper.resolve(),
        f"PATH/PATHEXT 未解析到临时 pi.cmd：{bare!r}",
    )
    H._assert(bare["version"] == "1.8.0", f"PATH 解析的 pi 版本异常：{bare!r}")

    # Explicit argv: mode=explicit, no harness/version; nonexistent -> not_installed.
    explicit = CliAgentExecutor([sys.executable, "-c", "pass"], timeout_s=5).preflight()
    H._assert(PREFLIGHT_KEYS <= set(explicit), f"explicit preflight 缺键：{explicit!r}")
    H._assert(explicit["mode"] == "explicit", f"explicit mode 异常：{explicit!r}")
    H._assert(explicit["harness"] is None, f"explicit harness 应为 None：{explicit!r}")
    H._assert(explicit["version"] is None, f"explicit version 应为 None：{explicit!r}")
    H._assert(
        Path(explicit["executable"]).resolve() == Path(sys.executable).resolve(),
        f"explicit executable 应为解析到的 python：{explicit!r}",
    )
    missing = tmp / "no-such-explicit-153"
    error = _expect_harness_error(
        lambda: CliAgentExecutor([str(missing)], timeout_s=5).preflight(),
        "显式 argv 可执行文件不存在",
    )
    H._assert(error.kind == "not_installed", f"显式 argv 缺失 kind 异常：{error.kind!r}")
    H._assert(error.harness is None, f"显式 argv 缺失 harness 应为 None：{error.harness!r}")
    H._assert("not_installed" in str(error), f"显式 argv 缺失消息缺 not_installed：{error}")
    H._assert(missing.name in str(error), f"显式 argv 缺失消息缺文件名：{error}")
    print("  preflight ok: registered claude/pi/dsh versions + PATH/PATHEXT + explicit argv")


def _check_preflight_version_errors(tmp: Path) -> None:
    cases = [
        ("claude", "1.9.9", "2.0.0"),
        ("pi", "1.7.9", "1.8.0"),
        ("dsh", "0.2.9", "0.3.0"),
    ]
    for name, low, minimum in cases:
        work = tmp / f"preflight_low_{name}"
        work.mkdir()
        fake = H.write_fake_harness(work, name, version=low)
        error = _expect_harness_error(
            lambda fake=fake: CliAgentExecutor(str(fake.wrapper), timeout_s=10).preflight(),
            f"{name} 低版本 {low} 未触发 version_incompatible",
        )
        message = str(error)
        H._assert(error.kind == "version_incompatible", f"{name} kind 异常：{error.kind!r}")
        H._assert(error.harness == name, f"{name} harness 属性异常：{error.harness!r}")
        H._assert("version_incompatible" in message, f"{name} 消息缺 kind 字样：{message}")
        H._assert(low in message, f"{name} 消息缺当前版本 {low}：{message}")
        H._assert(minimum in message, f"{name} 消息缺最低版本 {minimum}：{message}")
        H._assert(
            str(fake.wrapper).casefold() in message.casefold(),
            f"{name} 消息缺可执行文件路径 {fake.wrapper}：{message}",
        )
        H._assert(error.version == low, f"{name} error.version 未保留当前版本：{error.version!r}")
        H._assert(
            error.executable is not None
            and Path(str(error.executable)).resolve() == fake.wrapper.resolve(),
            f"{name} error.executable 异常：{error.executable!r}",
        )
    # The prerelease dsh 0.3.0-rc.3 satisfies 0.3.0 and keeps its raw string.
    work = tmp / "preflight_rc"
    work.mkdir()
    fake = H.write_fake_harness(work, "dsh", version="0.3.0-rc.3")
    preflight = CliAgentExecutor(str(fake.wrapper), timeout_s=10).preflight()
    H._assert(preflight["version"] == "0.3.0-rc.3", f"预发布版本串未保留：{preflight!r}")
    print(
        "  version incompatible: claude 1.9.9<2.0.0, pi 1.7.9<1.8.0, dsh 0.2.9<0.3.0; rc.3 accepted"
    )


def _check_preflight_unparseable(tmp: Path) -> None:
    work = tmp / "preflight_unparseable"
    work.mkdir()
    fake = H.write_fake_harness(work, "claude", version=None)
    preflight = CliAgentExecutor(str(fake.wrapper), timeout_s=10).preflight()
    H._assert(preflight["version"] is None, f"不可解析版本应为 None：{preflight!r}")
    H._assert(preflight["harness"] == "claude", f"不可解析版本 harness 异常：{preflight!r}")
    H._assert(preflight["mode"] == "registered", f"不可解析版本 mode 异常：{preflight!r}")

    # A legacy wrapper that does not implement --version (usage text, exit 2) also
    # must not be treated as a hard failure or an incompatible version.
    legacy = H.write_fake_harness(
        work / "legacy",
        "claude",
        version=None,
        version_text="usage: fake-claude [options]\n",
        version_exit_code=2,
    )
    legacy_preflight = CliAgentExecutor(str(legacy.wrapper), timeout_s=10).preflight()
    H._assert(
        legacy_preflight["version"] is None,
        f"不支持 --version 的包装不应有版本：{legacy_preflight!r}",
    )
    H._assert(
        legacy_preflight["mode"] == "registered",
        f"legacy 包装 preflight.mode 异常：{legacy_preflight!r}",
    )
    print("  unparseable/unsupported --version: version=None, no error (legacy claude wrapper)")


def _check_version_banner(tmp: Path) -> None:
    """NIT: a runtime banner line (Node/Python) must not become the harness version."""
    work = tmp / "preflight_banner"
    work.mkdir()
    ok = H.write_fake_harness(work, "pi", version=None, version_text="Node v22.19.0\n1.8.0\n")
    preflight = CliAgentExecutor(str(ok.wrapper), timeout_s=10).preflight()
    H._assert(
        preflight["version"] == "1.8.0",
        f"banner 场景应取 harness 版本 1.8.0，而不是 Node 22.19.0：{preflight!r}",
    )
    H._assert(preflight["harness"] == "pi", f"banner 场景 harness 异常：{preflight!r}")
    H._assert(preflight["version"] != "22.19.0", f"banner 场景误取 Node 版本：{preflight!r}")

    low = H.write_fake_harness(
        work / "low", "pi", version=None, version_text="Node v22.19.0\n1.7.9\n"
    )
    error = _expect_harness_error(
        lambda: CliAgentExecutor(str(low.wrapper), timeout_s=10).preflight(),
        "banner + 1.7.9 应仍判 version_incompatible",
    )
    message = str(error)
    H._assert(error.kind == "version_incompatible", f"banner 低版本 kind 异常：{error.kind!r}")
    H._assert(
        error.version == "1.7.9",
        f"banner 低版本应取 harness 版本 1.7.9，而不是 Node 22.19.0：{error.version!r}",
    )
    H._assert("1.7.9" in message and "1.8.0" in message, f"banner 低版本消息异常：{message}")

    dsh = H.write_fake_harness(
        work / "dsh",
        "dsh",
        version=None,
        version_text="python 3.15.3\ndsh 0.3.0-rc.3\n",
    )
    dsh_preflight = CliAgentExecutor(str(dsh.wrapper), timeout_s=10).preflight()
    H._assert(
        dsh_preflight["version"] == "0.3.0-rc.3",
        f"python banner 场景应取 dsh 0.3.0-rc.3：{dsh_preflight!r}",
    )
    print(
        "  version banner: Node v22.19.0 / python 3.15.3 ignored; harness version "
        "1.8.0 / 1.7.9(incompatible) / 0.3.0-rc.3 used"
    )


# --------------------------------------------------------------------------- #
# 2. not_installed for registered harness (missing executable)
# --------------------------------------------------------------------------- #


def _check_preflight_not_installed(tmp: Path) -> None:
    for name, hint_key in (("claude", "claude_bin"), ("pi", "pi_bin"), ("dsh", "dsh_bin")):
        missing = tmp / f"missing_{name}_bin" / f"{name}.cmd"
        error = _expect_harness_error(
            lambda missing=missing: CliAgentExecutor(str(missing), timeout_s=5).preflight(),
            f"{name} 缺失可执行文件",
        )
        _expect_not_installed_message(error, name, missing)
        H._assert(hint_key in str(error), f"{name} 缺失消息缺 {hint_key} 提示：{error}")
    print(
        "  not installed: claude/pi/dsh missing exe -> HarnessError(kind=not_installed), hint + exe name"
    )


# --------------------------------------------------------------------------- #
# 3. se.run preflight happens before run directory creation; CLI single error line
# --------------------------------------------------------------------------- #


def _check_run_preflight(tmp: Path) -> None:
    work = tmp / "run_preflight_missing"
    work.mkdir()
    missing = work / "missing_pi_bin" / "pi.cmd"
    H.write_harness_config(work, "pi", missing)
    runs = work / "runs"
    error = _expect_harness_error(
        lambda: se.run("153d missing pi", config=load_config(work / "se.toml"), runs_dir=runs),
        "se.run 缺失 pi 可执行文件",
    )
    _expect_not_installed_message(error, "pi", missing)
    H._assert(not runs.exists(), f"not_installed 不应创建 runs/：{runs}")

    work = tmp / "run_preflight_low"
    work.mkdir()
    fake = H.write_fake_harness(work, "dsh", version="0.2.9")
    H.write_harness_config(work, "dsh", fake.wrapper)
    runs = work / "runs"
    error = _expect_harness_error(
        lambda: se.run("153d low dsh", config=load_config(work / "se.toml"), runs_dir=runs),
        "se.run 低版本 dsh",
    )
    H._assert(error.kind == "version_incompatible", f"se.run 低版本 kind 异常：{error.kind!r}")
    H._assert(error.harness == "dsh", f"se.run 低版本 harness 异常：{error.harness!r}")
    H._assert("0.2.9" in str(error) and "0.3.0" in str(error), f"se.run 低版本消息异常：{error}")
    H._assert(not runs.exists(), f"version_incompatible 不应创建 runs/：{runs}")

    # Real CLI subprocess: one clear stderr line, non-zero, no traceback, no run dir.
    work = tmp / "run_preflight_cli"
    work.mkdir()
    missing = work / "missing_pi_bin" / "pi.cmd"
    H.write_harness_config(work, "pi", missing)
    proc = H.run_cli(work, "153d missing pi cli", timeout=180)
    H._assert(proc.returncode != 0, f"CLI 前检失败应返回非 0：{proc.returncode!r}")
    H._assert("Traceback" not in proc.stderr, f"CLI 失败不应有 Traceback：{proc.stderr[-500:]}")
    lines = [line for line in proc.stderr.splitlines() if line.strip()]
    H._assert(
        len(lines) == 1, f"CLI 失败应只打印一行 stderr，实际 {len(lines)} 行：{proc.stderr!r}"
    )
    line = lines[0]
    H._assert("not_installed" in line, f"CLI 错误行缺 not_installed：{line}")
    H._assert("pi" in line and "pi.cmd" in line, f"CLI 错误行缺 harness/可执行文件名：{line}")
    H._assert(not (work / "runs").exists(), f"CLI 前检失败不应创建 runs/：{work / 'runs'}")
    print(
        f"  se.run before run dir: not_installed & version_incompatible create no runs/; CLI stderr line={line[:90]}..."
    )


# --------------------------------------------------------------------------- #
# 4. version written to manifest / run_started / state; explicit argv no harness key
# --------------------------------------------------------------------------- #


def _check_version_records(tmp: Path) -> None:
    # (a) registered pi with a parseable version.
    work = tmp / "version_pi"
    work.mkdir()
    fake = H.write_fake_harness(work, "pi", version="1.8.0")
    H.write_harness_config(work, "pi", fake.wrapper, ["--model", "deepseek-flash"])
    run_dir = se.run(
        "153d pi version", config=load_config(work / "se.toml"), runs_dir=work / "runs"
    )
    state = H.state_of(run_dir)
    manifest = H.manifest_of(run_dir)
    events = H.events_of(run_dir)
    H._assert(state["status"] == "completed", f"pi version run 未 completed：{state['status']!r}")
    H._assert(
        manifest["versions"].get("harness") == "pi 1.8.0",
        f"manifest.versions.harness 异常：{manifest['versions']!r}",
    )
    H._assert(
        manifest["versions"].get("se") == se.__version__,
        f"manifest.versions.se 丢失：{manifest['versions']!r}",
    )
    H._assert(events[0].get("event") == "run_started", f"events[0] 不是 run_started：{events[0]!r}")
    H._assert(events[0].get("harness") == "pi 1.8.0", f"run_started.harness 未写入：{events[0]!r}")
    H._assert(set(state) == set(H.STATE_KEYS), f"state.json 顶层键集变化：{sorted(state)}")
    H._assert(
        state["versions"].get("se") == se.__version__,
        f"state.versions.se 丢失：{state['versions']!r}",
    )
    if "harness" in state["versions"]:
        H._assert(
            state["versions"]["harness"] == "pi 1.8.0",
            f"state.versions.harness 异常：{state['versions']!r}",
        )

    # (b) registered claude with an unparseable --version: label is just the name.
    work = tmp / "version_claude_unknown"
    work.mkdir()
    fake = H.write_fake_harness(
        work, "claude", version=None, version_text="fake claude legacy build\n"
    )
    H.write_harness_config(work, "claude", fake.wrapper)
    run_dir = se.run(
        "153d claude unknown", config=load_config(work / "se.toml"), runs_dir=work / "runs"
    )
    state = H.state_of(run_dir)
    manifest = H.manifest_of(run_dir)
    events = H.events_of(run_dir)
    H._assert(
        state["status"] == "completed", f"claude unknown run 未 completed：{state['status']!r}"
    )
    H._assert(
        manifest["versions"].get("harness") == "claude",
        f"版本未知应记 harness='claude'：{manifest['versions']!r}",
    )
    H._assert(
        events[0].get("harness") == "claude",
        f"版本未知 run_started.harness 应='claude'：{events[0]!r}",
    )
    H._assert(set(state) == set(H.STATE_KEYS), f"state.json 顶层键集变化：{sorted(state)}")
    H._assert(
        state["versions"].get("se") == se.__version__,
        f"state.versions.se 丢失：{state['versions']!r}",
    )

    # (c) explicit argv (custom python script through claude_bin + claude_args):
    #     no harness key anywhere, versions still has se.
    work = tmp / "version_explicit"
    work.mkdir()
    script = work / "explicit_harness.py"
    script.write_text(EXPLICIT_SCRIPT, encoding="utf-8")
    H.write_harness_config(work, "claude", sys.executable, [str(script)])
    run_dir = se.run(
        "153d explicit argv", config=load_config(work / "se.toml"), runs_dir=work / "runs"
    )
    state = H.state_of(run_dir)
    manifest = H.manifest_of(run_dir)
    events = H.events_of(run_dir)
    task = H.task_of(state, "T1.1")
    H._assert(
        state["status"] == "completed", f"explicit argv run 未 completed：{state['status']!r}"
    )
    H._assert(
        task is not None and task.get("status") == "DONE", f"explicit argv T1.1 异常：{task!r}"
    )
    H._assert(
        "harness" not in manifest["versions"],
        f"显式 argv 不应写 versions.harness：{manifest['versions']!r}",
    )
    H._assert(
        "harness" not in state["versions"],
        f"显式 argv 不应写 state.versions.harness：{state['versions']!r}",
    )
    H._assert(
        manifest["versions"].get("se") == se.__version__,
        f"显式 argv versions.se 丢失：{manifest['versions']!r}",
    )
    H._assert("harness" not in events[0], f"显式 argv run_started 不应含 harness：{events[0]!r}")
    H._assert(set(state) == set(H.STATE_KEYS), f"state.json 顶层键集变化：{sorted(state)}")
    H._assert(
        state["versions"].get("se") == se.__version__,
        f"显式 argv state.versions.se 丢失：{state['versions']!r}",
    )
    cwd_record = run_dir / "explicit-cwd.txt"
    H._assert(cwd_record.is_file(), f"显式 argv 未在预期 cwd 运行（缺 {cwd_record}）")
    ticket = next((item for item in state["tickets"] if item.get("id") == H.TICKET_ID), None)
    H._assert(ticket is not None, "explicit argv 缺 T1.1 票记录")
    H._assert(
        Path(cwd_record.read_text(encoding="utf-8")).resolve()
        == Path(ticket.get("worktree", "")).resolve(),
        "显式 argv 子进程 cwd 不是票 worktree",
    )
    print(
        "  version records: pi -> 'pi 1.8.0', unknown claude -> 'claude', explicit argv -> no harness key"
    )


# --------------------------------------------------------------------------- #
# 5. dispatch re-check: harness removed after start preflight -> config_error
# --------------------------------------------------------------------------- #


class _DeletingPlanning(PlanningExecutor):
    """Delete the harness executable right after the last planning ticket runs."""

    def __init__(self, target: Path) -> None:
        self.target = target
        self.deleted = False

    def run(self, ticket: Any, run_dir: Path, *, on_start: Any = None) -> Any:
        # Mirror ``PlanningExecutor.run`` exactly (no ``**kwargs``): the
        # orchestrator inspects the signature to decide whether to pass on_poll.
        outcome = super().run(ticket, run_dir, on_start=on_start)
        if ticket.get("task_id") == "P-TASK" and not self.deleted:
            self.target.unlink()
            self.deleted = True
        return outcome


def _check_dispatch_recheck(tmp: Path) -> None:
    work = tmp / "dispatch_recheck"
    work.mkdir()
    fake = H.write_fake_harness(work, "pi", version="1.8.0")
    H.write_harness_config(work, "pi", fake.wrapper, ["--model", "deepseek-flash"])
    config = load_config(work / "se.toml")
    executor = CliAgentExecutor(
        str(fake.wrapper),
        harness_args=("--model", "deepseek-flash"),
        timeout_s=60,
        capabilities=("fs:read", "fs:write", "shell"),
        model="deepseek-v4.1-flash",
    )
    planning = _DeletingPlanning(fake.wrapper)
    orchestrator = Orchestrator(
        work / "runs",
        config=config,
        versions={"se": se.__version__},
        executor=executor,
        direct_executor=planning,
        probe=ProbeRunner(timeout_s=60),
        doc_verify=PlanningExecutor.verify,
    )
    run_dir = orchestrator.run_to_completion("153d dispatch recheck")
    H._assert(planning.deleted, "测试前提：P-TASK 规划后应已删除假 pi 可执行文件")
    H._assert(not fake.wrapper.exists(), "harness 可执行文件仍未删除")

    state = H.state_of(run_dir)
    manifest = H.manifest_of(run_dir)
    events = H.events_of(run_dir)
    task = H.task_of(state, "T1.1")
    H._assert(
        state["status"] == "needs_human", f"派发前复检后 run 应 needs_human：{state['status']!r}"
    )
    H._assert(task is not None, "派发前复检后缺 T1.1 任务项")
    H._assert(task.get("status") == "NEEDS_HUMAN", f"T1.1 应 NEEDS_HUMAN：{task.get('status')!r}")
    H._assert(
        task.get("attempt") == 0, f"派发前复检不应消耗 attempt：attempt={task.get('attempt')!r}"
    )
    H._assert(
        not task.get("attempts"),
        f"派发前复检不应留下尝试记录：{task.get('attempts')!r}",
    )
    H._assert(
        not any(item.get("task_id") == "T1.1" for item in state["tickets"]),
        "派发前复检不应创建 T1.1 票",
    )
    H._assert(
        not (work / ".se" / "worktrees" / run_dir.name / H.TICKET_ID).exists(),
        "派发前复检不应为 T1.1 切 worktree",
    )

    config_errors = [item for item in events if item.get("event") == "config_error"]
    H._assert(len(config_errors) == 1, f"应恰好 1 条 config_error：{config_errors!r}")
    config_error = config_errors[0]
    H._assert(
        config_error.get("phase") == "dispatch",
        f"config_error.phase 应为 dispatch：{config_error!r}",
    )
    H._assert(
        config_error.get("task_id") == "T1.1", f"config_error.task_id 应为 T1.1：{config_error!r}"
    )
    H._assert(
        "not_installed" in str(config_error.get("message", "")),
        f"config_error.message 未说明 not_installed：{config_error!r}",
    )
    H._assert(
        not any(item.get("event") == "retry_scheduled" for item in events),
        f"派发前复检不应触发重试：{[e for e in events if e.get('event') == 'retry_scheduled']!r}",
    )
    H._assert(
        not any(
            item.get("event") == "ticket_finished" and item.get("task_id") == "T1.1"
            for item in events
        ),
        "派发前复检不应有 T1.1 ticket_finished",
    )
    H._assert(
        not any(item.get("event") == "quarantine_created" for item in events),
        "派发前复检不应进入 quarantine",
    )
    H._assert(
        not any(item.get("event") == "run_completed" for item in events),
        "派发前复检不应 run_completed",
    )
    H._assert(
        manifest.get("sealed_at") is None,
        f"needs_human run 不应封存：{manifest.get('sealed_at')!r}",
    )
    H._assert(set(state) == set(H.STATE_KEYS), f"state.json 顶层键集变化：{sorted(state)}")
    H._assert(events[0].get("event") == "run_started", f"events[0] 不是 run_started：{events[0]!r}")
    H._assert(
        events[0].get("harness") == "pi 1.8.0",
        f"启动前检通过时应已记录 harness 版本：{events[0]!r}",
    )
    H._assert(not fake.records("run"), "派发前复检失败后不应再启动 pi 子进程")
    H._assert(len(fake.records("version")) >= 1, "启动前检应在 run 目录创建前执行过 --version")
    print(
        "  dispatch recheck: P-TASK 后删除 harness -> config_error(phase=dispatch), T1.1 NEEDS_HUMAN, "
        "attempt=0/attempts=[], no ticket/worktree/retry; state 12 keys"
    )


# --------------------------------------------------------------------------- #
# 6. launch_failed classification
# --------------------------------------------------------------------------- #


def _check_launch_failed(tmp: Path) -> None:
    work = tmp / "launch_failed"
    work.mkdir()
    bad = work / ("fake-launch-153.exe" if os.name == "nt" else "fake-launch-153")
    bad.write_text("this file is not a real executable\n", encoding="utf-8")
    if os.name != "nt":
        bad.chmod(0o755)
    executor = CliAgentExecutor([str(bad)], timeout_s=5)
    preflight = executor.preflight()
    H._assert(
        preflight["mode"] == "explicit", f"启动失败场景 preflight.mode 应 explicit：{preflight!r}"
    )
    try:
        executor.run(H.ticket(), work / "run")
    except HarnessError as error:
        message = str(error)
        H._assert(error.kind == "launch_failed", f"launch_failed kind 异常：{error.kind!r}")
        H._assert("launch_failed" in message, f"launch_failed 消息缺 kind 字样：{message}")
        H._assert(
            error.harness is None,
            f"显式 argv launch_failed 的 harness 应为 None：{error.harness!r}",
        )
        H._assert(
            error.executable is not None and bad.name in str(error.executable),
            f"launch_failed.executable 异常：{error.executable!r}",
        )
        H._assert(isinstance(error, RuntimeError), "launch_failed 应是 RuntimeError")
    except BaseException as error:  # noqa: BLE001 - a raw OSError is exactly the regression
        raise AssertionError(
            f"子进程启动失败应抛 HarnessError(kind=launch_failed)，实际抛 {type(error).__name__}: {error}"
        ) from error
    else:
        raise AssertionError("不可执行文件居然启动成功，无法验收 launch_failed")
    print(
        "  launch_failed: explicit argv child spawn OSError -> HarnessError(kind=launch_failed), not bare OSError"
    )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    print("#153d verify: harness preflight, version records, error taxonomy")
    with tempfile.TemporaryDirectory(prefix="se-verify-153d-") as raw:
        tmp = Path(raw)
        _check_error_contract()
        _check_preflight_success(tmp)
        _check_preflight_version_errors(tmp)
        _check_version_banner(tmp)
        _check_preflight_unparseable(tmp)
        _check_preflight_not_installed(tmp)
        _check_run_preflight(tmp)
        _check_version_records(tmp)
        _check_dispatch_recheck(tmp)
        _check_launch_failed(tmp)
    print(
        "OK 153d preflight not_installed/version_incompatible/version=None; before-run-dir + "
        "CLI single-line error; manifest/run_started harness; explicit argv no harness key; "
        "dispatch recheck -> NEEDS_HUMAN attempt=0 config_error; launch_failed; "
        "runtime version-banner lines ignored"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
