"""组会服务：建会、选人、跑一轮、改状态、导出、交接给 Run。

边界约定
- 每次只跑一轮（一个发言人），循环由 runner 控制；这里不做 while，方便单步与暂停。
- 跨 await 不持有数据库 session（连接池只有 1 条连接，见 db/base.py 红线）。
- 所有状态变化都落脚到「补丁 → state_json → 指标」这条链，没有第二份真相。
"""
from __future__ import annotations

import json
import time
import uuid
from copy import deepcopy
from datetime import datetime, timezone

from sqlalchemy import func

from app.artifacts.store import write_artifact
from app.config import settings
from app.db.base import session_scope
from app.db.models import (
    AgentTemplate, Meeting, MeetingMessage, MeetingParticipant, MeetingSnapshot,
    Run, Workflow, new_run_id,
)
from app.meetings import events as meeting_events
from app.meetings import prompts
from app.meetings.presets import (
    MAX_BUDGET, MAX_PARTICIPANTS, MAX_TURNS, MIN_BUDGET, MIN_PARTICIPANTS, MIN_TURNS,
    get_preset,
)
from app.meetings.state import (
    apply_patch, compute_metrics, ensure_state, line_diff, stage_for,
    state_digest, diff_states,
)
from app.models.budget import estimate_tokens
from app.models.pool import pool
from app.models.types import GenParams, Message, ProviderError, Usage
from app.memory.store import list_memories


class MeetingError(RuntimeError):
    """可读的组会错误（400 级）。"""


class MeetingNotFound(MeetingError):
    """组会不存在（404）。"""


TEMPERATURE = 0.45
MAX_OUTPUT_TOKENS = 2048
PROMPT_CHAR_CAP = 60000


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value) -> str | None:
    """SQLite 取回来的 DateTime 是 naive 的；出站统一补成 UTC，避免比较时混用。"""
    if not value:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


# ------------------------------------------------------------------ 序列化


def _meeting_dict(row: Meeting) -> dict:
    return {
        "id": row.id,
        "title": row.title,
        "idea": row.idea_text,
        "status": row.status,
        "stage": row.stage,
        "preset": row.preset,
        "mode": row.mode,
        "max_turns": row.max_turns,
        "turns_used": row.turns_used,
        "host_every": row.host_every,
        "budget_tokens": row.budget_tokens,
        "tokens_in": row.tokens_in,
        "tokens_out": row.tokens_out,
        "single_step": row.single_step,
        "pending_speaker": row.pending_speaker,
        "last_speaker": row.last_speaker,
        "state_seq": row.state_seq,
        "run_id": row.run_id,
        "error": row.error,
        "created_at": _iso(row.created_at),
        "started_at": _iso(row.started_at),
        "finished_at": _iso(row.finished_at),
        "updated_at": _iso(row.updated_at),
    }


def _participant_dict(row: MeetingParticipant) -> dict:
    return {
        "id": row.id,
        "role_key": row.role_key,
        "display_name": row.display_name,
        "seat": row.seat,
        "model_id": row.model_id,
        "persona": row.persona,
        "is_host": row.is_host,
        "status": row.status,
        "speak_count": row.speak_count,
        "tokens_in": row.tokens_in,
        "tokens_out": row.tokens_out,
        "joined_at": _iso(row.joined_at),
        "left_at": _iso(row.left_at),
    }


def _message_dict(row: MeetingMessage, *, with_prompt: bool = False) -> dict:
    data = {
        "id": row.id,
        "seq": row.seq,
        "turn": row.turn,
        "speaker_type": row.speaker_type,
        "role_key": row.role_key,
        "speaker_name": row.speaker_name,
        "content": row.content,
        "structured_ok": row.structured_ok,
        "patch": row.structured_json or {},
        "addresses": row.addresses_json or [],
        "model_id": row.model_id,
        "model_name": row.model_name,
        "tokens_in": row.tokens_in,
        "tokens_out": row.tokens_out,
        "latency_ms": row.latency_ms,
        "temperature": row.temperature,
        "prompt_tokens_est": row.prompt_tokens_est,
        "context_notes": row.context_notes_json or [],
        "notes": row.notes,
        "edited_by": row.edited_by,
        "edited_at": _iso(row.edited_at),
        "superseded_by": row.superseded_by,
        "error": row.error,
        "created_at": _iso(row.created_at),
    }
    if with_prompt:
        data["prompt"] = row.prompt_json or {}
        data["raw_output"] = row.raw_output
    return data


# ------------------------------------------------------------------ 读取


def list_meetings(limit: int = 50) -> list[dict]:
    with session_scope() as s:
        rows = s.query(Meeting).order_by(Meeting.created_at.desc()).limit(limit).all()
        items = []
        for row in rows:
            messages = s.query(func.count(MeetingMessage.id)).filter(
                MeetingMessage.meeting_id == row.id).scalar() or 0
            people = s.query(func.count(MeetingParticipant.id)).filter(
                MeetingParticipant.meeting_id == row.id,
                MeetingParticipant.status == "active").scalar() or 0
            items.append({**_meeting_dict(row), "messages": messages, "participants": people,
                          "metrics": row.metrics_json or {}})
        return items


def get_meeting(meeting_id: str, *, message_limit: int = 400) -> dict:
    with session_scope() as s:
        row = s.get(Meeting, meeting_id)
        if row is None:
            raise MeetingNotFound("组会不存在")
        participants = (
            s.query(MeetingParticipant).filter(MeetingParticipant.meeting_id == meeting_id)
            .order_by(MeetingParticipant.seat.asc()).all()
        )
        messages = (
            s.query(MeetingMessage).filter(MeetingMessage.meeting_id == meeting_id)
            .order_by(MeetingMessage.seq.desc()).limit(message_limit).all()
        )
        snapshots = (
            s.query(MeetingSnapshot).filter(MeetingSnapshot.meeting_id == meeting_id)
            .order_by(MeetingSnapshot.seq.desc()).limit(160).all()
        )
        return {
            "meeting": _meeting_dict(row),
            "participants": [_participant_dict(p) for p in participants],
            "messages": [_message_dict(m) for m in reversed(messages)],
            "state": ensure_state(row.state_json),
            "metrics": row.metrics_json or compute_metrics(
                ensure_state(row.state_json), turns=row.turns_used, max_turns=row.max_turns,
                tokens=row.tokens_in + row.tokens_out, budget=row.budget_tokens),
            "snapshots": [
                {"seq": snap.seq, "turn": snap.turn,
                 "convergence": (snap.metrics_json or {}).get("convergence", {}).get("value"),
                 "created_at": _iso(snap.created_at)}
                for snap in reversed(snapshots)
            ],
        }


