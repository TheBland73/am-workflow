"""组会记录落盘：把发言、门账本、索引写进 `<根>/<run_id>/records/`。

设计取舍：
- 真相仍在数据库里，文件是**派生物**：每条发言 / 每次门决定之后整体重算一遍，
  内容没变就不写盘（用 sha1 比对），所以既不会漏、也不会重复追加。
- 用户随时可以点「导出记录」强制重算，或直接翻这些文件。
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

from app import storage
from app.db.base import session_scope
from app.db.models import (
    Artifact,
    DecisionPoint,
    Gate,
    Meeting,
    MeetingParticipant,
    MeetingTurn,
    Run,
)

_KIND_LABEL = {
    "agenda": "议程", "brief": "交代背景", "position": "立场", "stance": "表态",
    "exchange": "回应", "restance": "修订立场", "proposal": "草案", "revise": "修订",
    "review": "评审", "verdict": "结论", "summary": "总结", "report": "汇报",
    "facilitator_note": "主持提示", "system": "系统", "note": "备注",
    "user_intervention": "我插话", "intervention_ack": "主持人回应", "decision": "裁决",
}

_GATE_STATUS = {"open": "等你处理", "approved": "已通过", "rejected": "已驳回",
                "expired": "已过期", "cancelled": "已取消"}


def _stamp(value: datetime | None) -> str:
    if not value:
        return ""
    try:
        return value.astimezone().strftime("%m-%d %H:%M")
    except (ValueError, OSError):
        return value.strftime("%m-%d %H:%M")


#: `os.replace` 在 Windows 上遇到目标正被别的线程/进程读、或杀毒软件正扫临时文件时
#: 会抛 PermissionError（WinError 5/32）。重试只针对这一种瞬时状态，最终仍失败则抛出。
_REPLACE_ATTEMPTS = 5
_REPLACE_BACKOFF_S = 0.02


def _atomic_write(path: Path, text: str) -> int:
    """临时文件 + ``os.replace``；临时名每次唯一，避免并发写者互相踩。

    并发来源：``emit`` → ``mirror_records`` 在事件循环线程，而记录导出接口
    ``export_records`` 是同步端点、跑在 FastAPI 线程池里；两者会同时重算同一条 run。
    共享一个 ``.tmp`` 会让一方的 ``os.replace`` 撞上另一方正在写的文件（WinError 5/32）。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        last_error: PermissionError | None = None
        for attempt in range(_REPLACE_ATTEMPTS):
            try:
                os.replace(tmp_name, path)
                break
            except PermissionError as exc:  # 目标被读句柄/扫描器短暂占住
                last_error = exc
                time.sleep(_REPLACE_BACKOFF_S * (attempt + 1))
        else:
            assert last_error is not None
            raise last_error
        return len(text.encode("utf-8"))
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)


