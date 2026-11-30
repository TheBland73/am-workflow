"""组会状态：结构化补丁 → 确定性状态 → 可核对的指标。

为什么不让模型直接报数字：模型会说「已经收敛」，但那只是一句话。这里模型每轮
只能提交一份补丁（decisions / questions / conflicts / consensus / changes），
状态与所有指标都由本模块从补丁重算；每个指标都带 formula 与输入计数，前端原样
展示，人可以逐项人工核对。模型的自然语言只是「会上说了什么」，不参与计数。
"""
from __future__ import annotations

import difflib
import json
from typing import Any

SEVERITIES = ("blocker", "major", "minor")
DECISION_STATUS = ("proposed", "accepted", "rejected", "withdrawn")
CHANGE_KINDS = ("idea", "design", "scope", "plan", "decision", "question", "conflict")
MAX_REJECTED = 40


def empty_state() -> dict:
    return {
        "decisions": {},
        "questions": {},
        "conflicts": {},
        "consensus": {},
        "changes": [],
        "agenda": [],
        "rejected": [],
        "counters": {"D": 0, "Q": 0, "C": 0, "S": 0},
        "revisions": 0,
        "withdrawals": 0,
        "version": 0,
    }


def ensure_state(state: dict | None) -> dict:
    """兼容空值/旧数据：补齐缺失的键，不覆盖已有内容。"""
    base = empty_state()
    if not isinstance(state, dict):
        return base
    out = {**base, **{k: v for k, v in state.items() if v is not None}}
    for key in ("decisions", "questions", "conflicts", "consensus", "counters"):
        if not isinstance(out.get(key), dict):
            out[key] = base[key]
    for key in ("changes", "agenda", "rejected"):
        if not isinstance(out.get(key), list):
            out[key] = base[key]
    for key in ("revisions", "withdrawals", "version"):
        if not isinstance(out.get(key), int):
            out[key] = 0
    return out


def _text(value: Any, limit: int) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        try:
            value = json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            value = str(value)
    if isinstance(value, (list, tuple)):
        value = "；".join(_text(item, 200) for item in value if item is not None)
    return str(value).strip()[:limit]


def _items(value: Any) -> list[dict]:
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return []


def _next_id(state: dict, prefix: str) -> str:
    n = int(state["counters"].get(prefix, 0)) + 1
    state["counters"][prefix] = n
    return f"{prefix}{n}"


def _reject(state: dict, effects: dict, *, seq: int, by: str, op: str, reason: str) -> None:
    entry = {"seq": seq, "by": by, "op": op, "reason": reason}
    state["rejected"] = (state["rejected"] + [entry])[-MAX_REJECTED:]
    effects["rejected"].append(entry)


