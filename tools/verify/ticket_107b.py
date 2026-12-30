#!/usr/bin/env python3
"""Independent acceptance verifier for ticket 107b (native titlebar theme).

The verifier is read-only with respect to production source and existing
assertions. Its evidence goes under ``.se/ctx/107b`` (or ``--evidence-dir``).
It returns 0 only when the static contract, browser/preload bridge behavior,
real Electron native titlebar captions, and all three B3 commands pass.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
PROBE = HERE / "ticket_107b_probe.mjs"
ELECTRON_DRIVER = HERE / "ticket_107b_electron.mjs"
REQUIRED_TITLEBAR_OVERLAY_COLORS = {
    "light": {"color": "#f5f5f7", "symbolColor": "#1d1d1f"},
    "dark": {"color": "#1c1c1e", "symbolColor": "#f5f5f7"},
}
NATIVE_INSET_X = 6
NATIVE_INSET_Y = 3
MIN_DOMINANT_SHARE = 0.90
MIN_SYMBOL_PIXELS = 8
GATE_ORDER = [
    "B1-static",
    "B1-runtime",
    "B2-web",
    "B2-bridge",
    "B2-native-theme",
    "B3-desktop-test",
    "B3-ui-build",
    "B3-ui-test",
    "probe",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo", default=str(ROOT), help="checkout root (default: this repository)"
    )
    parser.add_argument("--evidence-dir", help="run artifact directory under .se/ctx/107b")
    return parser.parse_args()


def relative(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def parse_color(value: Any) -> tuple[int, int, int] | None:
    if not isinstance(value, str):
        return None
    color = value.strip().lower()
    if color.startswith("#"):
        digits = color[1:]
        if len(digits) in (3, 4):
            digits = "".join(char * 2 for char in digits[:3])
        elif len(digits) in (6, 8):
            digits = digits[:6]
        else:
            return None
        if not re.fullmatch(r"[0-9a-f]{6}", digits):
            return None
        return (
            int(digits[0:2], 16),
            int(digits[2:4], 16),
            int(digits[4:6], 16),
        )
    match = re.match(r"^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)", color)
    if match:
        red, green, blue = match.groups()
        return (
            max(0, min(255, round(float(red)))),
            max(0, min(255, round(float(green)))),
            max(0, min(255, round(float(blue)))),
        )
    named = {
        "black": (0, 0, 0),
        "white": (255, 255, 255),
        "transparent": (0, 0, 0),
        "red": (255, 0, 0),
        "green": (0, 128, 0),
        "blue": (0, 0, 255),
    }
    return named.get(color)


def rgb_hex(color: tuple[int, int, int] | None) -> str:
    return "#rrggbb" if color is None else "#{:02x}{:02x}{:02x}".format(*color)


def palette_rgb(value: Any) -> dict[str, tuple[int, int, int]] | None:
    if not isinstance(value, dict):
        return None
    background = parse_color(value.get("color"))
    symbol = parse_color(value.get("symbolColor"))
    if background is None or symbol is None:
        return None
    return {"color": background, "symbolColor": symbol}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def command_environment() -> dict[str, str]:
    env = os.environ.copy()
    # The harness exports this for the Electron-based editor. Child desktop
    # processes must start as Electron, not as plain Node.
    env.pop("ELECTRON_RUN_AS_NODE", None)
    env.update(
        {
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "NO_COLOR": "1",
            "FORCE_COLOR": "0",
            "npm_config_update_notifier": "false",
        }
    )
    return env


def run_process(
    label: str,
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    logs_dir: Path,
    timeout: int,
) -> dict[str, Any]:
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / f"{label}.log"
    started = time.monotonic()
    timed_out = False
    with log_path.open("wb") as output:
        try:
            completed = subprocess.run(
                command,
                cwd=str(cwd),
                env=env,
                stdout=output,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                check=False,
            )
            code = completed.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            code = 124
            output.write(f"\n[verifier] command timed out after {timeout}s\n".encode())
        except OSError as error:
            code = 127
            output.write(f"\n[verifier] command could not start: {error}\n".encode())
    elapsed = time.monotonic() - started
    raw = log_path.read_text(encoding="utf-8", errors="replace")
    print(f"\n=== [{label}] $ {' '.join(command)}", flush=True)
    sys.stdout.write(raw)
    if raw and not raw.endswith("\n"):
        sys.stdout.write("\n")
    print(
        f"=== [{label}] exit={code} elapsed={elapsed:.2f}s timedOut={timed_out} log={relative(log_path)}",
        flush=True,
    )
    return {
        "label": label,
        "command": command,
        "exitCode": code,
        "timedOut": timed_out,
        "elapsedSeconds": round(elapsed, 2),
        "log": relative(log_path),
        "raw": raw,
    }


def run_probe(
    mode: str, *, repo: Path, node: str, env: dict[str, str], probes_dir: Path, logs_dir: Path
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    result_path = probes_dir / f"{mode}.json"
    process = run_process(
        f"probe-{mode}",
        [node, str(PROBE), mode, "--repo", str(repo), "--result", str(result_path)],
        cwd=repo,
        env=env,
        logs_dir=logs_dir,
        timeout=90,
    )
    data = None
    if result_path.is_file():
        try:
            data = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            print(f"[verifier] cannot parse {relative(result_path)}: {error}")
    return data, process


def sample_native(
    data: dict[str, Any],
    contract_colors: Any,
    *,
    runtime_dir: Path,
) -> tuple[list[dict[str, Any]], dict[str, Any], list[str]]:
    try:
        from PIL import Image
    except ImportError as error:
        return [], {}, [f"Pillow unavailable for native pixel measurement: {error}"]
    issues: list[str] = []
    notes: dict[str, Any] = {"observations": {}, "issues": issues}
    checks: list[dict[str, Any]] = []
    window = data.get("windowInfo") if isinstance(data.get("windowInfo"), dict) else {}
    rect = window.get("rect") if isinstance(window.get("rect"), dict) else {}
    try:
        win_left = int(rect["left"])
        win_top = int(rect["top"])
        win_width = int(rect["width"])
        win_height = int(rect["height"])
    except (KeyError, TypeError, ValueError):
        msg = f"window rectangle unavailable for native sampling: {rect!r}"
        issues.append(msg)
        checks.append(
            {
                "gate": "B2-native-theme",
                "name": "native window geometry",
                "passed": False,
                "detail": msg,
            }
        )
        return checks, notes, issues
    buttons = data.get("nativeButtons") if isinstance(data.get("nativeButtons"), list) else []
    button_rects: dict[str, list[int]] = {}
    for button in buttons:
        if (
            not isinstance(button, dict)
            or not isinstance(button.get("rect"), list)
            or len(button["rect"]) != 4
        ):
            continue
        try:
            button_rects[str(button["name"])] = [int(value) for value in button["rect"]]
        except (TypeError, ValueError):
            continue
    required_buttons = ["最小化", "最大化", "关闭"]
    notes.update(
        {
            "windowRect": rect,
            "nativeButtons": buttons,
            "requiredButtons": required_buttons,
            "insetX": NATIVE_INSET_X,
            "insetY": NATIVE_INSET_Y,
            "minimumDominantShare": MIN_DOMINANT_SHARE,
            "minimumExactSymbolPixels": MIN_SYMBOL_PIXELS,
        }
    )
    if any(name not in button_rects for name in required_buttons):
        msg = f"native UIA did not expose all three caption buttons: {sorted(button_rects)}"
        issues.append(msg)
        checks.append(
            {
                "gate": "B2-native-theme",
                "name": "native caption buttons available",
                "passed": False,
                "detail": msg,
            }
        )
        return checks, notes, issues

    contract = contract_colors if isinstance(contract_colors, dict) else {}
    required_palettes = {
        role: palette_rgb(value) for role, value in REQUIRED_TITLEBAR_OVERLAY_COLORS.items()
    }
    contract_palettes = {role: palette_rgb(contract.get(role)) for role in ("light", "dark")}
    light_rgb = required_palettes["light"]
    dark_rgb = required_palettes["dark"]
    expected_palettes: dict[str, dict[str, list[int]] | None] = {
        "light": {key: list(value) for key, value in light_rgb.items()} if light_rgb else None,
        "dark": {key: list(value) for key, value in dark_rgb.items()} if dark_rgb else None,
    }
    notes["expectedPalettes"] = expected_palettes
    notes["contractPalettes"] = {
        role: {key: list(value) for key, value in palette.items()} if palette else None
        for role, palette in contract_palettes.items()
    }
    notes["contractMatchesRequiredPalettes"] = contract_palettes == required_palettes
    screenshots = data.get("screenshots") if isinstance(data.get("screenshots"), dict) else {}
    states = data.get("states") if isinstance(data.get("states"), dict) else {}
    specs = [
        ("initial", "light", False),
        ("light", "light", True),
        ("dark", "dark", True),
        ("light-again", "light", True),
    ]
    observations: dict[str, Any] = {}
    for state_name, role, expect_dataset in specs:
        shot = (
            screenshots.get(state_name) if isinstance(screenshots.get(state_name), dict) else None
        )
        item: dict[str, Any] = {"role": role, "screenshot": shot, "buttons": {}, "errors": []}
        observations[state_name] = item
        if not shot or not isinstance(shot.get("path"), str):
            item["errors"].append("screenshot metadata missing")
            checks.append(
                {
                    "gate": "B2-native-theme",
                    "name": f"native caption buttons {state_name}",
                    "passed": False,
                    "detail": "screenshot metadata missing",
                }
            )
            continue
        image_path = Path(shot["path"])
        if not image_path.is_absolute():
            image_path = ROOT / image_path
        item["path"] = relative(image_path)
        if not image_path.is_file():
            item["errors"].append(f"screenshot file missing: {relative(image_path)}")
            checks.append(
                {
                    "gate": "B2-native-theme",
                    "name": f"native caption buttons {state_name}",
                    "passed": False,
                    "detail": item["errors"][-1],
                }
            )
            continue
        actual_hash = sha256_file(image_path)
        item["actualSha256"] = actual_hash
        if shot.get("sha256") != actual_hash:
            item["errors"].append("screenshot sha256 differs from capture metadata")
        try:
            with Image.open(image_path) as loaded:
                image = loaded.convert("RGB")
                size = image.size
                item["imageSize"] = list(size)
                if size != (win_width, win_height):
                    item["errors"].append(
                        f"screenshot size {size} differs from native window {(win_width, win_height)}"
                    )
                expected_rgb = {"light": light_rgb, "dark": dark_rgb}[role]
                for button_name in required_buttons:
                    screen_x, screen_y, button_width, button_height = button_rects[button_name]
                    local_x = screen_x - win_left
                    local_y = screen_y - win_top
                    box = (
                        local_x + NATIVE_INSET_X,
                        local_y + NATIVE_INSET_Y,
                        local_x + button_width - NATIVE_INSET_X,
                        local_y + button_height - NATIVE_INSET_Y,
                    )
                    if (
                        box[0] < 0
                        or box[1] < 0
                        or box[2] > size[0]
                        or box[3] > size[1]
                        or box[2] <= box[0]
                        or box[3] <= box[1]
                    ):
                        item["errors"].append(f"{button_name} sample box outside screenshot: {box}")
                        continue
                    crop = image.crop(box)
                    area = crop.width * crop.height
                    color_list = crop.getcolors(maxcolors=area + 1)
                    counts: Counter[tuple[int, int, int]] = Counter(
                        {tuple(rgb): count for count, rgb in (color_list or [])}
                    )
                    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
                    dominant_color, dominant_count = ranked[0]
                    runner = ranked[1] if len(ranked) > 1 else (None, 0)
                    expected_background_count = (
                        counts.get(expected_rgb["color"], 0) if expected_rgb else 0
                    )
                    expected_symbol_count = (
                        counts.get(expected_rgb["symbolColor"], 0) if expected_rgb else 0
                    )
                    item["buttons"][button_name] = {
                        "screenRect": button_rects[button_name],
                        "windowRelativeRect": [local_x, local_y, button_width, button_height],
                        "sampleBox": list(box),
                        "samplePixels": area,
                        "dominantColor": rgb_hex(dominant_color),
                        "dominantCount": dominant_count,
                        "dominantShare": round(dominant_count / area, 6),
                        "runnerUpColor": rgb_hex(runner[0]),
                        "runnerUpCount": runner[1],
                        "expectedBackgroundCount": expected_background_count,
                        "expectedSymbolCount": expected_symbol_count,
                        "distinctColors": len(counts),
                    }
        except Exception as error:  # noqa: BLE001 - record image decoding evidence
            item["errors"].append(f"cannot analyze screenshot: {type(error).__name__}: {error}")

    # Renderer evidence: the click actually switched the real UI between themes.
    light_obs = observations.get("light", {})
    dark_obs = observations.get("dark", {})
    dark_state = states.get("dark") if isinstance(states.get("dark"), dict) else {}
    dataset = dark_state.get("dataset") if isinstance(dark_state.get("dataset"), dict) else {}
    hashes_differ = bool(
        light_obs.get("actualSha256")
        and dark_obs.get("actualSha256")
        and light_obs["actualSha256"] != dark_obs["actualSha256"]
    )
    renderer_switched = dataset.get("theme") == "dark" and dataset.get("themePreference") == "dark"
    checks.append(
        {
            "gate": "B2-native-theme",
            "name": "real UI click switched renderer and native screenshot from light to dark",
            "passed": renderer_switched and hashes_differ,
            "detail": f"data-theme={dataset.get('theme')!r} data-theme-preference={dataset.get('themePreference')!r} lightSha256={light_obs.get('actualSha256', '')[:16]} darkSha256={dark_obs.get('actualSha256', '')[:16]} hashesDiffer={hashes_differ}",
        }
    )
    for state_name, role, expect_dataset in specs:
        item = observations[state_name]
        expected_rgb = {"light": light_rgb, "dark": dark_rgb}[role]
        errors = list(item.get("errors", []))
        state = states.get(state_name) if isinstance(states.get(state_name), dict) else {}
        state_dataset = state.get("dataset") if isinstance(state.get("dataset"), dict) else {}
        if expect_dataset and (
            state_dataset.get("theme") != role or state_dataset.get("themePreference") != role
        ):
            errors.append(
                f"renderer dataset expected {role}, observed theme={state_dataset.get('theme')!r} preference={state_dataset.get('themePreference')!r}"
            )
        measured: list[str] = []
        failures: list[str] = []
        for button_name in required_buttons:
            sample = item.get("buttons", {}).get(button_name)
            if not sample:
                failures.append(f"{button_name}: no pixels measured")
                continue
            dominant_rgb = tuple(
                int(sample["dominantColor"][index : index + 2], 16) for index in (1, 3, 5)
            )
            runner_rgb = tuple(
                int(sample["runnerUpColor"][index : index + 2], 16) for index in (1, 3, 5)
            )
            measured.append(
                f"{button_name}: background={sample['dominantColor']} ({sample['dominantCount']}px, {sample['dominantShare']:.1%}), "
                f"glyphCore={sample['runnerUpColor']} ({sample['runnerUpCount']}px), colors={sample['distinctColors']}"
            )
            if expected_rgb is None:
                failures.append(f"{button_name}: expected palette unavailable")
                continue
            if dominant_rgb != expected_rgb["color"]:
                failures.append(
                    f"{button_name}: background {rgb_hex(dominant_rgb)} != expected {rgb_hex(expected_rgb['color'])}"
                )
            if sample["dominantShare"] < MIN_DOMINANT_SHARE:
                failures.append(
                    f"{button_name}: dominant background share {sample['dominantShare']:.1%} < {MIN_DOMINANT_SHARE:.0%}"
                )
            if sample["expectedBackgroundCount"] <= 0:
                failures.append(f"{button_name}: expected background absent")
            if (
                runner_rgb != expected_rgb["symbolColor"]
                or sample["expectedSymbolCount"] < MIN_SYMBOL_PIXELS
            ):
                failures.append(
                    f"{button_name}: glyph core {rgb_hex(runner_rgb)} ({sample['expectedSymbolCount']} exact expected px) != expected {rgb_hex(expected_rgb['symbolColor'])} (>= {MIN_SYMBOL_PIXELS}px)"
                )
        if expected_rgb is None:
            errors.append("contract dark palette unavailable for comparison")
        errors.extend(failures)
        role_label = "contract light palette" if role == "light" else "contract dark palette"
        if state_name == "initial":
            role_label = "light creation default"
        passed = not errors
        detail = "; ".join(measured) if measured else "no caption pixels measured"
        if errors:
            detail = f"{'; '.join(dict.fromkeys(errors))}; measured {detail}"
        if state_name == "dark" and not passed:
            detail += "; native caption buttons did not follow the real UI theme switch"
        checks.append(
            {
                "gate": "B2-native-theme",
                "name": f"native caption buttons {state_name} use {role_label}",
                "passed": passed,
                "detail": detail,
            }
        )
    notes["observations"] = observations
    samples_path = runtime_dir / "native-palette-samples.json"
    samples_path.write_text(
        json.dumps(notes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    notes_path = relative(samples_path)
    for item in checks:
        item["detail"] = f"{item['detail']} [samples: {notes_path}]"
    return checks, notes, issues


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()
    repo = Path(args.repo).resolve()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    evidence_root = ROOT / ".se" / "ctx" / "107b"
    run_dir = (
        Path(args.evidence_dir).resolve()
        if args.evidence_dir
        else evidence_root / "runs" / f"{stamp}-{os.getpid()}"
    )
    probes_dir = run_dir / "probes"
    logs_dir = run_dir / "logs"
    runtime_dir = run_dir / "runtime"
    for directory in (probes_dir, logs_dir, runtime_dir):
        directory.mkdir(parents=True, exist_ok=True)
    checks: list[dict[str, Any]] = []
    blocked_reasons: list[str] = []
    commands: list[dict[str, Any]] = []
    env = command_environment()
    node = shutil.which("node")
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    started = time.monotonic()
    print(f"VERIFY_107B runDir={relative(run_dir)} repo={repo} python={sys.executable}", flush=True)

    def add_check(gate: str, name: str, passed: bool, detail: str, *, echo: bool = True) -> None:
        item = {"gate": gate, "name": name, "passed": bool(passed), "detail": detail}
        checks.append(item)
        if echo:
            print(f"{'PASS' if passed else 'FAIL'} [{gate}] {name}: {detail}", flush=True)

    contract_colors: Any = None
    if node is None:
        blocked_reasons.append("node is unavailable on PATH")
        add_check("probe", "Node.js runtime available", False, "node not found")
    else:
        seen_probe: dict[tuple[str, str], dict[str, Any]] = {}
        for mode in ("static", "bridge"):
            data, process = run_probe(
                mode, repo=repo, node=node, env=env, probes_dir=probes_dir, logs_dir=logs_dir
            )
            commands.append(
                {
                    key: process[key]
                    for key in ("label", "exitCode", "timedOut", "elapsedSeconds", "log")
                }
            )
            if (
                not isinstance(data, dict)
                or not isinstance(data.get("checks"), list)
                or not data["checks"]
            ):
                add_check(
                    "probe",
                    f"{mode} probe produced structured checks",
                    False,
                    f"exit={process['exitCode']} result missing or malformed; log={process['log']}",
                )
                continue
            if mode == "static":
                artifacts = data.get("artifacts") if isinstance(data.get("artifacts"), dict) else {}
                contract_colors = artifacts.get("colors")
            for raw_check in data["checks"]:
                if not isinstance(raw_check, dict):
                    continue
                gate = str(raw_check.get("gate", "probe"))
                name = str(raw_check.get("name", "unnamed probe check"))
                key = (gate, name)
                passed = bool(raw_check.get("passed"))
                detail = str(raw_check.get("detail", ""))
                if key in seen_probe:
                    seen_probe[key]["passed"] = bool(seen_probe[key]["passed"] and passed)
                    continue
                item = {
                    "gate": gate,
                    "name": name,
                    "passed": passed,
                    "detail": detail,
                    "source": f"probe-{mode}",
                }
                seen_probe[key] = item
                checks.append(item)
            all_passed = all(
                isinstance(item, dict) and bool(item.get("passed")) for item in data["checks"]
            )
            if process["exitCode"] != 0 and all_passed:
                add_check(
                    "probe",
                    f"{mode} probe exit status agrees with its checks",
                    False,
                    f"exit={process['exitCode']} but every recorded check passed",
                )
            if process["exitCode"] == 0 and not all_passed:
                add_check(
                    "probe",
                    f"{mode} probe exit status agrees with its checks",
                    False,
                    "exit=0 but one or more recorded checks failed",
                )
            if process["timedOut"]:
                add_check(
                    "probe",
                    f"{mode} probe completed before timeout",
                    False,
                    f"timed out after {process['elapsedSeconds']}s",
                )

    # B3: all three required commands run independently; none masks another.
    if npm is None:
        blocked_reasons.append("npm is unavailable on PATH")
    else:
        comspec = os.environ.get("ComSpec", "cmd.exe")
        b3_commands = [
            ("B3-desktop-test", "desktop-test", "npm --prefix src/desktop run test", 300),
            ("B3-ui-build", "ui-build", "npm --prefix src/ui run build", 240),
            ("B3-ui-test", "ui-test", "npm --prefix src/ui run test", 300),
        ]
        for gate, label, display, timeout in b3_commands:
            process = run_process(
                label,
                [comspec, "/d", "/s", "/c", display],
                cwd=repo,
                env=env,
                logs_dir=logs_dir,
                timeout=timeout,
            )
            commands.append(
                {
                    key: process[key]
                    for key in ("label", "exitCode", "timedOut", "elapsedSeconds", "log")
                }
            )
            passed = process["exitCode"] == 0 and not process["timedOut"]
            detail = f"exit={process['exitCode']} elapsed={process['elapsedSeconds']:.2f}s log={process['log']}"
            if process["exitCode"] != 0:
                tail = [line.strip() for line in process["raw"].splitlines() if line.strip()]
                if tail:
                    detail += f" lastLine={tail[-1][:300]!r}"
            add_check(gate, display, passed, detail)

    # Real Electron runtime: click the actual UI radios, capture the native
    # PrintWindow image, and measure caption-button pixels from that image.
    if node is None:
        add_check(
            "B1-runtime", "real Electron development window launched", False, "node not found"
        )
        add_check(
            "B2-native-theme",
            "native caption buttons measured from real window",
            False,
            "node not found",
        )
    else:
        runtime_result_path = runtime_dir / "electron-result.json"
        runtime_process = run_process(
            "electron-runtime",
            [
                node,
                str(ELECTRON_DRIVER),
                "--repo",
                str(repo),
                "--python",
                sys.executable,
                "--evidence-dir",
                str(runtime_dir),
                "--result",
                str(runtime_result_path),
            ],
            cwd=repo,
            env=env,
            logs_dir=logs_dir,
            timeout=360,
        )
        commands.append(
            {
                key: runtime_process[key]
                for key in ("label", "exitCode", "timedOut", "elapsedSeconds", "log")
            }
        )
        runtime_data: dict[str, Any] | None = None
        if runtime_result_path.is_file():
            try:
                runtime_data = json.loads(runtime_result_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as error:
                print(f"[verifier] cannot parse runtime result: {error}")
        if (
            runtime_process["exitCode"] == 0
            and isinstance(runtime_data, dict)
            and runtime_data.get("ok") is True
        ):
            buttons = runtime_data.get("nativeButtons", [])
            add_check(
                "B1-runtime",
                "real Electron development window launched and exposed native caption buttons",
                True,
                f"hwnd={runtime_data.get('hwnd')} buttons={[button.get('name') for button in buttons if isinstance(button, dict)]} devPid={runtime_data.get('devPid')} elapsed={runtime_process['elapsedSeconds']:.2f}s result={relative(runtime_result_path)}",
            )
            native_checks, _notes, issues = sample_native(
                runtime_data, contract_colors, runtime_dir=runtime_dir
            )
            if issues and not any(item.get("gate") == "B2-native-theme" for item in native_checks):
                blocked_reasons.extend(issues)
                add_check(
                    "B2-native-theme",
                    "native pixel measurement available",
                    False,
                    "; ".join(issues),
                )
            for item in native_checks:
                checks.append(item)
                print(
                    f"{'PASS' if item['passed'] else 'FAIL'} [{item['gate']}] {item['name']}: {item['detail']}",
                    flush=True,
                )
        else:
            failures = (
                runtime_data.get("setupFailures", []) if isinstance(runtime_data, dict) else []
            )
            detail = (
                "; ".join(str(item) for item in failures)
                or f"exit={runtime_process['exitCode']} result missing or not ok; log={runtime_process['log']}"
            )
            add_check(
                "B1-runtime",
                "real Electron development window launched and captured",
                False,
                detail,
            )
            add_check(
                "B2-native-theme",
                "native caption buttons measured from real window",
                False,
                f"real runtime prerequisite failed: {detail[:500]}",
            )

    # Collapse duplicate probe checks into their gate verdicts but retain every
    # raw probe line in its separate log and in this process output.
    ok = bool(checks) and all(item["passed"] for item in checks) and not blocked_reasons
    failed_gates = [
        gate
        for gate in GATE_ORDER
        if any((not item["passed"]) and item["gate"] == gate for item in checks)
    ]
    for item in checks:
        if not item["passed"] and item["gate"] not in failed_gates:
            failed_gates.append(item["gate"])
    passed_count = sum(1 for item in checks if item["passed"])
    failed_count = len(checks) - passed_count
    elapsed = time.monotonic() - started
    summary = f"107b verifier {'PASS' if ok else 'FAIL'}: {passed_count} passed, {failed_count} failed; failed gates={failed_gates}; blocked={bool(blocked_reasons)}; elapsed={elapsed:.1f}s"
    report = {
        "ok": ok,
        "blocked": bool(blocked_reasons),
        "summary": summary,
        "evidence": {
            "runDir": relative(run_dir),
            "report": relative(run_dir / "report.json"),
            "logs": [entry["log"] for entry in commands],
            "desktopRuntime": relative(runtime_result_path)
            if "runtime_result_path" in locals()
            else None,
        },
        "failedGates": failed_gates,
        "blockedReasons": blocked_reasons,
        "checks": checks,
        "commands": commands,
        "durationSeconds": round(elapsed, 2),
        "generatedAt": datetime.now(timezone.utc).isoformat(),
    }
    report_path = run_dir / "report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("\n===== TICKET 107B VERIFIER SUMMARY =====", flush=True)
    for gate in GATE_ORDER:
        gate_checks = [item for item in checks if item["gate"] == gate]
        if not gate_checks:
            continue
        passed = sum(1 for item in gate_checks if item["passed"])
        print(f"{gate}: {passed}/{len(gate_checks)} passed")
    print(f"EVIDENCE_DIR={relative(run_dir)}", flush=True)
    print(
        f"VERDICT={'PASS' if ok else 'FAIL'} failedGates={failed_gates} blocked={bool(blocked_reasons)} elapsed={elapsed:.1f}s",
        flush=True,
    )
    compact_result = {
        "ok": ok,
        "blocked": bool(blocked_reasons),
        "summary": summary,
        "evidence": report["evidence"],
        "failedGates": failed_gates,
    }
    print("VERIFY_107B_RESULT=" + json.dumps(compact_result, ensure_ascii=False), flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