def get_message(meeting_id: str, message_id: int, *, with_prompt: bool = True) -> dict:
    with session_scope() as s:
        row = s.get(MeetingMessage, message_id)
        if row is None or row.meeting_id != meeting_id:
            raise MeetingNotFound("发言不存在")
        return _message_dict(row, with_prompt=with_prompt)


# ------------------------------------------------------------------ 建会


def _template_for(role_key: str) -> AgentTemplate:
    with session_scope() as s:
        row = s.query(AgentTemplate).filter(AgentTemplate.role_key == role_key).one_or_none()
        if row is None:
            raise MeetingError(f"角色模板不存在：{role_key}")
        return row


def _template_snapshot(role_key: str) -> dict:
    with session_scope() as s:
        row = s.query(AgentTemplate).filter(AgentTemplate.role_key == role_key).one_or_none()
        if row is None:
            raise MeetingError(f"角色模板不存在：{role_key}")
        return {"role_key": row.role_key, "name": row.name, "system_prompt": row.system_prompt}


def create_meeting(data: dict) -> dict:
    idea = (data.get("idea") or "").strip()
    if not idea:
        raise MeetingError("会议主题不能为空")
    if len(idea) > 20000:
        raise MeetingError("会议主题过长（上限 20000 字）")
    preset = get_preset(data.get("preset"))
    preset_key = preset["key"] if data.get("preset") in (None, "", "custom") else data.get("preset")
    if data.get("preset") and preset_key not in ("pair", "small", "standard", "large", "custom"):
        raise MeetingError(f"未知预设：{data.get('preset')}")

    raw_people = data.get("participants") or []
    if not raw_people:
        raw_people = [{"role_key": key} for key in preset["roles"]]
    if not (MIN_PARTICIPANTS <= len(raw_people) <= MAX_PARTICIPANTS):
        raise MeetingError(f"参会人数需在 {MIN_PARTICIPANTS}-{MAX_PARTICIPANTS} 之间")

    max_turns = int(data.get("max_turns") or preset["max_turns"])
    if not (MIN_TURNS <= max_turns <= MAX_TURNS):
        raise MeetingError(f"轮数需在 {MIN_TURNS}-{MAX_TURNS} 之间")
    budget = int(data.get("budget_tokens") or preset["budget_tokens"])
    if not (MIN_BUDGET <= budget <= MAX_BUDGET):
        raise MeetingError(f"token 预算需在 {MIN_BUDGET}-{MAX_BUDGET} 之间")
    host_every = data.get("host_every")
    host_every = preset["host_every"] if host_every is None else max(0, min(12, int(host_every)))

    seats: list[dict] = []
    seen: set[str] = set()
    host_seen = False
    for item in raw_people:
        if isinstance(item, str):
            item = {"role_key": item}
        role_key = (item.get("role_key") or "").strip()
        if not role_key:
            raise MeetingError("参会成员缺少 role_key")
        if role_key in seen:
            raise MeetingError(f"角色重复：{role_key}（同一个角色只能入座一次）")
        seen.add(role_key)
        template = _template_snapshot(role_key)
        is_host = bool(item.get("is_host")) or role_key.endswith("_mod")
        if is_host:
            if host_seen:
                raise MeetingError("只能有一位主持人")
            host_seen = True
        model_id = item.get("model_id")
        if model_id is not None:
            try:
                model_id = int(model_id)
            except (TypeError, ValueError):
                raise MeetingError("model_id 必须是整数")
            try:
                pool.load_model(model_id)
            except ProviderError as exc:
                raise MeetingError(str(exc)) from exc
        seats.append({
            "role_key": role_key,
            "display_name": (item.get("display_name") or template["name"] or role_key)[:120],
            "model_id": model_id,
            "persona": (item.get("persona") or "")[:2000],
            "is_host": is_host,
        })

    meeting_id = uuid.uuid4().hex[:12]
    title = (data.get("title") or "").strip()[:200] or idea.strip().splitlines()[0][:60]
    with session_scope() as s:
        row = Meeting(
            id=meeting_id, title=title, idea_text=idea, status="draft", stage="opening",
            preset=preset_key, mode=(data.get("mode") or "hybrid"),
            max_turns=max_turns, budget_tokens=budget, host_every=host_every,
            state_json=ensure_state(None), metrics_json={},
        )
        s.add(row)
        for index, seat in enumerate(seats, 1):
            s.add(MeetingParticipant(meeting_id=meeting_id, seat=index, **seat))
        s.flush()
    meeting_events.emit(meeting_id, "meeting_created", {
        "title": title, "idea": idea[:500], "preset": preset_key,
        "participants": [{"role_key": x["role_key"], "display_name": x["display_name"]} for x in seats],
        "max_turns": max_turns, "budget_tokens": budget,
    })
    return get_meeting(meeting_id)


# ------------------------------------------------------------------ 选人


def pick_speaker(meeting: dict, participants: list[dict], *, force_role: str | None = None) -> tuple[dict, bool]:
    active = [p for p in participants if p["status"] == "active"]
    if not active:
        raise MeetingError("没有在场成员，无法继续")
    by_role = {p["role_key"]: p for p in active}
    if force_role:
        if force_role not in by_role:
            raise MeetingError(f"点名失败：{force_role} 不在场")
        return by_role[force_role], bool(by_role[force_role]["is_host"])
    pending = meeting.get("pending_speaker")
    if pending and pending in by_role:
        return by_role[pending], bool(by_role[pending]["is_host"])
    hosts = [p for p in active if p["is_host"]]
    speakers = [p for p in active if not p["is_host"]] or active
    turns = int(meeting.get("turns_used") or 0)
    host_every = int(meeting.get("host_every") or 0)
    max_turns = int(meeting.get("max_turns") or 0)
    # 主持人补位：每 host_every 轮插一次收口，且不占用最后一轮
    if hosts and host_every > 0 and turns > 0 and turns % host_every == 0 and turns < max_turns - 1:
        return hosts[0], True
    count = len(speakers)
    start = turns % count
    for offset in range(count):
        candidate = speakers[(start + offset) % count]
        if candidate["role_key"] != meeting.get("last_speaker") or count == 1:
            return candidate, bool(candidate["is_host"])
    return speakers[0], bool(speakers[0]["is_host"])