def apply_patch(
    state: dict,
    patch: dict,
    *,
    speaker_role: str,
    speaker_name: str,
    seq: int,
    is_human: bool = False,
) -> dict:
    """把一份补丁合并进 state（就地修改），返回本轮实际发生了什么。

    非法/越权操作不会静默丢弃：写入 state["rejected"] 并随事件广播，
    前端在「被拒补丁」里能看到原因——透明优先于好看。
    """
    state.update(ensure_state(state))
    effects: dict[str, Any] = {
        "opened": [],
        "revised": [],
        "withdrawn": [],
        "closed": [],
        "consensus": [],
        "changes": [],
        "rejected": [],
        "next_speaker": None,
        "agenda": [],
    }
    if not isinstance(patch, dict):
        return effects

    # ---- 决策 ----
    for raw in _items(patch.get("decisions")):
        op = _text(raw.get("op"), 20).lower()
        did = _text(raw.get("id"), 12)
        text = _text(raw.get("text"), 600)
        rationale = _text(raw.get("rationale"), 400)
        existing = state["decisions"].get(did) if did else None
        if not op:
            op = "revise" if existing else "add"
        if op == "add":
            if not text:
                _reject(state, effects, seq=seq, by=speaker_name, op="decision.add", reason="决策缺少正文")
                continue
            if not did or did in state["decisions"] or not did.startswith("D"):
                did = _next_id(state, "D")
            state["decisions"][did] = {
                "id": did,
                "text": text,
                "status": "proposed",
                "rationale": rationale,
                "owner": speaker_role,
                "owner_name": speaker_name,
                "seq": seq,
                "updated_seq": seq,
                "version": 1,
                "frozen": False,
                "accepted_by": "",
                "history": [{"seq": seq, "op": "add", "text": text, "status": "proposed", "by": speaker_name}],
            }
            effects["opened"].append({"kind": "decision", "id": did, "text": text})
            continue
        d = state["decisions"].get(did)
        if d is None:
            _reject(state, effects, seq=seq, by=speaker_name, op=f"decision.{op}",
                    reason=f"决策 {did or '?'} 不存在")
            continue
        if d.get("frozen") and op in ("revise", "withdraw", "reject"):
            _reject(state, effects, seq=seq, by=speaker_name, op=f"decision.{op}",
                    reason=f"决策 {did} 已被人工冻结，本轮无法{('修订' if op == 'revise' else '撤回')}")
            continue
        if op == "revise":
            if not text:
                _reject(state, effects, seq=seq, by=speaker_name, op="decision.revise", reason="修订缺少新正文")
                continue
            changed = text != d["text"]
            d["text"] = text
            d["version"] = int(d.get("version", 1)) + 1
            d["updated_seq"] = seq
            d["rationale"] = rationale or d.get("rationale", "")
            d["history"].append({"seq": seq, "op": "revise", "text": text,
                                 "status": d.get("status", "proposed"), "by": speaker_name})
            if changed:
                state["revisions"] = int(state.get("revisions", 0)) + 1
                effects["revised"].append({"id": did, "text": text, "version": d["version"]})
        elif op == "withdraw":
            d["status"] = "withdrawn"
            d["updated_seq"] = seq
            d["history"].append({"seq": seq, "op": "withdraw", "text": d["text"],
                                 "status": "withdrawn", "by": speaker_name})
            state["withdrawals"] = int(state.get("withdrawals", 0)) + 1
            effects["withdrawn"].append({"id": did, "text": d["text"]})
        elif op in ("accept", "reject", "freeze"):
            if not is_human:
                _reject(state, effects, seq=seq, by=speaker_name, op=f"decision.{op}",
                        reason="采纳 / 否决 / 冻结只能由人操作")
                continue
            d["status"] = {"accept": "accepted", "reject": "rejected", "freeze": d.get("status", "proposed")}[op]
            d["frozen"] = op == "freeze" or d.get("frozen", False)
            d["updated_seq"] = seq
            d["history"].append({"seq": seq, "op": op, "text": d["text"],
                                 "status": d["status"], "by": speaker_name})
        else:
            _reject(state, effects, seq=seq, by=speaker_name, op=f"decision.{op}", reason="未知的决策操作")

    # ---- 问题 ----
    for raw in _items(patch.get("questions")):
        op = _text(raw.get("op"), 20).lower() or "open"
        qid = _text(raw.get("id"), 12)
        text = _text(raw.get("text"), 400)
        existing = state["questions"].get(qid) if qid else None
        if op == "open":
            if not text:
                _reject(state, effects, seq=seq, by=speaker_name, op="question.open", reason="问题缺少正文")
                continue
            if not qid or qid in state["questions"] or not qid.startswith("Q"):
                qid = _next_id(state, "Q")
            state["questions"][qid] = {
                "id": qid, "text": text, "status": "open", "opened_seq": seq,
                "closed_seq": None, "resolution": "", "by": speaker_name,
            }
            effects["opened"].append({"kind": "question", "id": qid, "text": text})
        elif op == "close":
            q = state["questions"].get(qid)
            if q is None:
                _reject(state, effects, seq=seq, by=speaker_name, op="question.close", reason=f"问题 {qid or '?'} 不存在")
                continue
            q["status"] = "closed"
            q["closed_seq"] = seq
            q["resolution"] = _text(raw.get("resolution"), 400)
            effects["closed"].append({"kind": "question", "id": qid, "text": q["text"],
                                      "resolution": q["resolution"]})
        elif existing is None:
            _reject(state, effects, seq=seq, by=speaker_name, op=f"question.{op}", reason="未知的问题操作")

    # ---- 分歧 ----
    for raw in _items(patch.get("conflicts")):
        op = _text(raw.get("op"), 20).lower() or "open"
        cid = _text(raw.get("id"), 12)
        text = _text(raw.get("text"), 400)
        if op == "open":
            if not text:
                _reject(state, effects, seq=seq, by=speaker_name, op="conflict.open", reason="分歧缺少正文")
                continue
            severity = _text(raw.get("severity"), 12).lower()
            if severity not in SEVERITIES:
                severity = "major"
            if not cid or cid in state["conflicts"] or not cid.startswith("C"):
                cid = _next_id(state, "C")
            state["conflicts"][cid] = {
                "id": cid, "text": text, "severity": severity, "status": "open",
                "with_role": _text(raw.get("with"), 80), "opened_seq": seq,
                "closed_seq": None, "resolution": "", "by": speaker_name,
            }
            effects["opened"].append({"kind": "conflict", "id": cid, "text": text, "severity": severity})
        elif op == "close":
            c = state["conflicts"].get(cid)
            if c is None:
                _reject(state, effects, seq=seq, by=speaker_name, op="conflict.close", reason=f"分歧 {cid or '?'} 不存在")
                continue
            c["status"] = "closed"
            c["closed_seq"] = seq
            c["resolution"] = _text(raw.get("resolution"), 400)
            effects["closed"].append({"kind": "conflict", "id": cid, "text": c["text"],
                                      "resolution": c["resolution"]})
        elif not cid:
            _reject(state, effects, seq=seq, by=speaker_name, op=f"conflict.{op}", reason="未知的分歧操作")

    # ---- 共识（引用决策时可以把决策推进为 accepted）----
    for raw in _items(patch.get("consensus")):
        text = _text(raw.get("text"), 400)
        if not text:
            continue
        sid = _text(raw.get("id"), 12)
        if not sid or sid in state["consensus"] or not sid.startswith("S"):
            sid = _next_id(state, "S")
        ref = _text(raw.get("ref"), 12)
        state["consensus"][sid] = {"id": sid, "text": text, "seq": seq, "by": speaker_name, "ref": ref}
        effects["consensus"].append({"id": sid, "text": text, "ref": ref})
        target = state["decisions"].get(ref) if ref else None
        if target is not None and not target.get("frozen") and target.get("status") != "accepted":
            target["status"] = "accepted"
            target["accepted_by"] = f"consensus:{sid}"
            target["updated_seq"] = seq
            target["history"].append({"seq": seq, "op": "accept_via_consensus", "text": target["text"],
                                      "status": "accepted", "by": speaker_name})

    # ---- 变更时间轴 ----
    for raw in _items(patch.get("changes")):
        summary = _text(raw.get("summary"), 300)
        if not summary:
            continue
        kind = _text(raw.get("kind"), 20).lower()
        if kind not in CHANGE_KINDS:
            kind = "idea"
        entry = {"seq": seq, "kind": kind, "summary": summary, "ref": _text(raw.get("ref"), 12),
                 "by": speaker_name}
        state["changes"] = (state["changes"] + [entry])[-200:]
        effects["changes"].append(entry)

    # ---- 主持人议程 / 点名 ----
    agenda = patch.get("agenda")
    if isinstance(agenda, list):
        state["agenda"] = [_text(item, 160) for item in agenda if _text(item, 160)][:5]
        effects["agenda"] = list(state["agenda"])
    nxt = _text(patch.get("next_speaker"), 80)
    if nxt:
        effects["next_speaker"] = nxt

    state["version"] = int(state.get("version", 0)) + 1
    return effects


