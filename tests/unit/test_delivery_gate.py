"""Regression tests for end-to-end delivery (not merely ticket) acceptance."""

from __future__ import annotations

import hashlib
import json
import os
import zipfile
from pathlib import Path
from typing import Any

from se.orchestrator import Orchestrator
from se.orchestrator._internal import attempts, delivery

IDEA = "做一个面向安卓用户的 Flutter 应用，交付可安装的 release APK。"


def test_generated_flutter_caches_do_not_count_as_source_drift() -> None:
    allowed = ["lib/**", "pubspec.yaml", "android/**"]
    changed = [
        "lib/main.dart",
        "pubspec.lock",
        ".dart_tool/flutter_build/dart_plugin_registrant.dart",
        ".dart_tool/hooks_runner/shared/sqlite3/build/sqlite3.dll",
        "build/app/outputs/flutter-apk/app-release.apk",
        "android/.gradle/8.12/fileHashes.bin",
        "android/app/build/intermediates/merged_manifest.xml",
        "evil.py",
    ]
    assert attempts.drift_paths(changed, allowed) == ["pubspec.lock", "evil.py"]
    assert attempts.is_ephemeral_build_artifact(".flutter-plugins-dependencies")
    assert not attempts.is_ephemeral_build_artifact("build_tools/deploy.py")
    assert not attempts.is_ephemeral_build_artifact("lib/build/generated.dart")


def test_generated_cache_diff_is_not_sent_to_reviewer_or_fixer() -> None:
    real = (
        "diff --git a/lib/main.dart b/lib/main.dart\n"
        "--- a/lib/main.dart\n+++ b/lib/main.dart\n@@ -1 +1 @@\n+real source\n"
    )
    generated = (
        "diff --git a/.dart_tool/hooks_runner/sqlite3/hook.dill b/.dart_tool/hooks_runner/sqlite3/hook.dill\n"
        "Binary or oversized untracked file omitted (91234 bytes).\n"
    )
    assert attempts.strip_ephemeral_diff(real + generated) == real


def test_non_android_run_keeps_existing_delivery_semantics(tmp_path: Path) -> None:
    assert delivery.requests_android_release("实现一个待办 CLI") is False
    assert delivery.plan_delivery_gaps([], "实现一个待办 CLI") == []
    assert delivery.delivery_snapshot(tmp_path, "实现一个待办 CLI") == {
        "required": False,
        "kind": None,
        "passed": True,
        "gaps": [],
    }


def test_plan_requires_single_terminal_that_owns_real_delivery() -> None:
    files = [
        "lib/**",
        "test/**",
        "android/**",
        "pubspec.yaml",
        "pubspec.lock",
        ".github/workflows/**",
        "release/beibei-word-release.apk",
    ]
    broken = [
        {
            "id": "T1.1",
            "deps": [],
            "allowed_files": ["lib/**"],
            "anchors": {"test_cases": ["TC-01"]},
        },
        {
            "id": "T1.2",
            "deps": ["T1.1"],
            "allowed_files": [".github/workflows/**"],
            "anchors": {"test_cases": []},
        },
    ]
    gaps = delivery.plan_delivery_gaps(broken, IDEA)
    assert any("android/app/build.gradle.kts" in gap for gap in gaps)
    assert any("pubspec.yaml" in gap for gap in gaps)
    assert any("缺少 ['TC-01']" in gap for gap in gaps)

    good = [
        {
            "id": "T1.1",
            "deps": [],
            "allowed_files": ["lib/**", "test/**"],
            "anchors": {"test_cases": ["TC-01"]},
        },
        {
            "id": "T1.2",
            "deps": ["T1.1"],
            "allowed_files": files,
            "anchors": {"test_cases": ["TC-01", "TC-02"]},
        },
    ]
    assert delivery.plan_delivery_gaps(good, IDEA) == []


def test_plan_rejects_disconnected_branch_or_multiple_terminals() -> None:
    common = [
        "lib/**",
        "test/**",
        "android/**",
        "pubspec.yaml",
        "pubspec.lock",
        ".github/workflows/**",
        "release/beibei-word-release.apk",
    ]
    tasks: list[dict[str, Any]] = [
        {"id": "A", "deps": [], "allowed_files": ["lib/**"], "anchors": {"test_cases": []}},
        {"id": "B", "deps": [], "allowed_files": ["test/**"], "anchors": {"test_cases": []}},
        {"id": "F", "deps": ["A"], "allowed_files": common, "anchors": {"test_cases": []}},
    ]
    gaps = delivery.plan_delivery_gaps(tasks, IDEA)
    assert any("必须唯一" in gap for gap in gaps)