def _unanswered_human(messages: list[dict], speaker_role: str) -> str:
    """最后一条人类发言之后还没有人接话 → 作为本轮的最高优先级指令。"""
    last_agent_seq = 0
    for msg in messages:
        if msg["speaker_type"] == "agent" and msg["seq"] > last_agent_seq:
            last_agent_seq = msg["seq"]
    chunks: list[str] = []
    for msg in messages:
        if msg["speaker_type"] == "human" and msg["seq"] > last_agent_seq:
            chunks.append(msg["content"])
    return "\n".join(chunks)[-4000:]


def _role_lessons(role_key: str, limit: int = 4) -> list[dict]:
    """角色经验卡（L1）：只读，不向记忆库写入，避免组会污染项目记忆。"""
    try:
        rows = list_memories(scope_type="agent", scope_id=role_key, limit=limit)
    except Exception:  # 记忆库不可用时不影响开会
        return []
    return [row for row in rows if (row.get("content") or "").strip()]


# ------------------------------------------------------------------ 一轮


def _extract_json(text: str) -> dict | None:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _annotate_patch(patch: dict, effects: dict) -> dict:
    """把服务端分配的编号写回补丁，前端才能显示「新增 D3」而不是笼统的「新增决策」。"""
    queues: dict[str, list[str]] = {}
    for item in effects.get("opened") or []:
        if isinstance(item, dict):
            queues.setdefault(str(item.get("kind")), []).append(str(item.get("id")))
    pairs = (("decision", "decisions"), ("question", "questions"), ("conflict", "conflicts"))
    for kind, key in pairs:
        ids = queues.get(kind) or []
        used = 0
        for entry in patch.get(key) or []:
            if not isinstance(entry, dict):
                continue
            if str(entry.get("op") or "add").lower() != "add":
                continue
            if used < len(ids):
                entry["id"] = ids[used]
                used += 1
    return patch


async def _stream_once(
    adapter, model, messages: list[Message], params: GenParams, on_delta
) -> tuple[str, Usage, int]:
    started = time.perf_counter()
    usage = Usage()
    chunks: list[str] = []
    async for event in adapter.stream(messages, None, params):
        if event.kind == "text_delta" and event.text:
            chunks.append(event.text)
            on_delta(event.text)
        elif event.kind == "usage" and event.usage:
            usage = event.usage
        elif event.kind == "done":
            if event.usage:
                usage = event.usage
            if not chunks and event.message and event.message.content:
                chunks.append(event.message.content)
                on_delta(event.message.content)
    text = "".join(chunks)
    if usage.total == 0:
        usage = Usage(input_tokens=adapter.count_tokens_estimate(messages),
                      output_tokens=estimate_tokens(text))
    return text, usage, int((time.perf_counter() - started) * 1000)


def _resolve_model(participant: dict):
    if participant.get("model_id"):
        return pool.load_model(int(participant["model_id"]))
    model = pool.pick_role_model(participant["role_key"])
    if model is None:
        raise MeetingError(
            "还没有可用模型：请先在「供应商」里配置并启用一个模型（参与者也可以单独指定模型）"
        )
    return model


