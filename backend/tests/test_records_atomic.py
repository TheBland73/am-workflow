"""records 落盘：并发写同一路径不能因共享临时名互相踩，瞬时权限拒绝要能重试。

回归背景：Windows 上 ``emit`` 线程与线程池里的记录导出会同时重算同一条 run。
旧的 ``_atomic_write`` 用固定 ``<file>.tmp``，一方 ``os.replace`` 会撞上另一方正在写的
文件，抛 ``PermissionError: [WinError 5/32]``，最终被 ``mirror_records`` 吞成一条告警。
"""
from __future__ import annotations

import threading
from pathlib import Path

from app import records


def _tmp_leftovers(directory: Path) -> list[Path]:
    return [path for path in directory.iterdir() if path.name.endswith(".tmp")]


def test_atomic_write_concurrent_threads_share_target(tmp_path):
    """四个写者反复写同一个目标：不抛异常、不留临时文件、内容完整。"""
    target = tmp_path / ".index.json"
    errors: list[BaseException] = []

    def worker(index: int) -> None:
        for step in range(40):
            try:
                records._atomic_write(target, f"writer-{index}-{step}")
            except BaseException as exc:  # 收集线程内异常，回主线程断言
                errors.append(exc)

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert target.read_text(encoding="utf-8").startswith("writer-")
    assert _tmp_leftovers(tmp_path) == []


def test_atomic_write_retries_transient_permission_error(tmp_path, monkeypatch):
    """目标被短暂占住（Windows 上读句柄/扫描器）时重试，最终写成功。"""
    target = tmp_path / "gates.json"
    real_replace = records.os.replace
    blocked = {"count": 0}

    def flaky_replace(src, dst):
        if Path(dst) == target and blocked["count"] < 2:
            blocked["count"] += 1
            raise PermissionError(5, "拒绝访问", str(src), None, str(dst))
        return real_replace(src, dst)

    monkeypatch.setattr(records.os, "replace", flaky_replace)
    size = records._atomic_write(target, "payload")

    assert blocked["count"] == 2
    assert size == len(b"payload")
    assert target.read_text(encoding="utf-8") == "payload"
    assert _tmp_leftovers(tmp_path) == []


def test_atomic_write_gives_up_after_retry_budget(tmp_path, monkeypatch):
    """持续权限拒绝不能无限重试：预算用尽就抛出，且临时文件被清理。"""
    target = tmp_path / "gates.json"
    calls = {"count": 0}

    def always_denied(src, dst):
        calls["count"] += 1
        raise PermissionError(5, "拒绝访问", str(src), None, str(dst))

    monkeypatch.setattr(records.os, "replace", always_denied)
    try:
        records._atomic_write(target, "payload")
    except PermissionError:
        pass
    else:  # pragma: no cover - 失败路径必须抛出
        raise AssertionError("持续 PermissionError 时应当抛出")

    assert calls["count"] == records._REPLACE_ATTEMPTS
    assert not target.exists()
    assert _tmp_leftovers(tmp_path) == []
