"""doc_store 纯函数 + FileDocStore 落盘层的单测。

全部用 ``tmp_path`` 和内存字符串，不依赖真实 run 目录、不联网、不 sleep。
"""
from __future__ import annotations

import pytest

from app import storage
from app.engine import doc_store
from app.engine.doc_store import (
    AddDep,
    AddTask,
    DeleteTask,
    DocPatchError,
    MoveTask,
    RemoveDep,
    RenameTask,
    SetAcceptance,
    apply_all,
    content_hash,
    parse,
    segments,
)
from app.engine.doc_store_file import DocConflictError, DocStoreError, FileDocStore
from app.engine.tasks import parse_tasks

TASK_MD = """# 任务清单

- [ ] 2 接口实现 <!-- id: T1; deps: ; design-section: 2; test-cases: TC-01, TC-02; assignee: dev -->
- [ ] 3 数据层 <!-- id: T2; deps: T1; design-section: 3; test-cases: TC-03; assignee: dev -->
- [ ] 4 收尾 <!-- id: T3; deps: ; design-section: 2; test-cases: ; assignee: dev -->

## 备注

旁路仍在跑，写完再接线。
"""


def _reason(exc_info: pytest.ExceptionInfo[BaseException]) -> str:
    assert isinstance(exc_info.value, DocPatchError)
    return exc_info.value.reason


def _lines(text: str) -> list[str]:
    return text.splitlines()


# --------------------------------------------------------------------- 解析


def test_parse_matches_parse_tasks_and_render_is_lossless() -> None:
    tasks = parse(TASK_MD)
    canonical = parse_tasks(TASK_MD)
    assert [t.uid for t in tasks] == [t["task_uid"] for t in canonical]
    assert [t.title for t in tasks] == [t["title"] for t in canonical]
    assert [t.section for t in tasks] == [t["design_section"] for t in canonical]
    assert [list(t.deps) for t in tasks] == [t["deps"] for t in canonical]
    assert [list(t.acceptance) for t in tasks] == [t["test_cases"] for t in canonical]
    assert [t.checkbox for t in tasks] == [" "] * 3
    # 不传参的 render 必须逐字节等于原行（切片没丢东西）
    original = _lines(TASK_MD)
    assert [t.render() for t in tasks] == [original[t.line_no] for t in tasks]


# --------------------------------------------------------------------- AddTask


def test_add_task_appends_at_end_and_round_trips() -> None:
    out = AddTask(3, "5 联调", "4", ["TC-04"]).apply(TASK_MD)
    added = parse(out)[3]
    assert added.uid == "T4"
    assert added.title == "5 联调"
    assert added.section == "4"
    assert added.acceptance == ("TC-04",)
    assert added.checkbox == " "
    # 新行紧跟在最后一条任务后面，而不是掉到 "## 备注" 之后
    body = _lines(out)
    assert body[5].startswith("- [ ] 5 联调 <!-- id: T4; deps: ; design-section: 4;")
    assert body[6] == ""
    assert body[7] == "## 备注"


def test_add_task_inserts_at_index_and_shifts_following() -> None:
    out = AddTask(1, "2.5 过渡", "2", []).apply(TASK_MD)
    assert [t.uid for t in parse(out)] == ["T1", "T4", "T2", "T3"]
    assert _lines(out)[2] == _lines(TASK_MD)[2]  # 第一条任务行没被动
    assert out.endswith("旁路仍在跑，写完再接线。\n")


def test_add_task_rejects_out_of_range() -> None:
    with pytest.raises(DocPatchError) as exc:
        AddTask(4, "多出来的", "1", []).validate(TASK_MD)
    assert _reason(exc) == "index_out_of_range"


def test_add_task_rejects_empty_title() -> None:
    with pytest.raises(DocPatchError) as exc:
        AddTask(0, "   ", "1", []).validate(TASK_MD)
    assert _reason(exc) == "empty_title"


# ------------------------------------------------------------------ DeleteTask


