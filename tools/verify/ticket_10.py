#!/usr/bin/env python3
"""#10 验收：封存时序 / changelog 坏行 / doc_status / task.md 解析。

原 bash 对照：tools/verify/ticket_10.bash.bak
运行：uv run python tools/verify/ticket_10.py
未实现时应以 AssertionError 失败；本脚本不做 try/except 吞错。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
UV = shutil.which("uv")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def run_se(idea: str) -> str:
    """跑一次真实 `uv run se run --idea <idea>`，返回 run-id。"""
    assert UV is not None, "找不到 uv 可执行文件，无法跑 se run"
    # 断言：uv 在 PATH 上；依据：acceptance 1 的“执行第一段命令”
    proc = subprocess.run(
        [UV, "run", "se", "run", "--idea", idea],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, (
        f"se run 退出码 {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    # 断言：se run 正常退出；依据：acceptance 1 / 4
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    assert lines, f"se run 没有输出 run-id\nSTDERR:\n{proc.stderr}"
    # 断言：stdout 至少有一行 run-id；依据：acceptance 1 / 4
    return lines[-1]


def read_events(run_dir: Path) -> list[dict]:
    text = (run_dir / "events.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def main() -> int:
    rid = run_se("第二批 #10 验收")
    run_dir = REPO / "runs" / rid
    events = read_events(run_dir)
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    graph = json.loads((run_dir / "graph.json").read_text(encoding="utf-8"))

    completed = [event for event in events if event["event"] == "run_completed"]
    assert completed, f"events.jsonl 里没有 run_completed：{[e['event'] for e in events]}"
    # 断言：run_completed 事件存在；依据：acceptance 1
    assert events[-1]["event"] == "run_completed", (
        f"run_completed 不是最后一行，最后一行是 {events[-1]['event']}"
    )
    # 断言：run_completed 是 events.jsonl 最后一行；依据：acceptance 1
    assert completed[-1]["sealed"] is True, f"run_completed.sealed={completed[-1].get('sealed')!r}"
    # 断言：run_completed 声明 sealed=True；依据：acceptance 1
    sealed_at = completed[-1].get("sealed_at")
    assert sealed_at is not None, "run_completed 缺少 sealed_at：说明事件仍在 _seal 之前落盘"
    # 断言：run_completed 带 sealed_at；依据：acceptance 1
    assert sealed_at == manifest.get("sealed_at"), (
        f"run_completed.sealed_at={sealed_at!r} 与 manifest.sealed_at={manifest.get('sealed_at')!r} 不一致"
    )
    # 断言：事件里的 sealed_at 等于 manifest.sealed_at；依据：acceptance 1

    task = next((item for item in graph["tasks"] if item["id"] == "T1.1"), None)
    assert task is not None, f"graph.json.tasks 里没有 T1.1：{[t['id'] for t in graph['tasks']]}"
    # 断言：task.md 解析出的 T1.1 已封存进 graph.json；依据：acceptance 2
    assert task["allowed_files"] == ["src/app.py"], f"allowed_files={task.get('allowed_files')!r}"
    # 断言：allowed-files 原样解析；依据：acceptance 2
    assert task["anchors"] == {"design_section": "1", "test_cases": ["TC-01"]}, (
        f"anchors={task.get('anchors')!r}"
    )
    # 断言：design-section / test-cases 锚点原样解析；依据：acceptance 2
    assert task["retry_limit"] == 3, f"retry_limit={task.get('retry_limit')!r}"
    # 断言：retry-limit 原样解析；依据：acceptance 2
    assert graph.get("task_graph_sealed_at"), "graph.json 缺 task_graph_sealed_at"
    # 断言：任务区已封存；依据：acceptance 2

    artifacts = [
        path for path in sorted((run_dir / "artifacts").glob("*.md")) if path.name != "CHANGELOG.md"
    ]
    assert artifacts, "artifacts/ 下没有 Markdown 产物"
    # 断言：至少有一份 Markdown 产物；依据：acceptance 3
    statuses: list[str] = []
    for path in artifacts:
        match = re.search(r"^doc_status: (\w+)$", path.read_text(encoding="utf-8"), re.M)
        assert match is not None, f"{path.name} 缺 doc_status 行"
        # 断言：每份产物都有 doc_status；依据：acceptance 3
        statuses.append(match.group(1))
    assert all(status == "frozen" for status in statuses), f"doc_status={statuses!r}"
    # 断言：所有产物最终 doc_status=frozen；依据：acceptance 3

    changes = [event for event in events if event["event"] == "doc_status_changed"]
    assert any(
        event.get("from") == "draft" and event.get("to") == "approved" for event in changes
    ), f"缺 draft→approved 的 doc_status_changed：{changes!r}"
    # 断言：存在 draft→approved 推进事件；依据：acceptance 3
    assert any(
        event.get("from") == "approved" and event.get("to") == "frozen" for event in changes
    ), f"缺 approved→frozen 的 doc_status_changed：{changes!r}"
    # 断言：存在 approved→frozen 推进事件；依据：acceptance 3

    versions: dict[str, str] = {}
    for path in artifacts:
        match = re.search(r"^version: ([0-9a-f]{8})$", path.read_text(encoding="utf-8"), re.M)
        assert match is not None, f"{path.name} 缺 8 位 version"
        # 断言：每份产物都有 8 位十六进制 version；依据：acceptance 3
        versions[path.stem] = match.group(1)
    for path in artifacts:
        match = re.search(r"^depends_on: \[(.*)\]$", path.read_text(encoding="utf-8"), re.M)
        assert match is not None, f"{path.name} 缺 depends_on"
        # 断言：每份产物都有 depends_on；依据：acceptance 3
        refs = [ref.strip() for ref in match.group(1).split(",") if ref.strip()]
        for ref in refs:
            name, _, version = ref.partition("@")
            assert name in versions, f"{path.name} 引用未知产物 {name}"
            # 断言：depends_on 指向已存在的产物；依据：acceptance 3
            assert versions[name] == version, (
                f"{path.name} 引用 {ref}，但 {name} 当前 version={versions[name]}"
            )
            # 断言：depends_on 的版本等于目标产物当前版本；依据：acceptance 3

    rid2 = run_se("第二批 #10 changelog")
    run_dir2 = REPO / "runs" / rid2
    ndjson = run_dir2 / "artifacts" / "changelog.ndjson"
    valid = [
        {
            "task_id": "T1.1",
            "commit": "abc1234",
            "files_modified": [{"path": "src/app.py", "change": "created"}],
        },
        {
            "task_id": "T1.2",
            "commit": "def5678",
            "files_modified": [{"path": "src/other.py", "change": "modified"}],
        },
    ]
    ndjson.write_text(
        json.dumps(valid[0]) + "\n{not json\n" + json.dumps(valid[1]) + "\n",
        encoding="utf-8",
    )
    from se.changelog import ChangelogWriter

    writer = ChangelogWriter(run_dir2)
    try:
        out = writer.write(rid2)
    except Exception as exc:  # noqa: BLE001 - 这里要证明“坏行不中断”，任何异常都算失败
        assert False, f"ChangelogWriter.write 仍被坏行中断：{type(exc).__name__}: {exc}"
        # 断言：坏行不抛异常；依据：acceptance 4
    skipped = getattr(writer, "skipped_lines", None)
    assert skipped == 1, f"writer.skipped_lines={skipped!r}，期望 1"
    # 断言：坏行被跳过且只计 1 行；依据：acceptance 4
    text = out.read_text(encoding="utf-8")
    assert "src/app.py" in text and "src/other.py" in text, text
    # 断言：CHANGELOG.md 仍包含坏行前后的两条合法条目；依据：acceptance 4

    catalog = subprocess.run(
        [
            UV,
            "run",
            "pytest",
            "-q",
            "tests/unit/test_run_smoke.py",
            "tests/e2e/test_run_full_flow.py",
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert catalog.returncode == 0, (
        f"pytest 退出码 {catalog.returncode}\nSTDOUT:\n{catalog.stdout}\nSTDERR:\n{catalog.stderr}"
    )
    # 断言：既有 run 测试通过；依据：acceptance 5

    print("OK", rid)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
