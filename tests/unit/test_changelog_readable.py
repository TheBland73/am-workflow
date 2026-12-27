"""Unit: the derived changelog is a readable task list, not a file inventory (D-119)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from se.changelog import ChangelogWriter

pytestmark = pytest.mark.unit


def _entry(**fields: Any) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "task_id": "T1",
        "commit": "1234567890abcdef",
        "status": "SUCCESS",
        "files_modified": [],
        "title": "任务标题",
        "source": "code",
    }
    return defaults | fields


def _write(tmp_path: Path, entries: list[dict[str, Any]]) -> Path:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "changelog.ndjson").write_text(
        "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries),
        encoding="utf-8",
    )
    return ChangelogWriter(tmp_path).write("run-readable")


def _sections(text: str) -> dict[str, list[str]]:
    return {
        name: text.split(f"### {name}\n\n", 1)[1].split("\n\n###", 1)[0].splitlines()
        for name in ("Added", "Changed", "Fixed", "Removed")
    }


def test_explicit_change_type_controls_sections_and_task_order(tmp_path: Path) -> None:
    created = [{"path": "src/app.py", "change": "created"}]
    modified = [{"path": "src/app.py", "change": "modified"}]
    out = _write(
        tmp_path,
        [
            _entry(
                task_id="T4", title="移除旧接口", change_type="removal", files_modified=modified
            ),
            _entry(task_id="T3", title="修复登录超时", change_type="fix", files_modified=created),
            _entry(
                task_id="T1", title="支持导出报告", change_type="feature", files_modified=modified
            ),
            _entry(
                task_id="T2",
                title="优化搜索速度",
                change_type="improvement",
                files_modified=created,
            ),
        ],
    )

    assert out.read_text(encoding="utf-8") == (
        "# Changelog\n\n"
        "## [run-readable]\n\n"
        "### Added\n\n- 支持导出报告（T1 · 12345678）\n\n"
        "### Changed\n\n- 优化搜索速度（T2 · 12345678）\n\n"
        "### Fixed\n\n- 修复登录超时（T3 · 12345678）\n\n"
        "### Removed\n\n- 移除旧接口（T4 · 12345678）\n"
    )


def test_legacy_records_use_conservative_file_fallback(tmp_path: Path) -> None:
    out = _write(
        tmp_path,
        [
            _entry(task_id="T1", title="旧修复记录", status="FIXED", files_modified=[]),
            _entry(
                task_id="T2",
                title="首次新增",
                files_modified=[
                    {"path": "src/new.py", "change": "created"},
                    {"path": "src/old.py", "change": "modified"},
                ],
            ),
            _entry(
                task_id="T3",
                title="修正行为",
                files_modified=[
                    {"path": "src/a.py", "change": "modified"},
                    {"path": "src/b.py", "change": "deleted"},
                ],
            ),
            _entry(
                task_id="T4",
                title="删除废弃文件",
                files_modified=[{"path": "src/gone.py", "change": "deleted"}],
            ),
            _entry(task_id="T5", title="无文件记录"),
            _entry(
                task_id="T6",
                title="非法类型仍保守归类",
                change_type="guess",
                files_modified=[{"path": "src/c.py", "change": "created"}],
            ),
        ],
    )
    text = out.read_text(encoding="utf-8")
    sections = _sections(text)

    assert sections["Fixed"] == ["- 旧修复记录（T1 · 12345678）"]
    assert sections["Added"] == [
        "- 首次新增（T2 · 12345678）",
        "- 非法类型仍保守归类（T6 · 12345678）",
    ]
    assert sections["Changed"] == ["- 修正行为（T3 · 12345678）", "- 无文件记录（T5 · 12345678）"]
    assert sections["Removed"] == ["- 删除废弃文件（T4 · 12345678）"]


def test_missing_title_never_renders_empty_and_entries_stay_single_line(tmp_path: Path) -> None:
    out = _write(
        tmp_path,
        [
            _entry(title="  修复\n  登录超时  "),
            _entry(task_id="T2", title="  "),
            _entry(
                task_id="",
                title=None,
                files_modified=[{"path": " src/fallback.py ", "change": "modified"}],
            ),
            _entry(task_id="T4", title="", commit="", files_modified=[]),
            _entry(
                task_id="T5",
                title="多文件任务只占一行",
                files_modified=[
                    {"path": "src/a.py", "change": "created"},
                    {"path": "src/b.py", "change": "created"},
                ],
            ),
        ],
    )
    text = out.read_text(encoding="utf-8")
    sections = _sections(text)

    assert sections["Changed"] == [
        "- 修复 登录超时（T1 · 12345678）",
        "- T2（T2 · 12345678）",
        "- src/fallback.py（未知任务 · 12345678）",
        "- T4（T4 · 未知提交）",
    ]
    assert sections["Added"] == ["- 多文件任务只占一行（T5 · 12345678）"]


def test_legacy_ndjson_borrows_titles_from_frozen_task_md(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "task.md").write_text(
        "# Tasks\n\n"
        "- [ ] T1.1 初始化工程与数据层 <!-- id: T1.1; kind: coding; allowed-files: src/a.py -->\n"
        "- [x] T1.2 过期任务标题 <!-- id: T1.2; kind: coding; allowed-files: src/b.py -->\n",
        encoding="utf-8",
    )
    (artifacts / "changelog.ndjson").write_text(
        "".join(
            json.dumps(entry, ensure_ascii=False) + "\n"
            for entry in [
                _entry(
                    task_id="T1.1",
                    title=None,
                    files_modified=[{"path": "src/a.py", "change": "created"}],
                ),
                _entry(
                    task_id="T1.2",
                    title="显式标题优先",
                    files_modified=[{"path": "src/b.py", "change": "modified"}],
                ),
                _entry(
                    task_id="T1.3",
                    title=None,
                    files_modified=[{"path": "src/c.py", "change": "created"}],
                ),
            ]
        ),
        encoding="utf-8",
    )

    out = ChangelogWriter(tmp_path).write("run-legacy")

    sections = _sections(out.read_text(encoding="utf-8"))
    assert sections["Added"] == [
        "- 初始化工程与数据层（T1.1 · 12345678）",
        "- T1.3（T1.3 · 12345678）",
    ]
    assert sections["Changed"] == ["- 显式标题优先（T1.2 · 12345678）"]
    assert "过期任务标题" not in out.read_text(encoding="utf-8")


def test_renderer_never_mutates_ndjson_and_keeps_original_entry_order(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    source = artifacts / "changelog.ndjson"
    raw = (
        json.dumps(_entry(task_id="T2", title="第二", change_type="feature"), ensure_ascii=False)
        + "\n"
        + "not json\n"
        + json.dumps(_entry(task_id="T1", title="第一", change_type="feature"), ensure_ascii=False)
        + "\n"
    ).encode("utf-8")
    source.write_bytes(raw)

    writer = ChangelogWriter(tmp_path)
    out = writer.write("run-source")

    assert source.read_bytes() == raw
    assert writer.skipped_lines == 1
    text = out.read_text(encoding="utf-8")
    assert text.index("- 第二（T2 · 12345678）") < text.index("- 第一（T1 · 12345678）")
    assert "not json" not in text
    assert "src/" not in text