def test_delete_task_removes_exactly_one_line() -> None:
    original = TASK_MD.splitlines(keepends=True)
    out = DeleteTask(2).apply(TASK_MD)  # T3 是叶子任务
    assert out == "".join(original[:4] + original[5:])
    assert [t.uid for t in parse(out)] == ["T1", "T2"]


def test_delete_task_rejects_task_with_dependents() -> None:
    with pytest.raises(DocPatchError) as exc:
        DeleteTask(0).validate(TASK_MD)  # T2 依赖 T1
    assert _reason(exc) == "task_has_dependents"


def test_delete_task_rejects_out_of_range() -> None:
    with pytest.raises(DocPatchError) as exc:
        DeleteTask(3).validate(TASK_MD)
    assert _reason(exc) == "index_out_of_range"


# ------------------------------------------------------------------ RenameTask


def test_rename_task_keeps_ordinal_prefix() -> None:
    out = RenameTask(0, "接口实现（重写）").apply(TASK_MD)
    assert parse(out)[0].title == "2 接口实现（重写）"
    new_lines, old_lines = _lines(out), _lines(TASK_MD)
    assert len(new_lines) == len(old_lines)
    assert new_lines[:2] == old_lines[:2]
    assert new_lines[3:] == old_lines[3:]  # 只动第 3 行


def test_rename_task_keeps_checkbox_and_deps() -> None:
    checked = TASK_MD.replace("- [ ] 3 数据层", "- [x] 3 数据层")
    out = RenameTask(1, "存储层").apply(checked)
    task = parse(out)[1]
    assert task.title == "3 存储层"
    assert task.checkbox == "x"
    assert task.deps == ("T1",)


def test_rename_task_rejects_empty_title() -> None:
    with pytest.raises(DocPatchError) as exc:
        RenameTask(0, "").validate(TASK_MD)
    assert _reason(exc) == "empty_title"


# --------------------------------------------------------------- SetAcceptance


def test_set_acceptance_replaces_all_items() -> None:
    out = SetAcceptance(0, ["TC-09", "TC-10"]).apply(TASK_MD)
    assert parse(out)[0].acceptance == ("TC-09", "TC-10")
    assert "test-cases: TC-09, TC-10; assignee: dev -->" in out
    assert parse(out)[0].deps == ()  # 只改验收条，依赖不动


def test_set_acceptance_empty_list_clears_value() -> None:
    out = SetAcceptance(0, []).apply(TASK_MD)
    assert parse(out)[0].acceptance == ()
    assert "test-cases: ;" in out


def test_set_acceptance_rejects_comma_in_item() -> None:
    with pytest.raises(DocPatchError) as exc:
        SetAcceptance(0, ["TC-01,TC-02"]).validate(TASK_MD)
    assert _reason(exc) == "acceptance_reserved"


# ---------------------------------------------------------------------- AddDep


def test_add_dep_appends_uid() -> None:
    out = AddDep(2, 1).apply(TASK_MD)
    assert parse(out)[2].deps == ("T2",)
    assert parse(out)[1].deps == ("T1",)  # 被依赖的那条没变


def test_add_dep_rejects_duplicate() -> None:
    with pytest.raises(DocPatchError) as exc:
        AddDep(1, 0).validate(TASK_MD)  # T2 已经依赖 T1
    assert _reason(exc) == "duplicate_dependency"


def test_add_dep_rejects_self_dependency() -> None:
    with pytest.raises(DocPatchError) as exc:
        AddDep(0, 0).validate(TASK_MD)
    assert _reason(exc) == "self_dependency"


def test_add_dep_rejects_cycle() -> None:
    with pytest.raises(DocPatchError) as exc:
        AddDep(0, 1).validate(TASK_MD)  # T2 依赖 T1，再加 T1 -> T2 就成环
    assert _reason(exc) == "dependency_cycle"


def test_add_dep_rejects_bad_dep_index() -> None:
    with pytest.raises(DocPatchError) as exc:
        AddDep(0, 3).validate(TASK_MD)
    assert _reason(exc) == "index_out_of_range"


# ------------------------------------------------------------------- RemoveDep