async def run_turn(meeting_id: str, *, force_role: str | None = None, extra_note: str = "",
                   redo_of: int | None = None) -> dict:
    """跑一轮：选人 → 组提示词 → 流式生成 → 解析补丁 → 合并状态 → 落库广播。"""
    with session_scope() as s:
        row = s.get(Meeting, meeting_id)
        if row is None:
            raise MeetingNotFound("组会不存在")
        if row.status != "running":
            return {"skipped": True, "status": row.status}
        meeting = _meeting_dict(row)
        participants = [
            _participant_dict(p) for p in
            s.query(MeetingParticipant).filter(MeetingParticipant.meeting_id == meeting_id)
            .order_by(MeetingParticipant.seat.asc()).all()
        ]
        rows = (
            s.query(MeetingMessage).filter(MeetingMessage.meeting_id == meeting_id)
            .order_by(MeetingMessage.seq.desc()).limit(40).all()
        )
        messages = [_message_dict(m) for m in reversed(rows)]
        state = ensure_state(row.state_json)
        prev_metrics = deepcopy(row.metrics_json or {})
        tokens_used = row.tokens_in + row.tokens_out
        stage = row.stage
        next_seq = (messages[-1]["seq"] + 1) if messages else 1
        title = row.title

    if meeting["turns_used"] >= meeting["max_turns"]:
        return {"skipped": True, "reason": "达到轮次上限", "status": "running"}

    speaker, is_host = pick_speaker(meeting, participants, force_role=force_role)
    template = _template_snapshot(speaker["role_key"])
    model = _resolve_model(speaker)
    active = [p for p in participants if p["status"] == "active"]
    system = prompts.build_system(template["system_prompt"], is_host=is_host,
                                 name=speaker["display_name"], seat=speaker["seat"],
                                 total=len(active))
    if speaker.get("persona"):
        system = f"{system}\n\n## 人类给你的立场说明\n{speaker['persona']}"
    lessons = _role_lessons(speaker["role_key"])
    if lessons:
        block = "\n".join(f"- {x['subject']}：{x['content'][:300]}" for x in lessons)
        system = f"{system}\n\n## 你的历史经验卡（仅作背景，不覆盖本次事实）\n{block}"

    directive = _unanswered_human(messages, speaker["role_key"])
    brief_budget_tokens = max(1200, min(model.context_window - MAX_OUTPUT_TOKENS, 12000))
    transcript, notes = prompts.render_transcript(
        messages, limit=min(18, max(6, int(brief_budget_tokens / 320))))
    digest = state_digest(state)
    user = prompts.build_user(
        idea=meeting["idea"], participants=participants, state_digest=digest,
        transcript=transcript, speaker=speaker, is_host=is_host,
        agenda=state.get("agenda") or [], human_directive=directive,
        extra_note=extra_note, round_no=meeting["turns_used"] + 1, stage=stage,
    )
    est = prompts.prompt_tokens(system, user)
    while est > brief_budget_tokens and len(transcript) > 400:
        lines = transcript.split("\n\n")
        lines = lines[1:] if len(lines) > 1 else lines
        transcript = "\n\n".join(lines)
        notes.append("较早发言因上下文预算被移除")
        user = prompts.build_user(
            idea=meeting["idea"], participants=participants, state_digest=digest,
            transcript=transcript, speaker=speaker, is_host=is_host,
            agenda=state.get("agenda") or [], human_directive=directive,
            extra_note=extra_note, round_no=meeting["turns_used"] + 1, stage=stage,
        )
        est = prompts.prompt_tokens(system, user)

    prompt_snapshot = {
        "system": system[:PROMPT_CHAR_CAP],
        "user": user[:PROMPT_CHAR_CAP],
        "model": model.model_name,
        "display_name": model.display_name,
        "temperature": TEMPERATURE,
        "max_tokens": min(MAX_OUTPUT_TOKENS, model.max_output_tokens),
        "stage": stage,
        "round": meeting["turns_used"] + 1,
        "is_host": is_host,
        "role_key": speaker["role_key"],
        "human_directive": directive,
        "memory": [{"id": x["id"], "subject": x["subject"]} for x in lessons],
        "truncated": len(system) > PROMPT_CHAR_CAP or len(user) > PROMPT_CHAR_CAP,
    }

    meeting_events.emit(meeting_id, "turn_started", {
        "seq": next_seq, "role_key": speaker["role_key"],
        "speaker_name": speaker["display_name"], "is_host": is_host,
        "model": model.model_name, "stage": stage,
        "turns_used": meeting["turns_used"], "max_turns": meeting["max_turns"],
    })

    adapter = pool.adapter_for(model)
    gen = GenParams(model=model.model_name, temperature=TEMPERATURE,
                    max_tokens=min(MAX_OUTPUT_TOKENS, model.max_output_tokens))

    def on_delta(text: str) -> None:
        meeting_events.push_token(meeting_id, None, text, seq=next_seq)

    sem = await pool.slot(provider=model.provider) if model.provider else None
    raw_text = ""
    usage = Usage()
    latency = 0
    structured_ok = True
    retried = False
    patch: dict = {}
    error: str | None = None

    try:
        if sem is not None:
            async with sem:
                raw_text, usage, latency = await _stream_once(
                    adapter, model, [Message(role="system", content=system),
                                     Message(role="user", content=user)], gen, on_delta)
        else:
            raw_text, usage, latency = await _stream_once(
                adapter, model, [Message(role="system", content=system),
                                 Message(role="user", content=user)], gen, on_delta)
        parsed = _extract_json(raw_text)
        if parsed is None:
            retried = True
            meeting_events.emit(meeting_id, "message_repair", {
                "seq": next_seq, "reason": "输出不是合法 JSON，服务端重试一次"})
            repair_messages = [
                Message(role="system", content=system),
                Message(role="user", content=user),
                Message(role="assistant", content=raw_text[:20000]),
                Message(role="user", content=prompts.REPAIR_HINT),
            ]
            retry_gen = GenParams(model=model.model_name, temperature=0.1,
                                  max_tokens=min(MAX_OUTPUT_TOKENS, model.max_output_tokens))
            retry_text, retry_usage, retry_latency = await _stream_once(
                adapter, model, repair_messages, retry_gen, on_delta)
            usage = Usage(input_tokens=usage.input_tokens + retry_usage.input_tokens,
                          output_tokens=usage.output_tokens + retry_usage.output_tokens)
            latency += retry_latency
            parsed = _extract_json(retry_text)
            if parsed is not None:
                raw_text = retry_text
        if parsed is None:
            structured_ok = False
            patch = {}
            notes.append("结构化输出失败（已重试一次）：状态未变更，仅保留自然语言发言")
        else:
            patch = parsed
    except ProviderError as exc:
        error = str(exc)
        meeting_events.emit(meeting_id, "turn_failed", {"seq": next_seq, "error": error})
        _fail(meeting_id, error)
        raise MeetingError(error) from exc

    say = str(patch.get("say") or "").strip()
    if not say:
        say = raw_text.strip()[:4000] or "（本轮模型没有给出可读发言）"
    addresses = [str(x) for x in (patch.get("addresses") or []) if isinstance(x, (str, int))][:8]

    new_state = deepcopy(state)
    effects = apply_patch(
        new_state, patch, speaker_role=speaker["role_key"],
        speaker_name=speaker["display_name"], seq=next_seq, is_human=False,
    ) if structured_ok else {"opened": [], "revised": [], "withdrawn": [], "closed": [],
                            "consensus": [], "changes": [], "rejected": [],
                            "next_speaker": None, "agenda": []}
    if structured_ok:
        patch = _annotate_patch(patch, effects)

    turns = meeting["turns_used"] + 1
    tokens_in = meeting["tokens_in"] + usage.input_tokens
    tokens_out = meeting["tokens_out"] + usage.output_tokens
    elapsed = 0.0
    if meeting.get("started_at"):
        try:
            elapsed = (_now() - datetime.fromisoformat(meeting["started_at"])).total_seconds()
        except ValueError:
            elapsed = 0.0
    metrics = compute_metrics(
        new_state, turns=turns, max_turns=meeting["max_turns"],
        tokens=tokens_in + tokens_out, budget=meeting["budget_tokens"],
        elapsed_s=elapsed, prev=prev_metrics,
    )
    new_stage = stage_for(metrics, turns)

    pending = None
    if effects.get("next_speaker"):
        allowed = {p["role_key"] for p in participants if p["status"] == "active"}
        if effects["next_speaker"] in allowed:
            pending = effects["next_speaker"]
        else:
            notes.append(f"点名 {effects['next_speaker']} 不在场，已忽略")

    with session_scope() as s:
        row = s.get(Meeting, meeting_id)
        if row is None:
            raise MeetingNotFound("组会不存在")
        msg = MeetingMessage(
            meeting_id=meeting_id, seq=next_seq, turn=turns,
            speaker_type="host" if is_host else "agent",
            role_key=speaker["role_key"], speaker_name=speaker["display_name"],
            content=say, raw_output=raw_text[:20000],
            structured_json=patch if structured_ok else {},
            structured_ok=structured_ok, addresses_json=addresses,
            model_id=model.id, model_name=model.model_name,
            tokens_in=usage.input_tokens, tokens_out=usage.output_tokens,
            latency_ms=latency, temperature=TEMPERATURE,
            prompt_json=prompt_snapshot, prompt_tokens_est=est,
            context_notes_json=notes, notes="重说" if redo_of else "",
        )
        s.add(msg)
        s.flush()
        message_id = msg.id
        if redo_of:
            old = s.get(MeetingMessage, redo_of)
            if old is not None:
                old.superseded_by = message_id
        row.state_json = new_state
        row.metrics_json = metrics
        row.state_seq = next_seq
        row.turns_used = turns
        row.tokens_in = tokens_in
        row.tokens_out = tokens_out
        row.last_speaker = speaker["role_key"]
        row.stage = new_stage
        row.pending_speaker = pending
        row.updated_at = _now()
        if row.started_at is None:
            row.started_at = _now()
        part = s.query(MeetingParticipant).filter(
            MeetingParticipant.meeting_id == meeting_id,
            MeetingParticipant.role_key == speaker["role_key"]).one_or_none()
        if part is not None:
            part.speak_count += 1
            part.tokens_in += usage.input_tokens
            part.tokens_out += usage.output_tokens
        s.add(MeetingSnapshot(meeting_id=meeting_id, seq=next_seq, turn=turns,
                              state_json=new_state, metrics_json=metrics))
        s.flush()

    payload_message = {
        "id": message_id, "seq": next_seq, "turn": turns,
        "speaker_type": "host" if is_host else "agent",
        "role_key": speaker["role_key"], "speaker_name": speaker["display_name"],
        "content": say, "structured_ok": structured_ok, "patch": patch if structured_ok else {},
        "addresses": addresses, "model_name": model.model_name,
        "tokens_in": usage.input_tokens, "tokens_out": usage.output_tokens,
        "latency_ms": latency, "context_notes": notes, "redo_of": redo_of,
    }
    meeting_events.emit(meeting_id, "message_finished", {
        "message": payload_message, "effects": effects, "structured_ok": structured_ok,
        "retried": retried, "stage": new_stage,
    }, message_id=message_id)
    meeting_events.emit(meeting_id, "metrics_updated", {
        "metrics": metrics, "state_seq": next_seq, "stage": new_stage,
        "rejected": effects.get("rejected") or [],
    })
    if new_stage != stage:
        meeting_events.emit(meeting_id, "stage_changed", {"from": stage, "to": new_stage})

    return {
        "message": payload_message, "metrics": metrics, "effects": effects,
        "stage": new_stage, "turns_used": turns, "structured_ok": structured_ok,
    }