def _digest(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


# 同一 run 的记录重算串行化：事件循环线程（emit → mirror_records）与线程池里的
# 导出接口会同时进来，并发读/写 `.index.json` 既会撞 Windows 文件共享，也会互相覆盖索引。
_sync_locks: dict[str, threading.Lock] = {}
_sync_locks_guard = threading.Lock()


def _sync_lock(run_id: str) -> threading.Lock:
    with _sync_locks_guard:
        lock = _sync_locks.get(run_id)
        if lock is None:
            lock = threading.Lock()
            _sync_locks[run_id] = lock
        return lock


def _load_index(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_if_changed(path: Path, text: str, index: dict) -> int:
    key = path.name
    digest = _digest(text)
    if index.get(key) == digest and path.exists():
        return 0
    size = _atomic_write(path, text)
    index[key] = digest
    return size


# ---------------- 三个文件的内容 ----------------

def _meeting_md(s, meeting: Meeting) -> str:
    people = (
        s.query(MeetingParticipant)
        .filter(MeetingParticipant.meeting_id == meeting.id)
        .order_by(MeetingParticipant.position.asc())
        .all()
    )
    turns = (
        s.query(MeetingTurn)
        .filter(MeetingTurn.meeting_id == meeting.id)
        .order_by(MeetingTurn.seq.asc())
        .all()
    )
    points = (
        s.query(DecisionPoint)
        .filter(DecisionPoint.meeting_id == meeting.id)
        .order_by(DecisionPoint.index.asc())
        .all()
    )
    lines = [f"# 组会记录 · 第 {meeting.id} 场（{meeting.protocol}）", ""]
    lines.append(f"- 运行：`{meeting.run_id}`")
    lines.append(f"- 状态：{meeting.status} / 阶段 {meeting.phase or '-'} / 第 {meeting.round} 轮")
    if meeting.created_at:
        lines.append(f"- 开始：{_stamp(meeting.created_at)}")
    if meeting.finished_at:
        lines.append(f"- 结束：{_stamp(meeting.finished_at)}")
    lines.append(f"- 发言：{len(turns)} 条")
    lines.append("")
    if people:
        lines.append("## 参会人")
        lines.append("")
        lines.append("| 席位 | 姓名 | 角色 |")
        lines.append("| --- | --- | --- |")
        for p in people:
            lines.append(f"| {p.mode or '-'} | {p.display_name} | {p.role_key or '-'} |")
        lines.append("")
    if points:
        lines.append("## 决策点")
        lines.append("")
        lines.append("| 编号 | 议题 | 状态 | 结论 |")
        lines.append("| --- | --- | --- | --- |")
        for dp in points:
            conclusion = (dp.conclusion or "").replace("\n", " ")[:160]
            lines.append(f"| {dp.index} | {dp.title or dp.question[:60]} | {dp.status} | {conclusion or '-'} |")
        lines.append("")
    lines.append("## 发言")
    lines.append("")
    for turn in turns:
        label = _KIND_LABEL.get(turn.kind, turn.kind or "发言")
        head = [f"### #{turn.seq} {turn.speaker_name or '系统'}", label]
        if turn.round:
            head.append(f"第 {turn.round} 轮")
        if turn.phase:
            head.append(turn.phase)
        stamp = _stamp(turn.created_at)
        if stamp:
            head.append(stamp)
        tokens = (turn.tokens_in or 0) + (turn.tokens_out or 0)
        if tokens:
            head.append(f"{tokens} tokens")
        lines.append(" · ".join(head))
        lines.append("")
        body = (turn.content or "").strip()
        lines.append(body if body else "_（这条没有正文）_")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _meeting_jsonl(s, meeting: Meeting) -> str:
    turns = (
        s.query(MeetingTurn)
        .filter(MeetingTurn.meeting_id == meeting.id)
        .order_by(MeetingTurn.seq.asc())
        .all()
    )
    rows = []
    for turn in turns:
        rows.append(json.dumps({
            "seq": turn.seq, "round": turn.round, "phase": turn.phase,
            "kind": turn.kind, "speaker": turn.speaker_name, "speaker_id": turn.speaker_id,
            "content": turn.content, "reply_to": turn.reply_to,
            "tokens_in": turn.tokens_in, "tokens_out": turn.tokens_out,
            "cached_tokens": turn.cached_tokens,
            "created_at": turn.created_at.isoformat() if turn.created_at else None,
        }, ensure_ascii=False))
    return "\n".join(rows) + ("\n" if rows else "")


def _gates_md(s, run_id: str) -> str:
    gates = s.query(Gate).filter(Gate.run_id == run_id).order_by(Gate.id.asc()).all()
    lines = [f"# 确认点账本 · `{run_id}`", "", f"共 {len(gates)} 条", ""]
    if gates:
        lines.append("| # | 节点 | 类型 | 标题 | 状态 | 处理人 | 说明 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for gate in gates:
            payload = gate.payload_json or {}
            title = str(payload.get("title") or payload.get("section") or gate.kind or "确认点")
            title = title.replace("|", "/").replace("\n", " ")[:60]
            feedback = (gate.feedback or "").replace("|", "/").replace("\n", " ")[:80]
            lines.append(
                f"| {gate.id} | {gate.node_id} | {gate.kind or '-'} | {title} | "
                f"{_GATE_STATUS.get(gate.status, gate.status)} | {gate.decided_by or '-'} | {feedback or '-'} |"
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _gates_json(s, run_id: str) -> str:
    gates = s.query(Gate).filter(Gate.run_id == run_id).order_by(Gate.id.asc()).all()
    rows = [{
        "id": g.id, "node_id": g.node_id, "kind": g.kind, "status": g.status,
        "payload": g.payload_json or {}, "feedback": g.feedback,
        "decided_by": g.decided_by,
        "created_at": g.created_at.isoformat() if g.created_at else None,
        "decided_at": g.decided_at.isoformat() if g.decided_at else None,
    } for g in gates]
    return json.dumps(rows, ensure_ascii=False, indent=2) + "\n"


def _readme_md(s, run: Run) -> str:
    meetings = s.query(Meeting).filter(Meeting.run_id == run.id).order_by(Meeting.id.asc()).all()
    artifacts = s.query(Artifact).filter(Artifact.run_id == run.id).order_by(Artifact.id.asc()).all()
    gates = s.query(Gate).filter(Gate.run_id == run.id).all()
    open_gates = [g for g in gates if g.status == "open"]
    lines = [f"# {run.id}", ""]
    idea = (run.idea_text or "").strip()
    if idea:
        lines += ["> " + idea.replace("\n", "\n> "), ""]
    lines.append(f"- 状态：{run.status} / {run.current_phase or '-'}")
    lines.append(f"- 创建：{_stamp(run.created_at)}")
    lines.append(f"- 目录：`{storage.run_dir(run.id)}`")
    lines.append(f"- 确认点：共 {len(gates)} 条，未处理 {len(open_gates)} 条")
    lines.append("")
    if meetings:
        lines += ["## 会议", "", "| # | 协议 | 状态 | 阶段 | 轮次 | 记录 |", "| --- | --- | --- | --- | --- | --- |"]
        for m in meetings:
            lines.append(f"| {m.id} | {m.protocol} | {m.status} | {m.phase or '-'} | {m.round} | `meeting-{m.id}.md` |")
        lines.append("")
    if artifacts:
        lines += ["## 工件（artifacts/）", ""]
        for a in artifacts:
            lines.append(f"- `{a.kind}` v{a.version} · {a.status} · {_stamp(a.created_at)}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# ---------------- 对外 ----------------

def sync_run(run_id: str, *, force: bool = False) -> dict:
    """把这条 run 的记录重算一遍（内容没变的不写盘）。同一 run 的重算串行执行。"""
    with _sync_lock(run_id):
        records = storage.records_dir(run_id)
        index_path = records / ".index.json"
        index = {} if force else _load_index(index_path)
        written: dict[str, int] = {}
        with session_scope() as s:
            run = s.get(Run, run_id)
            if run is None:
                raise ValueError(f"没有这条运行：{run_id}")
            meetings = s.query(Meeting).filter(Meeting.run_id == run_id).order_by(Meeting.id.asc()).all()
            for meeting in meetings:
                md = _meeting_md(s, meeting)
                written[f"meeting-{meeting.id}.md"] = _save_if_changed(records / f"meeting-{meeting.id}.md", md, index)
                jsonl = _meeting_jsonl(s, meeting)
                # 还没有发言时不留空文件：空 jsonl 看着像写失败了
                if jsonl:
                    written[f"meeting-{meeting.id}.jsonl"] = _save_if_changed(
                        records / f"meeting-{meeting.id}.jsonl", jsonl, index)
            gates_md = _gates_md(s, run_id)
            written["gates.md"] = _save_if_changed(records / "gates.md", gates_md, index)
            gates_json = _gates_json(s, run_id)
            written["gates.json"] = _save_if_changed(records / "gates.json", gates_json, index)
            readme = _readme_md(s, run)
            written["README.md"] = _save_if_changed(records / "README.md", readme, index)
        _atomic_write(index_path, json.dumps(index, ensure_ascii=False, indent=2) + "\n")
        return {
            "run_id": run_id,
            "dir": str(records),
            "files": [{"name": name, "bytes": size} for name, size in sorted(written.items())],
            "changed": sorted(name for name, size in written.items() if size),
        }


def sync_meeting(meeting_id: int, *, force: bool = False) -> None:
    """发言落库后调用：只重算这一场会议（外加门账本/索引，它们很小）。"""
    with session_scope() as s:
        meeting = s.get(Meeting, meeting_id)
        run_id = meeting.run_id if meeting else None
    if not run_id:
        return
    sync_run(run_id, force=force)


def sync_gates(run_id: str) -> None:
    sync_run(run_id)


def list_files(run_id: str) -> list[dict]:
    records = storage.records_dir(run_id)
    items = []
    for path in sorted(records.iterdir()):
        if not path.is_file() or path.name == ".index.json":
            continue
        stat = path.stat()
        items.append({
            "name": path.name,
            "bytes": stat.st_size,
            "updated_at": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            "path": str(path),
        })
    return items