def test_remove_dep_drops_only_that_uid() -> None:
    out = RemoveDep(1, 0).apply(TASK_MD)
    assert parse(out)[1].deps == ()
    assert "deps: ;" in _lines(out)[3]


def test_remove_dep_rejects_missing_dependency() -> None:
    with pytest.raises(DocPatchError) as exc:
        RemoveDep(0, 1).validate(TASK_MD)  # T1 本来没有依赖
    assert _reason(exc) == "dependency_not_found"


# -------------------------------------------------------------------- MoveTask


def test_move_task_reorders_tasks() -> None:
    out = MoveTask(0, 2).apply(TASK_MD)
    assert [t.uid for t in parse(out)] == ["T2", "T3", "T1"]
    assert len(_lines(out)) == len(_lines(TASK_MD))


def test_move_task_rejects_self_position() -> None:
    with pytest.raises(DocPatchError) as exc:
        MoveTask(1, 1).validate(TASK_MD)
    assert _reason(exc) == "noop_move"


def test_move_task_rejects_out_of_range() -> None:
    with pytest.raises(DocPatchError) as exc:
        MoveTask(0, 3).validate(TASK_MD)
    assert _reason(exc) == "index_out_of_range"


# ------------------------------------------------------- apply_all + 反向撤销


def test_apply_all_then_undo_restores_every_byte() -> None:
    ops = [
        AddTask(1, "2.5 过渡", "2", ["TC-05"]),
        RenameTask(2, "存储层"),
        SetAcceptance(0, ["TC-11", "TC-12"]),
        AddDep(3, 1),
        RemoveDep(2, 0),
        MoveTask(3, 0),
        DeleteTask(3),
    ]
    out, inverses = apply_all(TASK_MD, ops)
    assert len(inverses) == len(ops)
    assert out != TASK_MD
    assert [t.uid for t in parse(out)] == ["T3", "T1", "T4"]
    # 逐步 undo：逆操作按应用顺序给出，撤销时反着来
    for op in reversed(inverses):
        op.validate(out)
        out = op.apply(out)
    assert out == TASK_MD


def test_apply_all_reports_reason_and_keeps_input_untouched() -> None:
    with pytest.raises(DocPatchError) as exc:
        apply_all(TASK_MD, [RenameTask(0, "改个名"), DeleteTask(0)])
    assert _reason(exc) == "task_has_dependents"
    assert TASK_MD.endswith("旁路仍在跑，写完再接线。\n")


# ------------------------------------------------------------ 换行与末尾换行


def test_crlf_round_trip_keeps_crlf() -> None:
    crlf = TASK_MD.replace("\n", "\r\n")
    out = AddTask(3, "5 联调", "4", ["TC-04"]).apply(crlf)
    assert "\n" not in out.replace("\r\n", "")
    assert out.endswith("旁路仍在跑，写完再接线。\r\n")
    assert parse(out)[3].uid == "T4"
    renamed = RenameTask(0, "接口实现").apply(crlf)
    assert renamed.count("\r\n") == crlf.count("\r\n")
    assert "\n" not in renamed.replace("\r\n", "")


def test_lf_and_missing_trailing_newline_survive() -> None:
    out = AddTask(3, "5 联调", "4", []).apply(TASK_MD)
    assert "\r" not in out
    assert out.endswith("\n")
    stripped = TASK_MD.rstrip("\n")
    no_tail = AddTask(3, "5 联调", "4", []).apply(stripped)
    assert not no_tail.endswith("\n")
    assert _lines(no_tail)[-1] == "旁路仍在跑，写完再接线。"


# ------------------------------------------------------------------- segments


def test_segments_only_changed_section_body_hash_moves() -> None:
    before = {seg.key: seg.body_hash for seg in segments(TASK_MD)}
    assert sorted(before) == ["2", "3"]
    after = {seg.key: seg.body_hash for seg in segments(RenameTask(1, "存储层").apply(TASK_MD))}
    assert after["3"] != before["3"]
    assert after["2"] == before["2"]