def _fail(meeting_id: str, error: str) -> None:
    with session_scope() as s:
        row = s.get(Meeting, meeting_id)
        if row is None:
            return
        row.status = "failed"
        row.error = error[:2000]
        row.finished_at = _now()
        row.updated_at = _now()
    meeting_events.emit(meeting_id, "meeting_failed", {"error": error[:2000]})


# ------------------------------------------------------------------ 控制


def set_status(meeting_id: str, status: str, *, reason: str = "") -> dict:
    with session_scope() as s:
        row = s.get(Meeting, meeting_id)
        if row is None:
            raise MeetingNotFound("组会不存在")
        if row.status in ("finished", "failed") and status not in ("finished",):
            raise MeetingError(f"组会已结束（{row.status}），不能再改成 {status}")
        row.status = status
        row.single_step = False
        if status == "running" and row.started_at is None:
            row.started_at = _now()
        if status == "finished":
            row.finished_at = _now()
            row.stage = "closed"
        row.updated_at = _now()
        data = _meeting_dict(row)
    meeting_events.emit(meeting_id, f"meeting_{status}", {"reason": reason, "status": status})
    return data


def pause(meeting_id: str, *, reason: str = "paused") -> dict:
    return set_status(meeting_id, "paused", reason=reason)


def resume(meeting_id: str) -> dict:
    return set_status(meeting_id, "running", reason="resume")


def arm(meeting_id: str, *, single_step: bool = False) -> dict:
    """把组会挂上「可以继续跑」的状态；single_step 时跑完一轮就自动停。"""
    with session_scope() as s:
        row = s.get(Meeting, meeting_id)
        if row is None:
            raise MeetingNotFound("组会不存在")
        if row.status in ("finished", "failed"):
            raise MeetingError(f"组会已结束（{row.status}），不能再继续")
        row.status = "running"
        row.single_step = bool(single_step)
        if row.started_at is None:
            row.started_at = _now()
        row.updated_at = _now()
        data = _meeting_dict(row)
    meeting_events.emit(meeting_id, "meeting_running",
                       {"single_step": bool(single_step), "status": "running"})
    return data


def finish_meeting(meeting_id: str, *, reason: str = "manual") -> dict:
    """结束并冻结结论；随后可导出或交接给 Run。"""
    with session_scope() as s:
        row = s.get(Meeting, meeting_id)
        if row is None:
            raise MeetingNotFound("组会不存在")
        if row.status == "finished":
            participants = [_participant_dict(p) for p in s.query(MeetingParticipant)
                            .filter(MeetingParticipant.meeting_id == meeting_id)
                            .order_by(MeetingParticipant.seat.asc()).all()]
            rows = (s.query(MeetingMessage).filter(MeetingMessage.meeting_id == meeting_id)
                    .order_by(MeetingMessage.seq.asc()).all())
            state = ensure_state(row.state_json)
            metrics = row.metrics_json or {}
            markdown = render_markdown(_meeting_dict(row), participants,
                                       [_message_dict(m) for m in rows], state, metrics)
            return {"id": meeting_id, "status": "finished", "reason": "already",
                    "metrics": metrics, "markdown": markdown}
        row.status = "finished"
        row.stage = "closed"
        row.finished_at = _now()
        row.updated_at = _now()
        row.single_step = False
        participants = [_participant_dict(p) for p in s.query(MeetingParticipant)
                        .filter(MeetingParticipant.meeting_id == meeting_id)
                        .order_by(MeetingParticipant.seat.asc()).all()]
        rows = (s.query(MeetingMessage).filter(MeetingMessage.meeting_id == meeting_id)
                .order_by(MeetingMessage.seq.asc()).all())
        messages = [_message_dict(m) for m in rows]
        state = ensure_state(row.state_json)
        metrics = row.metrics_json or compute_metrics(
            state, turns=row.turns_used, max_turns=row.max_turns,
            tokens=row.tokens_in + row.tokens_out, budget=row.budget_tokens)
        markdown = render_markdown(_meeting_dict(row), participants, messages, state, metrics)
        row.metrics_json = metrics
    meeting_events.emit(meeting_id, "meeting_finished", {
        "reason": reason, "metrics": metrics, "markdown_chars": len(markdown)})
    return {"id": meeting_id, "status": "finished", "reason": reason,
            "metrics": metrics, "markdown": markdown}