# ------------------------------------------------------------------ 指标


def _counts(state: dict) -> dict:
    decisions = list(state["decisions"].values())
    questions = list(state["questions"].values())
    conflicts = list(state["conflicts"].values())
    by_sev = {sev: 0 for sev in SEVERITIES}
    for c in conflicts:
        if c.get("status") == "open":
            by_sev[c.get("severity", "major")] += 1
    return {
        "decisions_total": len(decisions),
        "decisions_accepted": sum(1 for d in decisions if d.get("status") == "accepted"),
        "decisions_proposed": sum(1 for d in decisions if d.get("status") == "proposed"),
        "decisions_rejected": sum(1 for d in decisions if d.get("status") == "rejected"),
        "decisions_withdrawn": sum(1 for d in decisions if d.get("status") == "withdrawn"),
        "decisions_frozen": sum(1 for d in decisions if d.get("frozen")),
        "questions_open": sum(1 for q in questions if q.get("status") == "open"),
        "questions_closed": sum(1 for q in questions if q.get("status") == "closed"),
        "conflicts_open": sum(1 for c in conflicts if c.get("status") == "open"),
        "conflicts_closed": sum(1 for c in conflicts if c.get("status") == "closed"),
        "severity": by_sev,
        "consensus": len(state["consensus"]),
        "revisions": int(state.get("revisions", 0)),
        "withdrawals": int(state.get("withdrawals", 0)),
        "rejected_patches": len(state["rejected"]),
    }


