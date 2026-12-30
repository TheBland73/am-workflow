"""Deterministic delivery checks for runs that request an Android release APK.

Planning must put final integration and artifact production in the terminal task,
and a green ticket graph alone is not enough: the canonical project must contain
an actual, structurally valid Flutter release APK before the run may complete.
"""

from __future__ import annotations

import hashlib
import re
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .attempts import is_allowed_path

_ANDROID_RELEASE = re.compile(
    r"(?i)(?:\bapk\b|安装包|安卓.{0,16}(?:发布|交付|产出)|android.{0,24}release)"
)
_FINAL_APK = "release/beibei-word-release.apk"
_REQUIRED_PLAN_FILES = (
    "lib/main.dart",
    "android/app/build.gradle.kts",
    "pubspec.yaml",
    ".github/workflows/ci.yml",
    _FINAL_APK,
)
_SKELETON_MARKER = "工程骨架已就绪"


def requests_android_release(idea: str) -> bool:
    """Return True when the operator's idea explicitly asks for an Android release."""
    return bool(_ANDROID_RELEASE.search(idea or ""))


def _covers(allowed: Sequence[str], path: str) -> bool:
    return is_allowed_path(path, allowed)


def plan_delivery_gaps(items: Sequence[Mapping[str, Any]], idea: str) -> list[str]:
    """Return actionable plan defects for an Android release request.

    The terminal integration task owns the entrypoint and thin packaging files so
    that a plan cannot finish with a merge done, a CI file added, but the real
    app still disconnected or absent. The individual task's TCs remain evidence
    for its own behaviour; this check closes the plan-to-artifact gap.
    """
    if not requests_android_release(idea) or not items:
        return []
    ids = [str(item.get("id")) for item in items]
    referenced = {str(dep) for item in items for dep in item.get("deps", [])}
    terminals = [item for item in items if str(item.get("id")) not in referenced]
    if len(terminals) != 1:
        return [
            f"最终集成交付任务必须唯一，当前终端任务为 {[item.get('id') for item in terminals]}"
        ]
    final = terminals[0]
    allowed = [str(pattern) for pattern in final.get("allowed_files", [])]
    gaps = [
        f"最终任务 {final.get('id')} 的 allowed-files 未覆盖真实交付所需文件 {required}"
        for required in _REQUIRED_PLAN_FILES
        if not _covers(allowed, required)
    ]
    # A terminal task must depend on every other task (directly or transitively);
    # otherwise an independent branch may still be working or abandoned when the
    # so-called final artifact is produced.
    done: set[str] = set()

    def visit(task_id: str, trail: frozenset[str] = frozenset()) -> set[str]:
        if task_id in done:
            return {task_id}
        if task_id in trail:
            return set()
        item = next(entry for entry in items if str(entry.get("id")) == task_id)
        result = {task_id}
        for dep in item.get("deps", []):
            result |= visit(str(dep), trail | {task_id})
        done.update(result)
        return result

    final_scope = visit(str(final.get("id")))
    if final_scope != set(ids):
        gaps.append(
            f"最终任务 {final.get('id')} 必须依赖全部实现任务；未覆盖 {sorted(set(ids) - final_scope)}"
        )
    earlier_tcs = {
        str(tc)
        for item in items
        if item is not final
        for tc in (item.get("anchors") or {}).get("test_cases", [])
    }
    final_tcs = set((final.get("anchors") or {}).get("test_cases", []))
    missing_tcs = sorted(earlier_tcs - final_tcs)
    if missing_tcs:
        gaps.append(f"最终集成任务必须回归全部行为用例；缺少 {missing_tcs}")
    return gaps


def delivery_snapshot(project_root: Path, idea: str) -> dict[str, Any]:
    """Inspect the canonical project and return a sealable delivery verdict."""
    root = Path(project_root)
    required = requests_android_release(idea)
    snapshot: dict[str, Any] = {
        "required": required,
        "kind": "android-release-apk" if required else None,
        "passed": not required,
        "gaps": [],
    }
    if not required:
        return snapshot
    gaps: list[str] = []
    android_gradle = root / "android" / "app" / "build.gradle.kts"
    if not android_gradle.is_file():
        gaps.append("缺少 Flutter Android 工程 android/app/build.gradle.kts")
    main = root / "lib" / "main.dart"
    try:
        main_text = main.read_text(encoding="utf-8")
    except OSError:
        main_text = ""
        gaps.append("缺少应用入口 lib/main.dart")
    else:
        if _SKELETON_MARKER in main_text:
            gaps.append("lib/main.dart 仍是工程骨架占位页，尚未接入真实业务界面")
    apk = root / _FINAL_APK
    if not apk.is_file():
        gaps.append(f"缺少可安装的 release APK：{_FINAL_APK}")
    else:
        size = apk.stat().st_size
        snapshot["size"] = size
        snapshot["sha256"] = hashlib.sha256(apk.read_bytes()).hexdigest()
        if size < 5_000_000:
            gaps.append(f"release APK 体积异常（{size} bytes），疑似占位文件")
        else:
            try:
                with zipfile.ZipFile(apk) as archive:
                    names = archive.namelist()
                    needed = {
                        "AndroidManifest.xml": "AndroidManifest.xml" in names,
                        "DEX": any(
                            name.startswith("classes") and name.endswith(".dex") for name in names
                        ),
                        "Flutter AOT": any(name.endswith("/libapp.so") for name in names),
                        "Flutter assets": any(
                            name.startswith("assets/flutter_assets/") for name in names
                        ),
                        "ZIP integrity": archive.testzip() is None,
                    }
            except (OSError, zipfile.BadZipFile) as error:
                gaps.append(f"release APK 不是有效 ZIP/APK：{type(error).__name__}: {error}")
            else:
                snapshot["apk_entries"] = needed
                gaps.extend(
                    f"release APK 缺少有效内容：{label}" for label, ok in needed.items() if not ok
                )
    snapshot["artifact"] = _FINAL_APK if apk.is_file() else None
    snapshot["gaps"] = gaps
    snapshot["passed"] = not gaps
    return snapshot


__all__ = ["delivery_snapshot", "plan_delivery_gaps", "requests_android_release", "_FINAL_APK"]