def human_message(meeting_id: str, content: str, *, mentions: list[str] | None = None,
                  next_speaker: str | None = None, name: str = "你") -> dict:
    """人插嘴：立即生效，下一位发言人必须正面回应。"""
    text = (content or "").strip()
    if not text:
        raise MeetingError("插话内容不能为空")
    with session_scope() as s:
        row = s.get(Meeting, meeting_id)
        if row is None:
            raise MeetingNotFound("组会不存在")
        if row.status in ("finished", "failed"):
            raise MeetingError("组会已结束，不能再插话")
        last = (s.query(func.max(MeetingMessage.seq))
                .filter(MeetingMessage.meeting_id == meeting_id).scalar() or 0)
        msg = MeetingMessage(
            meeting_id=meeting_id, seq=last + 1, turn=row.turns_used,
            speaker_type="human", role_key="human", speaker_name=name,
            content=text, structured_json={"mentions": mentions or [],
                                           "next_speaker": next_speaker or ""},
            addresses_json=list(mentions or []),
        )
        s.add(msg)
        s.flush()
        message_id = msg.id
        seq = msg.seq
        pending = next_speaker or (mentions[0] if mentions else None)
        if pending:
            active = {p.role_key for p in s.query(MeetingParticipant).filter(
                MeetingParticipant.meeting_id == meeting_id,
                MeetingParticipant.status == "active").all()}
            if pending in active:
                row.pending_speaker = pending
        row.updated_at = _now()
        data = _message_dict(msg)
    meeting_events.emit(meeting_id, "human_message", {
        "message": data, "mentions": mentions or [], "next_speaker": pending or "",
        "seq": seq}, message_id=message_id)
    return data


def set_pending_speaker(meeting_id: str, role_key: str | None) -> dict:
    with session_scope() as s:
        row = s.get(Meeting, meeting_id)
        if row is None:
            raise MeetingNotFound("组会不存在")
        if role_key:
            people = {p.role_key: p for p in s.query(MeetingParticipant).filter(
                MeetingParticipant.meeting_id == meeting_id,
                MeetingParticipant.status == "active").all()}
            if role_key not in people:
                raise MeetingError(f"{role_key} 不在场")
        row.pending_speaker = role_key or None
        row.updated_at = _now()
    meeting_events.emit(meeting_id, "speaker_queued", {"role_key": role_key or ""})
    return {"pending_speaker": role_key or None}


def decide_decision(meeting_id: str, decision_id: str, *, action: str,
                    note: str = "", by: str = "你") -> dict:
    """人拍板：accept / reject / freeze / unfreeze / restore。"""
    with session_scope() as s:
        row = s.get(Meeting, meeting_id)
        if row is None:
            raise MeetingNotFound("组会不存在")
        state = ensure_state(row.state_json)
        decision = state["decisions"].get(decision_id)
        if decision is None:
            raise MeetingError(f"决策 {decision_id} 不存在")
        if action == "freeze":
            decision["frozen"] = True
            op, status = "freeze", decision.get("status", "proposed")
        elif action == "unfreeze":
            decision["frozen"] = False
            op, status = "unfreeze", decision.get("status", "proposed")
        elif action == "accept":
            decision["frozen"] = True
            decision["accepted_by"] = "human"
            op, status = "accept", "accepted"
        elif action == "reject":
            decision["frozen"] = True
            op, status = "reject", "rejected"
        elif action == "restore":
            decision["frozen"] = False
            op, status = "restore", "proposed"
        else:
            raise MeetingError(f"未知操作：{action}")
        decision["status"] = status
        decision["updated_seq"] = row.turns_used
        history = list(decision.get("history") or [])
        history.append({"seq": row.turns_used, "op": op, "text": decision.get("text", ""),
                        "status": status, "by": by, "note": note[:400]})
        decision["history"] = history
        state["version"] = int(state.get("version", 0)) + 1
        row.state_json = state
        row.metrics_json = compute_metrics(
            state, turns=row.turns_used, max_turns=row.max_turns,
            tokens=row.tokens_in + row.tokens_out, budget=row.budget_tokens,
            prev=row.metrics_json or {},
        )
        row.updated_at = _now()
        metrics = row.metrics_json
    meeting_events.emit(meeting_id, "decision_decided", {
        "decision": decision, "action": action, "note": note, "by": by})
    meeting_events.emit(meeting_id, "metrics_updated", {"metrics": metrics,
                                                        "state_seq": None, "rejected": []})
    return {"decision": decision, "metrics": metrics}


def add_participant(meeting_id: str, role_key: str, *, model_id: int | None = None,
                    persona: str = "", display_name: str = "") -> dict:
    # 模板与模型校验各自开 session，必须放在写事务之外（连接池只有 1 条连接）
    template = _template_snapshot(role_key)
    if model_id is not None:
        pool.load_model(int(model_id))
    with session_scope() as s:
        row = s.get(Meeting, meeting_id)
        if row is None:
            raise MeetingNotFound("组会不存在")
        if row.status in ("finished", "failed"):
            raise MeetingError("组会已结束，不能再加人")
        existing = s.query(MeetingParticipant).filter(
            MeetingParticipant.meeting_id == meeting_id,
            MeetingParticipant.status == "active").all()
        if len(existing) >= MAX_PARTICIPANTS:
            raise MeetingError(f"最多 {MAX_PARTICIPANTS} 人")
        if any(p.role_key == role_key for p in existing):
            raise MeetingError(f"{role_key} 已经在座")
        top_seat = s.query(func.max(MeetingParticipant.seat)).filter(
            MeetingParticipant.meeting_id == meeting_id).scalar() or 0
        is_host = role_key.endswith("_mod")
        part = MeetingParticipant(
            meeting_id=meeting_id, role_key=role_key, seat=top_seat + 1,
            display_name=display_name or template["name"] or role_key,
            model_id=model_id, persona=persona[:2000], is_host=is_host,
        )
        s.add(part)
        s.flush()
        data = _participant_dict(part)
        row.updated_at = _now()
    meeting_events.emit(meeting_id, "participant_joined", {"participant": data})
    return data