def _r(value: float) -> float:
    return round(float(value), 3)


def compute_metrics(
    state: dict,
    *,
    turns: int = 0,
    max_turns: int = 0,
    tokens: int = 0,
    budget: int = 0,
    elapsed_s: float = 0.0,
    prev: dict | None = None,
) -> dict:
    state = ensure_state(state)
    c = _counts(state)
    total = c["decisions_total"]
    volatility = _r((c["revisions"] + c["withdrawals"]) / total) if total else 0.0
    coverage_den = c["consensus"] + c["questions_open"] + c["conflicts_open"]
    coverage = _r(c["consensus"] / coverage_den) if coverage_den else 0.0
    pressure = (
        c["questions_open"]
        + 3 * c["severity"]["blocker"]
        + 2 * c["severity"]["major"]
        + 1 * c["severity"]["minor"]
    )
    settled = (
        c["decisions_accepted"] + c["decisions_rejected"] + c["decisions_withdrawn"]
        + c["questions_closed"] + c["conflicts_closed"] + c["consensus"]
    )
    agenda_items = settled + pressure + c["decisions_proposed"]
    settle_ratio = _r(settled / agenda_items) if agenda_items else 0.0
    convergence = _r(0.45 * coverage + 0.35 * settle_ratio + 0.20 * (1 - min(1.0, volatility)))
    prev_value = None
    if isinstance(prev, dict):
        prev_value = (prev.get("convergence") or {}).get("value")
    stability = None
    if isinstance(prev_value, (int, float)):
        stability = _r(1 - abs(convergence - float(prev_value)))
    budget_pct = _r(tokens / budget) if budget else 0.0
    turns_pct = _r(turns / max_turns) if max_turns else 0.0

    metrics = {
        "decisions": {
            "total": total,
            "accepted": c["decisions_accepted"],
            "proposed": c["decisions_proposed"],
            "rejected": c["decisions_rejected"],
            "withdrawn": c["decisions_withdrawn"],
            "frozen": c["decisions_frozen"],
            "formula": "按状态计数：accepted / proposed / rejected / withdrawn / frozen",
        },
        "questions": {
            "open": c["questions_open"],
            "closed": c["questions_closed"],
            "formula": "按 status 计数",
        },
        "conflicts": {
            "open": c["conflicts_open"],
            "closed": c["conflicts_closed"],
            "severity": c["severity"],
            "formula": "open 仅统计 status=open；severity 分 blocker / major / minor",
        },
        "consensus": {"total": c["consensus"], "formula": "共识条目数（S 编号）"},
        "volatility": {
            "value": volatility,
            "revisions": c["revisions"],
            "withdrawals": c["withdrawals"],
            "decisions": total,
            "formula": "(修订次数 + 撤回次数) ÷ 决策总数",
        },
        "coverage": {
            "value": coverage,
            "consensus": c["consensus"],
            "open_questions": c["questions_open"],
            "open_conflicts": c["conflicts_open"],
            "formula": "共识数 ÷ (共识数 + 未决问题数 + 未决分歧数)",
        },
        "pressure": {
            "value": pressure,
            "questions": c["questions_open"],
            "blocker": c["severity"]["blocker"],
            "major": c["severity"]["major"],
            "minor": c["severity"]["minor"],
            "formula": "未决问题 + 3×blocker + 2×major + 1×minor",
        },
        "settled": {
            "value": settled,
            "ratio": settle_ratio,
            "agenda": agenda_items,
            "formula": "已定(accepted+rejected+withdrawn+已关问题+已关分歧+共识) ÷ (已定 + 压力 + 待定决策)",
        },
        "convergence": {
            "value": convergence,
            "stability": stability,
            "formula": "0.45×覆盖率 + 0.35×已定比例 + 0.20×(1 − volatility)",
        },
        "progress": {
            "turns": turns,
            "max_turns": max_turns,
            "turns_pct": turns_pct,
            "tokens": tokens,
            "budget": budget,
            "budget_pct": budget_pct,
            "elapsed_s": round(elapsed_s, 1),
            "formula": "轮次与 token 用量由服务端累计，与模型无关",
        },
        "rejected_patches": c["rejected_patches"],
        "computed_at": None,
    }
    return metrics


