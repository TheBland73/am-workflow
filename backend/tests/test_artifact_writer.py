"""产物的唯一写者（P0-2 S2）：sha256、原子性、台账、校验。

这里不测「谁调用了它」（S3/S4 的事），只测 `docs/adr/0008-产物唯一写入口.md` 判据 3–5
能落到单测的部分：

- 写 → 索引 → 校验 → 篡改四连成立；
- `os.replace` 失败时目标文件保持原状、不留临时文件；
- 台账能回答「谁写的、什么时候、多大、什么 hash」；
- 内容没变时不重复落盘（不刷 mtime、不累加 `writes`）。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.artifacts import writer
from app.db.base import session_scope
from app.db.models import FileWrite
from app.main import app


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    """带 lifespan 的客户端：`file_writes` 表在 startup 的 `init_db()` 里建出来。"""
    with TestClient(app) as opened:
        yield opened


def ledger(target: Path) -> FileWrite | None:
    rel = writer._rel(writer._absolute(target))
    with session_scope() as s:
        return s.query(FileWrite).filter(FileWrite.path == rel).first()


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_put_text_records_sha256_size_and_writer(tmp_path: Path, client: TestClient) -> None:
    target = tmp_path / "runs" / "r1" / "artifacts" / "idea.v1.md"
    blob = writer.put_text(target, "第一版想法\n")

    assert blob.written is True
    assert blob.sha256 == sha("第一版想法\n")
    assert blob.size == len("第一版想法\n".encode())
    assert target.read_text(encoding="utf-8") == "第一版想法\n"

    row = ledger(target)
    assert row is not None
    assert row.sha256 == blob.sha256
    assert row.size == blob.size
    assert row.writes == 1
    assert row.reason == writer.STATUS_OK
    # 台账要能回答「谁写的」：默认取调用方模块名
    assert (row.written_by or "").endswith("test_artifact_writer")


def test_same_content_is_not_written_twice(tmp_path: Path, client: TestClient) -> None:
    target = tmp_path / "freeze.json"
    writer.put_text(target, "同样的内容")
    first_mtime = target.stat().st_mtime_ns

    again = writer.put_text(target, "同样的内容")

    assert again.written is False
    assert target.stat().st_mtime_ns == first_mtime
    row = ledger(target)
    assert row is not None
    assert row.writes == 1  # 没落盘就不记一次写


def test_changed_content_bumps_writes_and_sha(tmp_path: Path, client: TestClient) -> None:
    target = tmp_path / "manifest.jsonl"
    writer.put_text(target, "a\n")
    writer.put_text(target, "a\nb\n")

    row = ledger(target)
    assert row is not None
    assert row.writes == 2
    assert row.sha256 == sha("a\nb\n")
    assert target.read_text(encoding="utf-8") == "a\nb\n"


def test_put_json_is_valid_utf8_json_with_two_space_indent(
    tmp_path: Path, client: TestClient
) -> None:
    target = tmp_path / "delivery_manifest.json"
    writer.put_json(target, {"名称": "交付", "items": [1, 2]})

    body = target.read_text(encoding="utf-8")
    assert json.loads(body) == {"名称": "交付", "items": [1, 2]}
    assert '"名称": "交付"' in body  # ensure_ascii=False
    assert '\n  "items"' in body  # 两空格缩进


def test_put_bytes_keeps_binary(tmp_path: Path, client: TestClient) -> None:
    target = tmp_path / "dist" / "release.zip"
    payload = bytes(range(256))
    blob = writer.put_bytes(target, payload)

    assert target.read_bytes() == payload
    assert blob.sha256 == hashlib.sha256(payload).hexdigest()


def test_newlines_are_not_translated(tmp_path: Path, client: TestClient) -> None:
    target = tmp_path / "task.md"
    writer.put_text(target, "a\r\nb\n")

    assert target.read_bytes() == b"a\r\nb\n"


def test_replace_failure_leaves_target_untouched(
    tmp_path: Path, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "acceptance_map.json"
    writer.put_text(target, "旧内容")

    def boom(*_args: object, **_kwargs: object) -> None:
        raise OSError(28, "模拟 rename 失败")

    monkeypatch.setattr(writer.os, "replace", boom)
    with pytest.raises(writer.WriteError):
        writer.put_text(target, "新内容")

    assert target.read_text(encoding="utf-8") == "旧内容"
    assert list(tmp_path.glob(f".{target.name}.*.tmp")) == []  # 临时文件被清掉


def test_missing_parent_without_mkdir_raises(tmp_path: Path, client: TestClient) -> None:
    with pytest.raises(writer.WriteError):
        writer.put_text(tmp_path / "no" / "such" / "dir" / "x.md", "x", mkdir=False)


def test_verify_reports_ok_drifted_and_missing(tmp_path: Path, client: TestClient) -> None:
    target = tmp_path / "RELEASE.md"
    blob = writer.put_text(target, "发布说明")
    assert writer.verify(target) == (writer.STATUS_OK, blob.sha256)

    target.write_text("被人改过", encoding="utf-8")  # 绕过写者：模拟外部改动
    status, actual = writer.verify(target)
    assert status == writer.STATUS_DRIFTED
    assert actual == sha("被人改过")
    row = ledger(target)
    assert row is not None
    assert row.reason == writer.STATUS_DRIFTED

    target.unlink()
    assert writer.verify(target)[0] == writer.STATUS_MISSING


def test_verify_untracked_file(tmp_path: Path, client: TestClient) -> None:
    target = tmp_path / "never-written.md"
    target.write_text("手写的", encoding="utf-8")

    assert writer.verify(target)[0] == writer.STATUS_UNTRACKED


def test_relative_path_resolves_against_base_dir(tmp_path: Path, client: TestClient) -> None:
    from app.config import settings

    rel = "runs/_writer_probe/probe.txt"
    blob = writer.put_text(rel, "probe")
    try:
        assert blob.path == settings.base_dir / rel
        assert blob.rel == rel
        assert (settings.base_dir / rel).read_text(encoding="utf-8") == "probe"
    finally:
        (settings.base_dir / rel).unlink()