def remove_participant(meeting_id: str, participant_id: int) -> dict:
    with session_scope() as s:
        row = s.get(Meeting, meeting_id)
        if row is None:
            raise MeetingNotFound("组会不存在")
        part = s.get(MeetingParticipant, participant_id)
        if part is None or part.meeting_id != meeting_id:
            raise MeetingNotFound("成员不存在")
        active = [p for p in s.query(MeetingParticipant).filter(
            MeetingParticipant.meeting_id == meeting_id,
            MeetingParticipant.status == "active").all()]
        if part.status == "active" and len(active) <= MIN_PARTICIPANTS:
            raise MeetingError("在场人数太少，先加人再踢人")
        part.status = "left"
        part.left_at = _now()
        if row.pending_speaker == part.role_key:
            row.pending_speaker = None
        data = _participant_dict(part)
        row.updated_at = _now()
    meeting_events.emit(meeting_id, "participant_left", {"participant": data})
    return data


def regenerate_last(meeting_id: str, message_id: int, *, content: str = "",
                    note: str = "") -> dict:
    """改写最近一条 agent 发言并让它重说（状态回滚到该条之前）。

    只允许最近一条：更早的发言已经被后续轮次引用，回滚会让状态与发言对不上。
    """
    with session_scope() as s:
        row = s.get(Meeting, meeting_id)
        if row is None:
            raise MeetingNotFound("组会不存在")
        target = s.get(MeetingMessage, message_id)
        if target is None or target.meeting_id != meeting_id:
            raise MeetingNotFound("发言不存在")
        if target.speaker_type not in ("agent", "host"):
            raise MeetingError("只能改写 agent 的发言")
        latest = (s.query(func.max(MeetingMessage.seq))
                  .filter(MeetingMessage.meeting_id == meeting_id).scalar() or 0)
        if target.seq != latest:
            raise MeetingError("只能重说最近一条发言（更早的发言已被后续轮次引用）")
        old_state = ensure_state(row.state_json)
        snapshot = (s.query(MeetingSnapshot)
                    .filter(MeetingSnapshot.meeting_id == meeting_id,
                            MeetingSnapshot.seq < target.seq)
                    .order_by(MeetingSnapshot.seq.desc()).first())
        if snapshot is not None:
            restored = ensure_state(snapshot.state_json)
            row.state_seq = snapshot.seq
        else:
            restored = ensure_state(None)
            row.state_seq = 0
        # 回滚内容，但编号不回滚：D2 被撤销后新结论必须是 D3，
        # 否则「D2 被推翻」和「D2 又出现」在时间轴上分不清。
        for key, value in (old_state.get("counters") or {}).items():
            restored["counters"][key] = max(int(restored["counters"].get(key, 0)), int(value))
        row.state_json = restored
        row.metrics_json = compute_metrics(
            row.state_json, turns=row.turns_used, max_turns=row.max_turns,
            tokens=row.tokens_in + row.tokens_out, budget=row.budget_tokens,
            prev=row.metrics_json or {})
        role_key = target.role_key
        display = target.speaker_name
        original = target.content
    meeting_events.emit(meeting_id, "message_rewritten", {
        "message_id": message_id, "role_key": role_key,
        "note": note or "人类改写了这条发言，服务端回滚状态并让它重说"})
    extra = (
        f"你上一条发言被人类改写为：\n{content}\n" if content else "你上一条发言被人类要求重说。\n"
    )
    extra += (
        f"（原文：{original[:1200]}）\n"
        "服务端已把状态回滚到该条发言之前，请重新表述立场，并给出完整补丁。"
    )
    return {"queued": True, "role_key": role_key, "display_name": display, "extra_note": extra}


# ------------------------------------------------------------------ 导出 / 交接


def render_markdown(meeting: dict, participants: list[dict], messages: list[dict],
                    state: dict, metrics: dict) -> str:
    lines = [f"# 组会记录：{meeting['title']}", ""]
    lines.append(f"- 组会 ID：`{meeting['id']}`")
    lines.append(f"- 主题：{meeting['idea'].strip()}")
    lines.append(f"- 状态：{meeting['status']} · 阶段：{meeting.get('stage', '')}")
    members = "、".join(f"{p['display_name']}({p['role_key']})" for p in participants)
    lines.append(f"- 成员：{members}")
    conv = (metrics.get("convergence") or {}).get("value")
    lines.append(
        f"- 轮次：{meeting['turns_used']}/{meeting['max_turns']} · token："
        f"{meeting['tokens_in'] + meeting['tokens_out']}/{meeting['budget_tokens']} · "
        f"收敛评分：{conv}"
    )
    lines += ["", "## 结论摘要", ""]
    lines.append(f"- 决策 {len(state['decisions'])} 条，其中已定 "
                 f"{(metrics.get('decisions') or {}).get('accepted', 0)} 条、"
                 f"冻结 {(metrics.get('decisions') or {}).get('frozen', 0)} 条；")
    lines.append(f"- 共识 {(metrics.get('consensus') or {}).get('total', 0)} 条；"
                 f"未决问题 {(metrics.get('questions') or {}).get('open', 0)} 个；"
                 f"未决分歧 {(metrics.get('conflicts') or {}).get('open', 0)} 个。")
    if state["decisions"]:
        lines += ["", "## 决策清单", ""]
        for d in state["decisions"].values():
            flag = []
            if d.get("frozen"):
                flag.append("已冻结")
            if d.get("accepted_by"):
                flag.append(f"采纳来源 {d['accepted_by']}")
            suffix = f"（{'；'.join(flag)}）" if flag else ""
            lines.append(f"- **{d['id']}** [{d.get('status')}] {d['text']}{suffix}")
            if int(d.get("version", 1)) > 1:
                lines.append(f"  - 版本 {d['version']}，修订记录 "
                             f"{len(d.get('history') or [])} 条")
    if state["consensus"]:
        lines += ["", "## 共识", ""]
        for s_ in state["consensus"].values():
            ref = f"（引用 {s_['ref']}）" if s_.get("ref") else ""
            lines.append(f"- {s_['id']} {s_['text']}{ref}")
    open_questions = [q for q in state["questions"].values() if q.get("status") == "open"]
    lines += ["", "## 未决问题", ""]
    if open_questions:
        lines += [f"- [ ] {q['id']} {q['text']}" for q in open_questions]
    else:
        lines.append("（无）")
    closed_questions = [q for q in state["questions"].values() if q.get("status") == "closed"]
    if closed_questions:
        lines.append("")
        lines.append("已关闭的问题：")
        lines += [f"- {q['id']} {q['text']} → {q.get('resolution') or '（无结论记录）'}"
                  for q in closed_questions]
    open_conflicts = [c for c in state["conflicts"].values() if c.get("status") == "open"]
    lines += ["", "## 未决分歧", ""]
    if open_conflicts:
        lines += [f"- {c['id']} [{c.get('severity')}] {c['text']}" for c in open_conflicts]
    else:
        lines.append("（无）")
    if state["changes"]:
        lines += ["", "## 变更轨迹", ""]
        lines += [f"- #{c['seq']} [{c['kind']}] {c['summary']}"
                  + (f"（{c['ref']}）" if c.get("ref") else "") for c in state["changes"][-40:]]
    lines += ["", "## 逐轮发言", ""]
    for msg in messages:
        if msg["speaker_type"] == "human":
            lines.append(f"### #{msg['seq']} 人（{msg['speaker_name']}）")
        elif msg["speaker_type"] == "host":
            lines.append(f"### #{msg['seq']} 主持人 · {msg['speaker_name']}")
        else:
            lines.append(f"### #{msg['seq']} {msg['speaker_name']}（{msg['role_key']}）")
        if not msg.get("structured_ok", True):
            lines.append("> 本轮结构化输出失败，状态未变更。")
        lines.append("")
        lines.append(msg["content"].strip())
        lines.append("")
    return "\n".join(lines)


