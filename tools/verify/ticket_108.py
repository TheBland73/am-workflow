#!/usr/bin/env python3
"""Independent acceptance verifier for ticket 108a (neutral palette).

This script only reads production source. It parses the two palette blocks in
tokens.css, checks the desktop window colours, runs every declared quality
gate, and drives the real Electron Settings UI to capture light/dark windows.
The screenshots are measured with Pillow instead of being trusted by name.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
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
ELECTRON_DRIVER = HERE / "ticket_108_electron.mjs"
GATE_ORDER = ["A1-static", "A2-gates", "A3-screenshots"]

# A3 is a colour-regression gate, not just a whole-window tint check.  The
# seven neutral captures (three independent green runs plus the producer's
# final/attempt captures) are byte-stable: the activity strip is at most
# meanChroma=2.6231 with blueExcess>4 share at most 0.00671, and the whole
# window's blueExcess>6 share is at most 0.00152.  A D-098 mutation restoring
# only light --se-color-accent=#2450c8 makes the selected navigation and
# eyebrow text visibly blue: activity rises to meanChroma=4.1853 and
# blueExcess>4 share=0.01901, while strong blue in the whole window rises to
# 0.00332.  Keep thresholds between those populations with headroom on both
# sides; the local activity limits catch accent leakage before it colours a
# large fraction of the window, and the whole-window ceiling independently
# rejects the diluted strong-blue increase.  The older 5.0/0.02/0.025 limits
# passed that mutation and are superseded by these calibrated limits.
SIDEBAR_ACTIVITY_MEAN_CHROMA_MAX = 3.3
SIDEBAR_ACTIVITY_BLUE_EXCESS_GT4_SHARE_MAX = 0.012
WHOLE_WINDOW_BLUE_EXCESS_GT6_SHARE_MAX = 0.0025

EXPECTED_RAW: dict[str, dict[str, str]] = {
    "light": {
        "--se-color-canvas": "#f5f5f7",
        "--se-color-canvas-raised": "#ffffff",
        "--se-color-surface": "#ffffff",
        "--se-color-surface-subtle": "#f5f5f7",
        "--se-color-surface-hover": "#ebebee",
        "--se-color-surface-raised": "#ffffff",
        "--se-color-surface-translucent": "rgba(255,255,255,0.78)",
        "--se-color-text": "#1d1d1f",
        "--se-color-text-secondary": "#4b4b50",
        "--se-color-text-tertiary": "#8a8a8e",
        "--se-color-border": "#e3e3e6",
        "--se-color-border-subtle": "#eeeeef",
        "--se-color-border-strong": "#d2d2d6",
        "--se-color-accent": "#1d1d1f",
        "--se-color-accent-soft": "rgba(29,29,31,0.08)",
        "--se-color-accent-border": "rgba(29,29,31,0.18)",
        "--se-color-accent-solid": "#1d1d1f",
        "--se-color-on-accent": "#ffffff",
        "--se-color-scrim": "rgba(0,0,0,0.32)",
    },
    "dark": {
        "--se-color-canvas": "#1c1c1e",
        "--se-color-canvas-raised": "#232325",
        "--se-color-surface": "#232325",
        "--se-color-surface-subtle": "#1f1f21",
        "--se-color-surface-hover": "#2c2c2e",
        "--se-color-surface-raised": "#2a2a2c",
        "--se-color-surface-translucent": "rgba(35,35,37,0.78)",
        "--se-color-text": "#f5f5f7",
        "--se-color-text-secondary": "#b8b8bd",
        "--se-color-text-tertiary": "#8e8e93",
        "--se-color-border": "#38383a",
        "--se-color-border-subtle": "#2c2c2e",
        "--se-color-border-strong": "#48484a",
        "--se-color-accent": "#f5f5f7",
        "--se-color-accent-soft": "rgba(245,245,247,0.10)",
        "--se-color-accent-border": "rgba(245,245,247,0.22)",
        "--se-color-accent-solid": "#f5f5f7",
        "--se-color-on-accent": "#1c1c1e",
        "--se-color-scrim": "rgba(0,0,0,0.55)",
    },
}

# Every legacy value named in the 108a table, plus legacy colours found in the
# actual pre-change files. Values that are also part of the new contract
# (notably #ffffff) are subtracted below and therefore never false-positive.
PLANNED_LEGACY_RAW = (
    "#f3f1eb",
    "#faf9f5",
    "#fffefb",
    "#f6f3ec",
    "#efeadf",
    "#ffffff",
    "#1f1c16",
    "#554e42",
    "#857b6b",
    "#e3dcc9",
    "#ece6d6",
    "#cfc5ae",
    "#2450c8",
    "#f6f8ff",
    "rgba(26,22,12,0.38)",
    "rgba(36,80,200,0.10)",
    "rgba(36,80,200,0.25)",
    "rgba(255, 254, 251, 0.82)",
    "#10151c",
    "#151c26",
    "#171e28",
    "#131a23",
    "#1d2633",
    "#1f2937",
    "#e9eef7",
    "#aeb9c9",
    "#718093",
    "#26303d",
    "#1c2530",
    "#334155",
    "#a8c2ff",
    "#0f1420",
    "rgba(2,6,12,0.62)",
    "rgba(168,194,255,0.14)",
    "rgba(168,194,255,0.30)",
    "rgba(23, 30, 40, 0.82)",
)
ACTUAL_LEGACY_RAW = (
    "#f4f1ea",
    "#e8e6df",
    "#f0eee8",
    "#ebe8df",
    "#f4f2ec",
    "#ebe7dc",
    "#18222c",
    "#56616f",
    "#6c7580",
    "#d9d5cb",
    "#e8e4db",
    "#b7b1a5",
    "#1f4fc7",
    "#1b40ad",
    "#e8edfb",
    "#dce6fb",
    "#aebfea",
    "#2853c8",
    "#2147b8",
    "#1a3b9e",
    "#0b1016",
    "#1b2430",
    "#0d1219",
    "#212c3a",
    "#283547",
    "#eff3f8",
    "#a8b4c4",
    "#8d9aac",
    "#303c4c",
    "#263140",
    "#485970",
    "#b7ceff",
    "#c2d3ff",
    "#1f3259",
    "#263e6e",
    "#405f9f",
    "#bdcfff",
    "#91aeec",
    "#e8e6df",
    "rgb(255 254 251 / 0.78)",
    "rgb(31 79 199 / 0.18)",
    "rgb(16 24 34 / 0.42)",
    "rgb(23 30 40 / 0.78)",
    "rgb(183 206 255 / 0.2)",
    "rgb(3 7 12 / 0.64)",
)

# Palette declarations outside the new table still need to move away from
# their old values. They intentionally check "changed from legacy", not an
# invented replacement colour, so implementation can tune these neutrals.
LEGACY_EXTRA_LIGHT = {
    "--se-color-canvas-accent": "#e8e6df",
    "--se-color-surface-inset": "#ebe8df",
    "--se-color-surface-active": "#ebe7dc",
    "--se-color-text-inverse": "#fffefb",
    "--se-color-border-focus": "#1f4fc7",
    "--se-color-accent-hover": "#1b40ad",
    "--se-color-accent-soft-hover": "#dce6fb",
    "--se-color-accent-solid-hover": "#2147b8",
    "--se-color-accent-solid-active": "#1a3b9e",
    "--se-color-focus-ring": "#1f4fc7",
    "--se-color-focus-halo": "rgb(31 79 199 / 0.18)",
    "--se-shadow-color": "24 34 44",
}
LEGACY_EXTRA_DARK = {
    "--se-color-canvas-accent": "#0b1016",
    "--se-color-surface-inset": "#0d1219",
    "--se-color-surface-active": "#283547",
    "--se-color-text-inverse": "#10151c",
    "--se-color-border-focus": "#b7ceff",
    "--se-color-accent-hover": "#c2d3ff",
    "--se-color-accent-soft-hover": "#263e6e",
    "--se-color-accent-solid-hover": "#bdcfff",
    "--se-color-accent-solid-active": "#91aeec",
    "--se-color-focus-ring": "#b7ceff",
    "--se-color-focus-halo": "rgb(183 206 255 / 0.2)",
}

PRODUCTION_SUFFIXES = {
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".css",
    ".html",
    ".htm",
    ".svg",
}
EXCLUDED_PARTS = {
    "node_modules",
    "dist",
    "build",
    "out",
    "coverage",
    "tests",
    "__tests__",
    "fixtures",
    "test-results",
    "playwright-report",
}

COLOR_TOKEN_RE = re.compile(
    r"(?<![0-9A-Za-z_])#[0-9a-fA-F]{3,8}(?![0-9a-fA-F])|rgba?\([^()]*\)",
    re.IGNORECASE,
)
Color = tuple[float, float, float, float]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo", default=str(ROOT), help="checkout root (default: this repository)"
    )
    parser.add_argument(
        "--evidence-dir",
        help="artifact directory (default: <repo>/.se/ctx/108a/runs/<timestamp>)",
    )
    return parser.parse_args()


def parse_css_color(raw: Any) -> Color | None:
    if not isinstance(raw, str):
        return None
    value = raw.strip().lower()
    if value.startswith("#"):
        digits = value[1:]
        if len(digits) in (3, 4):
            digits = "".join(char * 2 for char in digits)
        if len(digits) == 6:
            digits += "ff"
        if len(digits) != 8 or not re.fullmatch(r"[0-9a-f]{8}", digits):
            return None
        return (
            float(int(digits[0:2], 16)),
            float(int(digits[2:4], 16)),
            float(int(digits[4:6], 16)),
            round(int(digits[6:8], 16) / 255, 6),
        )
    match = re.fullmatch(r"(rgba?)\(([^()]*)\)", value)
    if not match:
        return None
    inner = match.group(2).strip()
    alpha = "1"
    if "/" in inner:
        if inner.count("/") != 1:
            return None
        left, alpha = (part.strip() for part in inner.split("/", 1))
        parts = [part for part in re.split(r"[\s,]+", left) if part]
        if len(parts) != 3:
            return None
    else:
        parts = [part for part in re.split(r"\s*,\s*|\s+", inner) if part]
        if len(parts) == 4:
            parts, alpha = parts[:3], parts[3]
        elif len(parts) != 3:
            return None
    try:
        channels: list[float] = []
        for part in parts:
            if part.endswith("%"):
                channels.append(float(part[:-1]) * 255 / 100)
            else:
                channels.append(float(part))
        if alpha.endswith("%"):
            alpha_value = float(alpha[:-1]) / 100
        else:
            alpha_value = float(alpha)
    except ValueError:
        return None
    if any(not math.isfinite(item) or item < 0 or item > 255 for item in channels):
        return None
    if not math.isfinite(alpha_value) or alpha_value < 0 or alpha_value > 1:
        return None
    return (
        round(channels[0], 4),
        round(channels[1], 4),
        round(channels[2], 4),
        round(alpha_value, 6),
    )


def color_text(color: Color) -> str:
    red, green, blue, alpha = color
    if alpha == 1:
        return "#{:02x}{:02x}{:02x}".format(round(red), round(green), round(blue))
    return f"rgba({red:g},{green:g},{blue:g},{alpha:g})"


def same_color(left: Color | None, right: Color | None) -> bool:
    return (
        left is not None
        and right is not None
        and all(abs(a - b) <= 1e-5 for a, b in zip(left, right, strict=True))
    )


EXPECTED: dict[str, dict[str, Color]] = {
    theme: {token: color for token, raw in values.items() if (color := parse_css_color(raw))}
    for theme, values in EXPECTED_RAW.items()
}
ALLOWED_NEW_COLORS = {color for values in EXPECTED.values() for color in values.values()}
LEGACY_COLORS: dict[Color, list[str]] = {}
for raw_legacy in (*PLANNED_LEGACY_RAW, *ACTUAL_LEGACY_RAW):
    parsed = parse_css_color(raw_legacy)
    if parsed is not None and parsed not in ALLOWED_NEW_COLORS:
        LEGACY_COLORS.setdefault(parsed, [])
        if raw_legacy not in LEGACY_COLORS[parsed]:
            LEGACY_COLORS[parsed].append(raw_legacy)


def strip_c_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)


def strip_js_comments(text: str) -> str:
    result: list[str] = []
    index = 0
    length = len(text)
    quote: str | None = None
    while index < length:
        char = text[index]
        nxt = text[index + 1] if index + 1 < length else ""
        if quote is not None:
            result.append(char)
            if char == "\\" and index + 1 < length:
                result.append(nxt)
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in "'\"`":
            quote = char
            result.append(char)
            index += 1
            continue
        if char == "/" and nxt == "*":
            end = text.find("*/", index + 2)
            index = length if end < 0 else end + 2
            continue
        if char == "/" and nxt == "/":
            end = text.find("\n", index + 2)
            index = length if end < 0 else end
            continue
        result.append(char)
        index += 1
    return "".join(result)


def balanced_block(text: str, open_brace: int) -> tuple[str, int] | None:
    if open_brace >= len(text) or text[open_brace] != "{":
        return None
    depth = 0
    quote: str | None = None
    index = open_brace
    while index < len(text):
        char = text[index]
        if quote is not None:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in "'\"`":
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[open_brace + 1 : index], index + 1
        index += 1
    return None


def top_level_rules(css: str) -> list[tuple[str, str]]:
    text = strip_c_comments(css)
    rules: list[tuple[str, str]] = []
    start = 0
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char in "'\"":
            quote = char
            index += 1
            while index < length:
                if text[index] == "\\":
                    index += 2
                    continue
                if text[index] == quote:
                    index += 1
                    break
                index += 1
            continue
        if char == "{":
            prelude = text[start:index].strip()
            extracted = balanced_block(text, index)
            if extracted is None:
                break
            body, after = extracted
            rules.append((prelude, body))
            index = after
            start = after
            continue
        if char == ";":
            start = index + 1
        index += 1
    return rules


def split_declarations(block: str) -> list[tuple[str, str]]:
    segments: list[str] = []
    start = 0
    depth = 0
    quote: str | None = None
    index = 0
    while index < len(block):
        char = block[index]
        if quote is not None:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char == ";" and depth == 0:
            segments.append(block[start:index])
            start = index + 1
        index += 1
    segments.append(block[start:])
    declarations: list[tuple[str, str]] = []
    for segment in segments:
        if ":" not in segment:
            continue
        name, value = segment.split(":", 1)
        name = name.strip()
        value = re.sub(r"\s*!important\s*$", "", value.strip(), flags=re.IGNORECASE)
        if name.startswith("--"):
            declarations.append((name, value.strip()))
    return declarations


def parse_tokens(css: str) -> tuple[dict[str, str], dict[str, str], int, int]:
    light: dict[str, str] = {}
    dark: dict[str, str] = {}
    light_rules = 0
    dark_rules = 0
    dark_selector = re.compile(r"""^:root\s*\[\s*data-theme\s*=\s*(["'])dark\1\s*\]$""")
    for raw_selector, body in top_level_rules(css):
        selector = re.sub(r"\s+", " ", raw_selector).strip()
        declarations = split_declarations(body)
        if selector == ":root":
            light_rules += 1
            for name, value in declarations:
                if name.startswith("--se-"):
                    light[name] = value
        elif dark_selector.fullmatch(selector):
            dark_rules += 1
            for name, value in declarations:
                if name.startswith("--se-"):
                    dark[name] = value
    return light, dark, light_rules, dark_rules


def iter_production_files(repo: Path) -> list[Path]:
    source_root = repo / "src"
    files: list[Path] = []
    if not source_root.is_dir():
        return files
    for path in sorted(source_root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in PRODUCTION_SUFFIXES:
            continue
        parts = path.relative_to(source_root).parts
        if any(part in EXCLUDED_PARTS or part.startswith(".") for part in parts):
            continue
        files.append(path)
    return files


def scan_legacy_colors(path: Path, repo: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    hits: list[dict[str, Any]] = []
    for match in COLOR_TOKEN_RE.finditer(text):
        parsed = parse_css_color(match.group(0))
        if parsed is None or parsed not in LEGACY_COLORS:
            continue
        line = text.count("\n", 0, match.start()) + 1
        hits.append(
            {
                "file": relative(path, repo),
                "line": line,
                "literal": match.group(0),
                "canonical": color_text(parsed),
                "legacy": LEGACY_COLORS[parsed],
            }
        )
    return hits


def relative(path: Path, repo: Path) -> str:
    try:
        return path.resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return str(path)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def good_environment() -> dict[str, str]:
    env = os.environ.copy()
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
    repo: Path,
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
    print(f"=== [{label}] $ {' '.join(command)}", flush=True)
    lines = raw.rstrip().splitlines()
    tail_count = 10 if code != 0 else 3
    for line in lines[-tail_count:]:
        print(f"  {line}", flush=True)
    if len(lines) > tail_count:
        print(f"  ... ({len(lines) - tail_count} earlier lines in raw log)", flush=True)
    print(
        f"=== [{label}] exit={code} elapsed={elapsed:.2f}s "
        f"timedOut={timed_out} log={relative(log_path, repo)}",
        flush=True,
    )
    return {
        "label": label,
        "command": command,
        "exitCode": code,
        "timedOut": timed_out,
        "elapsedSeconds": round(elapsed, 2),
        "log": relative(log_path, repo),
        "logPath": str(log_path),
        "raw": raw,
    }


def is_transient_ui_timeout(raw: str) -> bool:
    return bool(
        re.search(
            r"timed out|timeout(?:error)?|test timeout|hook timeout",
            raw,
            flags=re.IGNORECASE,
        )
    )


def extract_object_for_property(source: str, prop: str) -> str | None:
    match = re.search(rf"\b{re.escape(prop)}\s*:\s*\{{", source)
    if match is None:
        return None
    extracted = balanced_block(source, match.end() - 1)
    return None if extracted is None else extracted[0]


def literal_property(block: str, prop: str) -> str | None:
    match = re.search(rf"(?<![A-Za-z0-9_]){re.escape(prop)}\s*:\s*(['\"`])([^'\"`]+)\1", block)
    return match.group(2) if match else None


def check_window_files(repo: Path, add_check: Any) -> None:
    window_path = repo / "src" / "desktop" / "src" / "main" / "window-options.ts"
    if not window_path.is_file():
        add_check(
            "A1-static",
            "window-options.ts exists",
            False,
            relative(window_path, repo),
        )
        return
    source = strip_js_comments(window_path.read_text(encoding="utf-8"))
    background_matches = re.findall(r"""\bbackgroundColor\s*:\s*(['"])([^'"]+)\1""", source)
    expected_background = parse_css_color("#f5f5f7")
    background_ok = False
    actual_backgrounds: list[str] = []
    for _, raw_color in background_matches:
        actual_backgrounds.append(raw_color)
        if same_color(parse_css_color(raw_color), expected_background):
            background_ok = True
    add_check(
        "A1-static",
        "window-options.ts backgroundColor = #f5f5f7",
        background_ok,
        f"actual={actual_backgrounds or 'missing literal'}",
    )

    constants: list[tuple[Path, str]] = []
    for path in iter_production_files(repo):
        if path.suffix.lower() not in {".ts", ".tsx"}:
            continue
        text = strip_js_comments(path.read_text(encoding="utf-8", errors="replace"))
        match = re.search(
            r"\b(?:const|let|var)\s+TITLEBAR_OVERLAY_COLORS(?:\s*:[^=]+)?\s*=\s*\{",
            text,
        )
        if match is not None:
            extracted = balanced_block(text, match.end() - 1)
            if extracted is not None:
                constants.append((path, extracted[0]))
    constants_ok = False
    if not constants:
        add_check(
            "A1-static",
            "TITLEBAR_OVERLAY_COLORS light/dark values (from 107b)",
            False,
            "declaration missing (expected after ticket 107b is merged)",
        )
    else:
        path, block = constants[0]
        all_constant_checks = True
        wanted = {
            "light": {"color": "#f5f5f7", "symbolColor": "#1d1d1f"},
            "dark": {"color": "#1c1c1e", "symbolColor": "#f5f5f7"},
        }
        for theme, properties in wanted.items():
            theme_block = extract_object_for_property(block, theme)
            for prop, raw_expected in properties.items():
                actual_raw = (
                    literal_property(theme_block, prop) if theme_block is not None else None
                )
                passed = same_color(parse_css_color(actual_raw), parse_css_color(raw_expected))
                all_constant_checks = all_constant_checks and passed
                add_check(
                    "A1-static",
                    f"TITLEBAR_OVERLAY_COLORS.{theme}.{prop} = {raw_expected}",
                    passed,
                    f"actual={actual_raw or 'missing'} source={relative(path, repo)}",
                )
        constants_ok = all_constant_checks

    overlay_block = extract_object_for_property(source, "titleBarOverlay")
    overlay_reference = bool(
        re.search(r"\btitleBarOverlay\s*:\s*TITLEBAR_OVERLAY_COLORS\.light\b", source)
    )
    defaults = {
        "color": "#f5f5f7",
        "symbolColor": "#1d1d1f",
    }
    for prop, raw_expected in defaults.items():
        actual_raw = literal_property(overlay_block, prop) if overlay_block is not None else None
        has_reference = False
        if overlay_block is not None:
            has_reference = bool(
                re.search(
                    rf"\.\.\.\s*TITLEBAR_OVERLAY_COLORS\.light\b|"
                    rf"\b{prop}\s*:\s*TITLEBAR_OVERLAY_COLORS\.light\.{prop}\b",
                    overlay_block,
                )
            )
        passed = (
            same_color(parse_css_color(actual_raw), parse_css_color(raw_expected))
            if actual_raw is not None
            else (has_reference or overlay_reference) and constants_ok
        )
        actual_detail = actual_raw or (
            "TITLEBAR_OVERLAY_COLORS.light reference"
            if has_reference or overlay_reference
            else "missing"
        )
        add_check(
            "A1-static",
            f"window-options.ts default titleBarOverlay.{prop} = {raw_expected}",
            passed,
            f"actual={actual_detail}",
        )


def check_static(repo: Path, add_check: Any) -> None:
    tokens_path = repo / "src" / "ui" / "src" / "styles" / "tokens.css"
    if not tokens_path.is_file():
        add_check("A1-static", "tokens.css exists", False, str(tokens_path))
        return
    tokens_text = tokens_path.read_text(encoding="utf-8")
    light, dark, light_rules, dark_rules = parse_tokens(tokens_text)
    actual_by_theme = {"light": light, "dark": dark}
    add_check(
        "A1-static",
        'top-level :root and :root[data-theme="dark"] palette blocks parse',
        light_rules >= 1 and dark_rules == 1,
        f"rootRules={light_rules} darkRules={dark_rules}",
    )
    for theme in ("light", "dark"):
        actual_map = actual_by_theme[theme]
        for token, raw_expected in EXPECTED_RAW[theme].items():
            raw_actual = actual_map.get(token)
            expected_color = EXPECTED[theme][token]
            actual_color = parse_css_color(raw_actual)
            passed = same_color(actual_color, expected_color)
            if raw_actual is None:
                detail = f"missing; expected={raw_expected}"
            elif actual_color is None:
                detail = f"unparseable={raw_actual!r}; expected={raw_expected}"
            else:
                detail = (
                    f"actual={raw_actual} ({color_text(actual_color)}); "
                    f"expected={raw_expected} ({color_text(expected_color)})"
                )
            add_check(
                "A1-static",
                f"{theme} {token} = {raw_expected}",
                passed,
                detail,
            )

    token_hits = scan_legacy_colors(tokens_path, repo)
    token_hit_detail = (
        f"hits={len(token_hits)}; sample=" + json.dumps(token_hits[:8], ensure_ascii=False)
        if token_hits
        else "hits=0"
    )
    add_check(
        "A1-static",
        "tokens.css contains no legacy palette colour literals",
        not token_hits,
        token_hit_detail,
    )

    for theme, actual_map, legacy_map in (
        ("light", light, LEGACY_EXTRA_LIGHT),
        ("dark", dark, LEGACY_EXTRA_DARK),
    ):
        unchanged: list[str] = []
        for token, old_raw in legacy_map.items():
            actual_raw = actual_map.get(token)
            if actual_raw is None:
                continue
            old_color = parse_css_color(old_raw)
            if old_color is not None:
                if same_color(parse_css_color(actual_raw), old_color):
                    unchanged.append(f"{token}={actual_raw}")
            elif re.sub(r"\s+", " ", actual_raw).strip() == old_raw:
                unchanged.append(f"{token}={actual_raw}")
        add_check(
            "A1-static",
            f"{theme} legacy palette tokens outside the table are no longer old values",
            not unchanged,
            "unchanged=" + ", ".join(unchanged) if unchanged else "all changed or removed",
        )

    all_hits: list[dict[str, Any]] = []
    scanned = 0
    for path in iter_production_files(repo):
        scanned += 1
        all_hits.extend(scan_legacy_colors(path, repo))
    by_file = Counter(str(hit["file"]) for hit in all_hits)
    add_check(
        "A1-static",
        "production src has no legacy palette colour remnants",
        not all_hits,
        f"filesScanned={scanned} hits={len(all_hits)} "
        f"byFile={dict(sorted(by_file.items()))} sample="
        + json.dumps(all_hits[:8], ensure_ascii=False),
    )
    check_window_files(repo, add_check)


def run_gates(
    repo: Path,
    logs_dir: Path,
    env: dict[str, str],
    add_check: Any,
    commands: list[dict[str, Any]],
) -> None:
    uv = shutil.which("uv")
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    comspec = os.environ.get("ComSpec", "cmd.exe")
    gate_specs = [
        ("ruff-check", "uv run ruff check .", "uv", 120),
        ("ruff-format", "uv run ruff format --check .", "uv", 120),
        ("mypy", "uv run mypy src/se", "uv", 300),
        ("ui-build", "npm --prefix src/ui run build", "npm", 300),
        ("pytest", "uv run pytest -q", "uv", 600),
        ("ui-test", "npm --prefix src/ui run test", "npm", 360),
        ("desktop-test", "npm --prefix src/desktop run test", "npm", 360),
    ]
    for label, display, kind, timeout in gate_specs:
        tool = uv if kind == "uv" else npm
        if tool is None:
            add_check(
                "A2-gates",
                display,
                False,
                f"{'uv' if kind == 'uv' else 'npm'} is unavailable on PATH",
            )
            continue
        command = (
            [uv, "run", *display.removeprefix("uv run ").split()]
            if kind == "uv" and uv is not None
            else [comspec, "/d", "/s", "/c", display]
        )
        process = run_process(
            label,
            command,
            cwd=repo,
            env=env,
            logs_dir=logs_dir,
            timeout=timeout,
            repo=repo,
        )
        attempts = [
            {
                key: process[key]
                for key in ("label", "exitCode", "timedOut", "elapsedSeconds", "log")
            }
        ]
        if (
            label == "ui-test"
            and process["exitCode"] != 0
            and not process["timedOut"]
            and is_transient_ui_timeout(process["raw"])
        ):
            print(
                "[verifier] UI test reported an async timeout; retrying once "
                "with a separate raw log",
                flush=True,
            )
            time.sleep(1.5)
            retry = run_process(
                "ui-test-retry1",
                command,
                cwd=repo,
                env=env,
                logs_dir=logs_dir,
                timeout=timeout,
                repo=repo,
            )
            attempts.append(
                {
                    key: retry[key]
                    for key in (
                        "label",
                        "exitCode",
                        "timedOut",
                        "elapsedSeconds",
                        "log",
                    )
                }
            )
            process = retry
        summary = {
            key: process[key]
            for key in ("label", "command", "exitCode", "timedOut", "elapsedSeconds", "log")
        }
        summary["attempts"] = attempts
        commands.append(summary)
        passed = process["exitCode"] == 0 and not process["timedOut"]
        detail = (
            f"exit={process['exitCode']} elapsed={process['elapsedSeconds']:.2f}s "
            f"log={process['log']}"
        )
        if len(attempts) > 1:
            detail += " attempts=" + json.dumps(attempts, ensure_ascii=False)
        add_check("A2-gates", display, passed, detail)


def image_pixels(image: Any) -> Any:
    getter = getattr(image, "get_flattened_data", None)
    if callable(getter):
        return getter()
    return image.getdata()


def rgb_hex(color: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*color)


def analyze_pixels(pixels: list[tuple[int, int, int]]) -> dict[str, Any]:
    count = len(pixels)
    if count == 0:
        return {"pixelCount": 0}
    sum_red = sum_green = sum_blue = 0
    sum_chroma = 0
    chromatic = 0
    strong_chroma = 0
    blue_cast = 0
    strong_blue = 0
    for red, green, blue in pixels:
        sum_red += red
        sum_green += green
        sum_blue += blue
        high = max(red, green, blue)
        low = min(red, green, blue)
        chroma = high - low
        sum_chroma += chroma
        if chroma > 6:
            chromatic += 1
        if chroma > 10:
            strong_chroma += 1
        blue_excess = blue - max(red, green)
        if blue_excess > 4:
            blue_cast += 1
        if blue_excess > 6:
            strong_blue += 1
    average = (sum_red / count, sum_green / count, sum_blue / count)
    luminance = 0.2126 * average[0] + 0.7152 * average[1] + 0.0722 * average[2]
    dominant = Counter(pixels).most_common(5)
    return {
        "pixelCount": count,
        "avgRgb": [round(item, 3) for item in average],
        "avgLuminance": round(luminance, 3),
        "meanChroma": round(sum_chroma / count, 4),
        "chromaticShareGt6": round(chromatic / count, 5),
        "strongChromaShareGt10": round(strong_chroma / count, 5),
        "blueExcessGt4Share": round(blue_cast / count, 5),
        "blueExcessGt6Share": round(strong_blue / count, 5),
        "dominantColors": [
            {"hex": rgb_hex(color), "rgb": list(color), "share": round(freq / count, 5)}
            for color, freq in dominant
        ],
    }


def sample_screenshot(path: Path) -> dict[str, Any]:
    from PIL import Image

    with Image.open(path) as opened:
        image = opened.convert("RGB")
    width, height = image.size
    zones = {
        "main_bg": (0.65, 0.10, 0.86, 0.24),
        "sidebar_bg": (0.03, 0.58, 0.19, 0.68),
        "sidebar_activity": (0.025, 0.35, 0.20, 0.60),
        "topbar": (0.30, 0.015, 0.45, 0.06),
    }
    result: dict[str, Any] = {
        "width": width,
        "height": height,
        "whole": analyze_pixels(list(image_pixels(image))),
        "zones": {},
    }
    for name, (left, top, right, bottom) in zones.items():
        box = (
            round(left * width),
            round(top * height),
            round(right * width),
            round(bottom * height),
        )
        crop = image.crop(box)
        stats = analyze_pixels(list(image_pixels(crop)))
        stats["boxPx"] = list(box)
        stats["fractions"] = [left, top, right, bottom]
        result["zones"][name] = stats
    return result


def evaluate_palette(theme: str, analysis: dict[str, Any]) -> list[tuple[str, bool, str]]:
    zones = analysis["zones"]
    main = zones["main_bg"]
    sidebar_bg = zones["sidebar_bg"]
    sidebar_activity = zones["sidebar_activity"]
    topbar = zones["topbar"]
    whole = analysis["whole"]
    results: list[tuple[str, bool, str]] = []

    def metric(stats: dict[str, Any]) -> str:
        return (
            f"avgRgb={stats['avgRgb']} luminance={stats['avgLuminance']} "
            f"meanChroma={stats['meanChroma']} "
            f"chroma>6={stats['chromaticShareGt6']} "
            f"blueExcess>4={stats['blueExcessGt4Share']} "
            f"dominant={stats['dominantColors'][:2]}"
        )

    neutral_limit = 3.5
    topbar_limit = 3.0
    main_neutral = main["meanChroma"] <= neutral_limit
    sidebar_neutral = sidebar_bg["meanChroma"] <= neutral_limit
    topbar_neutral = topbar["meanChroma"] <= topbar_limit
    if theme == "light":
        main_ok = main_neutral and main["avgLuminance"] >= 230
        sidebar_ok = sidebar_neutral and sidebar_bg["avgLuminance"] >= 230
        topbar_ok = topbar_neutral and topbar["avgLuminance"] >= 235
        limit = "light requires meanChroma<=3.5 (topbar<=3.0) and near-white luminance"
    else:
        main_ok = main_neutral and 18 <= main["avgLuminance"] <= 60
        sidebar_ok = sidebar_neutral and 18 <= sidebar_bg["avgLuminance"] <= 60
        topbar_ok = topbar_neutral and 18 <= topbar["avgLuminance"] <= 70
        limit = "dark requires meanChroma<=3.5 (topbar<=3.0) and neutral-gray luminance"
    results.append(
        (
            f"{theme} main background is {('near-white' if theme == 'light' else 'neutral gray')}",
            main_ok,
            f"{limit}; {metric(main)}",
        )
    )
    results.append(
        (
            f"{theme} blank sidebar background is neutral",
            sidebar_ok,
            f"{metric(sidebar_bg)}",
        )
    )
    results.append(
        (
            f"{theme} topbar background is neutral",
            topbar_ok,
            f"{metric(topbar)}",
        )
    )
    sidebar_activity_ok = (
        sidebar_activity["meanChroma"] <= SIDEBAR_ACTIVITY_MEAN_CHROMA_MAX
        and sidebar_activity["blueExcessGt4Share"] <= SIDEBAR_ACTIVITY_BLUE_EXCESS_GT4_SHARE_MAX
    )
    results.append(
        (
            f"{theme} sidebar selection has no royal-blue cast",
            sidebar_activity_ok,
            f"limits meanChroma<={SIDEBAR_ACTIVITY_MEAN_CHROMA_MAX} and "
            f"blueExcess>4 share<={SIDEBAR_ACTIVITY_BLUE_EXCESS_GT4_SHARE_MAX}; "
            + metric(sidebar_activity),
        )
    )
    whole_ok = whole["blueExcessGt6Share"] <= WHOLE_WINDOW_BLUE_EXCESS_GT6_SHARE_MAX
    results.append(
        (
            f"{theme} whole window has no dominant blue cast",
            whole_ok,
            f"limit blueExcess>6 share<={WHOLE_WINDOW_BLUE_EXCESS_GT6_SHARE_MAX}; {metric(whole)}",
        )
    )
    return results


def runtime_port_failure(raw: str, result: dict[str, Any] | None) -> bool:
    combined = raw
    if isinstance(result, dict):
        combined += "\n" + "\n".join(str(item) for item in result.get("setupFailures", []))
    return bool(
        re.search(
            r"EADDRINUSE|address already in use|port \d+ is (?:already )?in use|"
            r"failed to listen.*occupied|strict port",
            combined,
            flags=re.IGNORECASE,
        )
    )


def check_runtime(
    repo: Path,
    runtime_dir: Path,
    logs_dir: Path,
    env: dict[str, str],
    add_check: Any,
    commands: list[dict[str, Any]],
) -> None:
    node = shutil.which("node")
    if node is None:
        add_check(
            "A3-screenshots",
            "real Electron runtime screenshots measured",
            False,
            "node unavailable on PATH",
        )
        return
    if not ELECTRON_DRIVER.is_file():
        add_check(
            "A3-screenshots",
            "real Electron runtime screenshots measured",
            False,
            f"driver missing: {relative(ELECTRON_DRIVER, repo)}",
        )
        return
    result: dict[str, Any] | None = None
    final_raw = ""
    final_process: dict[str, Any] | None = None
    for attempt in range(1, 4):
        attempt_dir = (
            runtime_dir
            if attempt == 1
            else runtime_dir.with_name(f"{runtime_dir.name}-attempt-{attempt}")
        )
        attempt_dir.mkdir(parents=True, exist_ok=True)
        result_path = attempt_dir / "electron-result.json"
        process = run_process(
            f"electron-runtime-{attempt}",
            [
                node,
                str(ELECTRON_DRIVER),
                "--repo",
                str(repo),
                "--python",
                sys.executable,
                "--evidence-dir",
                str(attempt_dir),
                "--result",
                str(result_path),
            ],
            cwd=repo,
            env=env,
            logs_dir=logs_dir,
            timeout=360,
            repo=repo,
        )
        commands.append(
            {
                key: process[key]
                for key in ("label", "command", "exitCode", "timedOut", "elapsedSeconds", "log")
            }
        )
        result = None
        if result_path.is_file():
            try:
                result = json.loads(result_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                result = None
        final_process = process
        final_raw = process["raw"]
        runtime_dir = attempt_dir
        if process["exitCode"] == 0 and isinstance(result, dict) and result.get("ok"):
            break
        if attempt < 3 and runtime_port_failure(final_raw, result):
            print(
                f"[verifier] Electron dev port appears occupied; waiting before "
                f"runtime attempt {attempt + 1}",
                flush=True,
            )
            time.sleep(3)
            continue
        break
    if (
        final_process is None
        or final_process["exitCode"] != 0
        or not isinstance(result, dict)
        or not result.get("ok")
    ):
        failures = result.get("setupFailures", []) if isinstance(result, dict) else []
        detail = "; ".join(str(item) for item in failures) or (
            f"exit={final_process['exitCode'] if final_process else 'missing'} "
            f"log={final_process['log'] if final_process else 'missing'}"
        )
        add_check(
            "A3-screenshots",
            "real Electron runtime screenshots captured",
            False,
            detail[:1500],
        )
        return

    try:
        from PIL import Image  # noqa: F401
    except ImportError as error:
        add_check(
            "A3-screenshots",
            "Pillow available for screenshot colour measurement",
            False,
            str(error),
        )
        return

    captured = result.get("screenshots", {})
    required_shots = ("light", "dark")
    samples: dict[str, Any] = {}
    all_present = True
    for theme in required_shots:
        entry = captured.get(theme) if isinstance(captured, dict) else None
        shot_path = runtime_dir / "screenshots" / f"{theme}.png" if entry is None else None
        if isinstance(entry, dict) and entry.get("path"):
            shot_path = Path(str(entry["path"]))
        if shot_path is None or not shot_path.is_file():
            all_present = False
            add_check(
                "A3-screenshots",
                f"{theme} real window screenshot exists",
                False,
                f"missing; result entry={entry}",
            )
            continue
        actual_hash = sha256_file(shot_path)
        reported_hash = entry.get("sha256") if isinstance(entry, dict) else None
        state = result.get("states", {}).get(theme, {})
        dataset = state.get("dataset", {}) if isinstance(state, dict) else {}
        add_check(
            "A3-screenshots",
            f"{theme} real Electron state and screenshot present",
            reported_hash == actual_hash and dataset.get("theme") == theme,
            f"path={relative(shot_path, repo)} sha256={actual_hash} "
            f"dataset={dataset} reportedHashMatch={reported_hash == actual_hash}",
        )
        try:
            analysis = sample_screenshot(shot_path)
        except Exception as error:  # Pillow/decoder failure is evidence, not a crash.
            add_check(
                "A3-screenshots",
                f"{theme} screenshot decoded and sampled with Pillow",
                False,
                f"{type(error).__name__}: {error}",
            )
            continue
        samples[theme] = {
            "path": relative(shot_path, repo),
            "absolutePath": str(shot_path),
            "sha256": actual_hash,
            "state": state,
            **analysis,
        }
        for name, passed, detail in evaluate_palette(theme, analysis):
            add_check("A3-screenshots", name, passed, detail)
    sample_path = runtime_dir / "color-samples.json"
    sample_path.write_text(
        json.dumps(
            {
                "ok": all_present and len(samples) == len(required_shots),
                "thresholds": {
                    "mainBgAndSidebarBgMeanChromaMax": 3.5,
                    "topbarMeanChromaMax": 3.0,
                    "sidebarActivityMeanChromaMax": SIDEBAR_ACTIVITY_MEAN_CHROMA_MAX,
                    "sidebarActivityBlueExcessGt4ShareMax": SIDEBAR_ACTIVITY_BLUE_EXCESS_GT4_SHARE_MAX,
                    "wholeWindowBlueExcessGt6ShareMax": WHOLE_WINDOW_BLUE_EXCESS_GT6_SHARE_MAX,
                    "lightMainSidebarMinLuminance": 230,
                    "lightTopbarMinLuminance": 235,
                    "darkMainSidebarLuminanceRange": [18, 60],
                    "darkTopbarLuminanceRange": [18, 70],
                },
                "samples": samples,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    add_check(
        "A3-screenshots",
        "Pillow colour samples written with screenshot hashes",
        all_present and len(samples) == len(required_shots),
        f"samples={relative(sample_path, repo)} themes={list(samples)}",
    )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()
    repo = Path(args.repo).resolve()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir = (
        Path(args.evidence_dir).resolve()
        if args.evidence_dir
        else repo / ".se" / "ctx" / "108a" / "runs" / f"{stamp}-{os.getpid()}"
    )
    logs_dir = run_dir / "logs"
    runtime_dir = run_dir / "runtime"
    for directory in (logs_dir, runtime_dir):
        directory.mkdir(parents=True, exist_ok=True)
    checks: list[dict[str, Any]] = []
    commands: list[dict[str, Any]] = []
    started = time.monotonic()
    print(
        f"VERIFY_108A runDir={relative(run_dir, repo)} repo={repo} python={sys.executable}",
        flush=True,
    )

    def add_check(gate: str, name: str, passed: bool, detail: str) -> None:
        item = {
            "gate": gate,
            "name": name,
            "passed": bool(passed),
            "detail": detail,
        }
        checks.append(item)
        print(f"{'PASS' if passed else 'FAIL'} [{gate}] {name}: {detail}", flush=True)

    check_static(repo, add_check)
    env = good_environment()
    run_gates(repo, logs_dir, env, add_check, commands)
    if os.name == "nt":
        check_runtime(repo, runtime_dir, logs_dir, env, add_check, commands)
    else:
        add_check(
            "A3-screenshots",
            "real Electron runtime screenshots measured",
            False,
            f"native window capture requires Windows; current os={os.name}",
        )

    failed_gates = [
        gate
        for gate in GATE_ORDER
        if any(not item["passed"] and item["gate"] == gate for item in checks)
    ]
    for item in checks:
        if not item["passed"] and item["gate"] not in failed_gates:
            failed_gates.append(item["gate"])
    ok = bool(checks) and not failed_gates
    elapsed = round(time.monotonic() - started, 3)
    passed_count = sum(1 for item in checks if item["passed"])
    failed_count = len(checks) - passed_count
    summary = (
        f"108a verifier {'PASS' if ok else 'FAIL'}: {passed_count} passed, "
        f"{failed_count} failed; failed gates={failed_gates}; elapsed={elapsed:.1f}s"
    )
    report = {
        "ok": ok,
        "summary": summary,
        "ticket": "108a",
        "evidence": {
            "runDir": relative(run_dir, repo),
            "report": relative(run_dir / "report.json", repo),
            "colorSamples": relative(runtime_dir / "color-samples.json", repo),
            "screenshots": {
                theme: relative(runtime_dir / "screenshots" / f"{theme}.png", repo)
                for theme in ("initial", "light", "dark")
            },
        },
        "failedGates": failed_gates,
        "checks": checks,
        "commands": commands,
        "durationSeconds": elapsed,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
    }
    report_path = run_dir / "report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("\n===== TICKET 108A VERIFIER SUMMARY =====", flush=True)
    for gate in GATE_ORDER:
        gate_checks = [item for item in checks if item["gate"] == gate]
        passed = sum(1 for item in gate_checks if item["passed"])
        print(f"{gate}: {passed}/{len(gate_checks)} passed", flush=True)
    print(f"EVIDENCE_DIR={relative(run_dir, repo)}", flush=True)
    print(
        f"VERDICT={'PASS' if ok else 'FAIL'} failedGates={failed_gates} elapsed={elapsed:.1f}s",
        flush=True,
    )
    compact = {
        "ok": ok,
        "summary": summary,
        "failedGates": failed_gates,
        "evidence": report["evidence"],
    }
    print("VERIFY_108A_RESULT=" + json.dumps(compact, ensure_ascii=False), flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