def _write_tree(root: Path, *, skeleton: bool, apk: bool = True) -> Path:
    (root / "lib").mkdir(parents=True, exist_ok=True)
    (root / "android" / "app").mkdir(parents=True, exist_ok=True)
    (root / "release").mkdir(parents=True, exist_ok=True)
    (root / "android" / "app" / "build.gradle.kts").write_text("// android\n", encoding="utf-8")
    main = (
        "// 工程骨架已就绪\nvoid main() {}\n"
        if skeleton
        else "import 'app/app_state.dart';\nvoid main() { runApp(RealApp()); }\n"
    )
    (root / "lib" / "main.dart").write_text(main, encoding="utf-8")
    if apk:
        path = root / delivery._FINAL_APK
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("AndroidManifest.xml", "manifest")
            archive.writestr("classes.dex", "dex")
            archive.writestr("lib/arm64-v8a/libapp.so", "elf")
            archive.writestr("assets/flutter_assets/AssetManifest.json", "{}")
            archive.writestr("padding.bin", os.urandom(5_300_000))
    return root


def test_snapshot_accepts_only_a_real_apk_and_rejects_skeleton(tmp_path: Path) -> None:
    good = _write_tree(tmp_path / "good", skeleton=False)
    snap = delivery.delivery_snapshot(good, IDEA)
    assert snap["passed"] is True
    assert snap["artifact"] == delivery._FINAL_APK
    assert snap["size"] >= 5_000_000
    assert snap["sha256"] == hashlib.sha256((good / delivery._FINAL_APK).read_bytes()).hexdigest()
    assert all(snap["apk_entries"].values())

    skeleton = _write_tree(tmp_path / "skeleton", skeleton=True)
    gaps = delivery.delivery_snapshot(skeleton, IDEA)["gaps"]
    assert any("工程骨架占位页" in gap for gap in gaps)

    fake = _write_tree(tmp_path / "fake", skeleton=False, apk=False)
    (fake / delivery._FINAL_APK).write_bytes(b"not an apk" * 1_000_000)
    snap = delivery.delivery_snapshot(fake, IDEA)
    assert snap["passed"] is False
    assert any("有效 ZIP/APK" in gap for gap in snap["gaps"])

    missing = _write_tree(tmp_path / "missing", skeleton=False, apk=False)
    gaps = delivery.delivery_snapshot(missing, IDEA)["gaps"]
    assert any("缺少可安装的 release APK" in gap for gap in gaps)


def test_review_prompt_includes_operator_idea_to_catch_fake_delivery(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_text(
        json.dumps({"idea": IDEA}, ensure_ascii=False), encoding="utf-8"
    )
    prompt = Orchestrator._review_prompt(
        tmp_path,
        {"id": "T1.5", "allowed_files": [".github/workflows/ci.yml"], "anchors": {}},
        {"id": "T1.5-a1-N_code", "attempt_no": 1},
        "T1.5-a1-N_review",
        "diff --git a/.github/workflows/ci.yml",
        [{"command": "flutter test", "exit_code": 0}],
    )
    assert "真实交付物" in prompt
    assert IDEA in prompt
    assert "flutter test" in prompt


def test_review_prompt_scopes_whole_product_only_to_terminal_delivery(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_text(
        json.dumps({"idea": IDEA}, ensure_ascii=False), encoding="utf-8"
    )
    common = (
        tmp_path,
        {"id": "T1.1", "allowed_files": ["lib/main.dart"], "anchors": {}},
        {"id": "T1.1-a2-N_fix", "attempt_no": 2},
        "T1.1-a2-N_review",
        "diff --git a/lib/main.dart",
        [{"command": "flutter test", "exit_code": 0}],
    )
    intermediate = Orchestrator._review_prompt(*common, is_terminal_delivery=False)
    assert "本票是阶段子任务" in intermediate
    assert "不得据此给 NOT_CONFIRMED" in intermediate
    assert IDEA in intermediate
    final = Orchestrator._review_prompt(*common, is_terminal_delivery=True)
    assert "本票是最终集成交付任务" in final
    assert "阶段子任务" not in final


def test_role_prompts_require_real_final_artifact_not_only_ci() -> None:
    root = Path(__file__).resolve().parents[2] / "roles"
    planner = (root / "planner" / "prompt.md").read_text(encoding="utf-8")
    coder = (root / "coder" / "prompt.md").read_text(encoding="utf-8")
    reviewer = (root / "reviewer" / "prompt.md").read_text(encoding="utf-8")
    assert "release/beibei-word-release.apk" in planner
    assert "flutter build apk --release" in planner
    assert "只是新增 CI" in coder
    assert "flutter build apk --release" in coder
    assert "不能判通过" in reviewer
    assert "对于中途子任务" in reviewer
    assert "不能因此给 NOT_CONFIRMED" in reviewer