def export(meeting_id: str, *, fmt: str = "md") -> dict:
    data = get_meeting(meeting_id)
    meeting = data["meeting"]
    markdown = render_markdown(meeting, data["participants"], data["messages"],
                               data["state"], data["metrics"])
    if fmt == "json":
        return {"format": "json", "filename": f"meeting-{meeting_id}.json",
                "content": json.dumps({**data, "markdown": markdown}, ensure_ascii=False, indent=2)}
    return {"format": "md", "filename": f"meeting-{meeting_id}.md", "content": markdown}


def handoff(meeting_id: str, *, run_id: str | None = None, create_run: bool = False,
            budget_tokens: int | None = None, status: str = "draft") -> dict:
    """把组会记录写成 discussion 工件，接到现有人工门。"""
    data = get_meeting(meeting_id)
    meeting = data["meeting"]
    if meeting["status"] not in ("finished", "paused"):
        raise MeetingError("先结束组会（或至少暂停）再交接，避免把还在变的结论写进工件")
    markdown = render_markdown(meeting, data["participants"], data["messages"],
                               data["state"], data["metrics"])
    target_run = run_id
    created = False
    if not target_run:
        if not create_run:
            raise MeetingError("需要指定 run_id，或把 create_run 设为 true 由组会直接开一个 Run")
        from app.engine.templates import instantiate_nodes, workflow_definition

        definition = workflow_definition("sdlc_v1")
        if not definition:
            raise MeetingError("工作流模板 sdlc_v1 不存在")
        target_run = new_run_id()
        with session_scope() as s:
            wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").one_or_none()
            if wf is None:
                raise MeetingError("工作流模板尚未初始化")
            s.add(Run(id=target_run, workflow_id=wf.id, status="created",
                      idea_text=meeting["idea"],
                      budget_tokens=budget_tokens or settings.default_budget_tokens))
        instantiate_nodes(target_run, definition)
        write_artifact(target_run, "idea", meeting["idea"], created_by="meeting",
                       inputs=[], status="approved")
        created = True
    else:
        with session_scope() as s:
            if s.get(Run, target_run) is None:
                raise MeetingError("目标 Run 不存在")
    record = write_artifact(target_run, "discussion", markdown, created_by="meeting",
                            inputs=["idea"], status=status)
    with session_scope() as s:
        row = s.get(Meeting, meeting_id)
        if row is not None:
            row.run_id = target_run
            row.updated_at = _now()
    meeting_events.emit(meeting_id, "handoff", {
        "run_id": target_run, "artifact": record, "created_run": created})
    return {"run_id": target_run, "artifact": record, "created_run": created}


# ------------------------------------------------------------------ 演变


def snapshot_diff(meeting_id: str, *, from_seq: int, to_seq: int) -> dict:
    with session_scope() as s:
        rows = (s.query(MeetingSnapshot)
                .filter(MeetingSnapshot.meeting_id == meeting_id,
                        MeetingSnapshot.seq.in_([from_seq, to_seq])).all())
        found = {row.seq: row for row in rows}
        if from_seq not in found or to_seq not in found:
            raise MeetingError("快照不存在")
        diff = diff_states(found[from_seq].state_json, found[to_seq].state_json)
        changed = [item for item in diff["decisions"] if item.get("op") == "revise"]
        for item in changed:
            item["lines"] = line_diff(item.get("before", ""), item.get("after", ""))
        return {"from": from_seq, "to": to_seq, "diff": diff,
                "metrics": {"before": found[from_seq].metrics_json,
                            "after": found[to_seq].metrics_json}}


def relation_graph(meeting_id: str) -> dict:
    """主张-质疑-回应关系图：只画消息里真实出现的引用，不猜。"""
    with session_scope() as s:
        rows = (s.query(MeetingMessage)
                .filter(MeetingMessage.meeting_id == meeting_id)
                .order_by(MeetingMessage.seq.asc()).all())
        messages = [_message_dict(m) for m in rows]
        participants = [_participant_dict(p) for p in s.query(MeetingParticipant)
                        .filter(MeetingParticipant.meeting_id == meeting_id)
                        .order_by(MeetingParticipant.seat.asc()).all()]
    nodes: list[dict] = []
    edges: list[dict] = []
    seen: set[str] = set()
    for p in participants:
        key = f"p:{p['role_key']}"
        nodes.append({"id": key, "kind": "person", "label": p["display_name"],
                      "role_key": p["role_key"], "seat": p["seat"], "is_host": p["is_host"]})
        seen.add(key)
    for msg in messages:
        if msg["speaker_type"] == "human":
            key = "p:human"
            if key not in seen:
                nodes.append({"id": key, "kind": "person", "label": "人", "role_key": "human",
                              "seat": 0, "is_host": False})
                seen.add(key)
            continue
        source = f"p:{msg['role_key']}"
        for target in msg.get("addresses") or []:
            tid = f"item:{target}"
            if tid not in seen:
                nodes.append({"id": tid, "kind": "item", "label": target, "ref": target})
                seen.add(tid)
            edges.append({"from": source, "to": tid, "kind": "address", "seq": msg["seq"]})
    return {"nodes": nodes, "edges": edges, "messages": len(messages)}