def stage_for(metrics: dict, turns: int) -> str:
    """阶段只用于叙述，不参与任何指标计算。"""
    conv = (metrics.get("convergence") or {}).get("value", 0)
    pressure = (metrics.get("pressure") or {}).get("value", 0)
    open_conflicts = (metrics.get("conflicts") or {}).get("open", 0)
    open_questions = (metrics.get("questions") or {}).get("open", 0)
    if turns <= 1:
        return "opening"
    if open_conflicts > 0:
        return "debate"
    if conv >= 0.7 and open_questions == 0 and pressure == 0:
        return "converge"
    return "explore"


# ------------------------------------------------------------------ 摘要与差异


def state_digest(state: dict, *, max_items: int = 10) -> str:
    """给模型的「当前状态」摘要：只列编号与一句话，不列历史。"""
    state = ensure_state(state)
    lines: list[str] = []
    decisions = sorted(state["decisions"].values(), key=lambda d: int(str(d["id"])[1:]) if str(d["id"])[1:].isdigit() else 0)
    if decisions:
        lines.append("### 决策")
        for d in decisions[-max_items:]:
            flag = "（已冻结）" if d.get("frozen") else ""
            lines.append(f"- {d['id']} [{d.get('status')}]{flag} {d['text']}")
    if state["consensus"]:
        lines.append("### 共识")
        for s in list(state["consensus"].values())[-max_items:]:
            ref = f" → {s['ref']}" if s.get("ref") else ""
            lines.append(f"- {s['id']}{ref} {s['text']}")
    open_questions = [q for q in state["questions"].values() if q.get("status") == "open"]
    if open_questions:
        lines.append("### 未决问题")
        for q in open_questions[-max_items:]:
            lines.append(f"- {q['id']} {q['text']}")
    open_conflicts = [c for c in state["conflicts"].values() if c.get("status") == "open"]
    if open_conflicts:
        lines.append("### 未决分歧")
        for c in open_conflicts[-max_items:]:
            lines.append(f"- {c['id']} [{c.get('severity')}] {c['text']}")
    if state["agenda"]:
        lines.append("### 主持人给的议程")
        lines.extend(f"- {item}" for item in state["agenda"][:5])
    if not lines:
        lines.append("（还没有任何决策、共识或未决项，会议刚开始）")
    return "\n".join(lines)


def diff_states(before: dict, after: dict) -> dict:
    """两次快照的差异：给演变图的「状态 diff」用。"""
    before = ensure_state(before)
    after = ensure_state(after)
    out: dict[str, list] = {"decisions": [], "questions": [], "conflicts": [], "consensus": []}
    for key, prefix in (("decisions", "决策"), ("questions", "问题"),
                        ("conflicts", "分歧"), ("consensus", "共识")):
        old = before[key]
        new = after[key]
        for item_id, item in new.items():
            if item_id not in old:
                out[key].append({"op": "add", "id": item_id, "text": item.get("text", ""),
                                 "status": item.get("status", "")})
            else:
                prev = old[item_id]
                if (prev.get("text") or "") != (item.get("text") or ""):
                    out[key].append({"op": "revise", "id": item_id, "before": prev.get("text", ""),
                                     "after": item.get("text", ""), "status": item.get("status", "")})
                elif prev.get("status") != item.get("status"):
                    out[key].append({"op": "status", "id": item_id,
                                     "before": prev.get("status", ""), "after": item.get("status", ""),
                                     "text": item.get("text", "")})
        for item_id, item in old.items():
            if item_id not in new:
                out[key].append({"op": "remove", "id": item_id, "text": item.get("text", "")})
    out["changes"] = list(after["changes"])[-20:]
    out["agenda"] = list(after["agenda"])
    return out


def line_diff(before: str, after: str) -> list[dict]:
    """行级 diff：不做语法分析，只把文本变化逐行标出来。"""
    old_lines = (before or "").splitlines()
    new_lines = (after or "").splitlines()
    diff = difflib.unified_diff(old_lines, new_lines, lineterm="", n=2)
    rows: list[dict] = []
    for line in diff:
        if line.startswith("---") or line.startswith("+++"):
            continue
        if line.startswith("@@"):
            rows.append({"type": "hunk", "text": line})
        elif line.startswith("+"):
            rows.append({"type": "add", "text": line[1:]})
        elif line.startswith("-"):
            rows.append({"type": "del", "text": line[1:]})
        else:
            rows.append({"type": "ctx", "text": line[1:]})
    return rows