def test_segments_deps_and_inputs_hash_ignore_same_section_edges() -> None:
    by_key = {seg.key: seg for seg in segments(TASK_MD)}
    assert by_key["3"].deps == ("2",)  # T2（段 3）依赖 T1（段 2）
    assert by_key["2"].deps == ()
    assert by_key["3"].inputs_hash == content_hash("2")
    assert by_key["2"].inputs_hash == content_hash("")
    same_section = TASK_MD.replace("id: T1; deps: ;", "id: T1; deps: T3;")  # 段内依赖
    assert {seg.key: seg for seg in segments(same_section)}["2"].deps == ()


# --------------------------------------------------------------- FileDocStore


def _make_store(
    tmp_path, monkeypatch, run_id: str = "run-1"
) -> tuple[FileDocStore, "object"]:
    root = tmp_path / "runs"
    (root / run_id).mkdir(parents=True)
    monkeypatch.setattr(storage, "run_dir", lambda rid, root=root: root / rid)
    return FileDocStore(), root / run_id


def test_file_store_write_then_read_round_trip(tmp_path, monkeypatch) -> None:
    store, run_root = _make_store(tmp_path, monkeypatch)
    digest = store.write("run-1", TASK_MD)
    assert digest == content_hash(TASK_MD)
    assert store.read("run-1") == TASK_MD
    assert store.current_hash("run-1") == digest
    written = run_root / "artifacts" / "task.md"
    assert written.read_text(encoding="utf-8") == TASK_MD


def test_file_store_write_keeps_crlf_bytes(tmp_path, monkeypatch) -> None:
    store, run_root = _make_store(tmp_path, monkeypatch)
    crlf = TASK_MD.replace("\n", "\r\n")
    store.write("run-1", crlf)
    assert store.read("run-1") == crlf
    assert b"\r\n" in (run_root / "artifacts" / "task.md").read_bytes()


def test_file_store_patch_writes_and_undo_restores(tmp_path, monkeypatch) -> None:
    store, _ = _make_store(tmp_path, monkeypatch)
    digest = store.write("run-1", TASK_MD)
    result = store.patch("run-1", [RenameTask(0, "接口实现")], expected_hash=digest)
    assert result.applied == 1
    assert len(result.inverses) == 1
    assert result.content_hash == content_hash(result.text)
    assert store.read("run-1") == result.text
    assert parse(result.text)[0].title == "2 接口实现"
    store.patch("run-1", result.inverses, expected_hash=result.content_hash)
    assert store.read("run-1") == TASK_MD


def test_file_store_rejects_stale_hash_and_keeps_file(tmp_path, monkeypatch) -> None:
    store, _ = _make_store(tmp_path, monkeypatch)
    store.write("run-1", TASK_MD)
    with pytest.raises(DocConflictError) as exc:
        store.patch("run-1", [RenameTask(0, "接口实现")], expected_hash="0" * 16)
    assert "已被改动" in str(exc.value)
    assert store.read("run-1") == TASK_MD


def test_file_store_reports_missing_run_dir(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(storage, "run_dir", lambda rid: tmp_path / "nope" / rid)
    with pytest.raises(DocStoreError) as exc:
        FileDocStore().read("run-9")
    assert "运行目录不存在" in str(exc.value)
    assert not (tmp_path / "nope" / "run-9").exists()  # 不顺手建目录


def test_file_store_reports_missing_task_file(tmp_path, monkeypatch) -> None:
    store, _ = _make_store(tmp_path, monkeypatch)
    with pytest.raises(DocStoreError) as exc:
        store.read("run-1")
    assert "还没有 task.md" in str(exc.value)


def test_file_store_invalid_op_leaves_file_untouched(tmp_path, monkeypatch) -> None:
    store, _ = _make_store(tmp_path, monkeypatch)
    digest = store.write("run-1", TASK_MD)
    with pytest.raises(DocPatchError):
        store.patch("run-1", [DeleteTask(0), AddTask(9, "多出来的", "1", [])])
    assert store.current_hash("run-1") == digest
    assert doc_store.parse(store.read("run-1")) != []
