"""分歧裁决。"""

from __future__ import annotations

import json
import re
from typing import Any

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult

from .issue_normalize import (
    _STANCE_CN,
    _fail,
    _refs,
    _text,
    _unique,
)


def _load_dispute(rc: RoleContext) -> Any:
    """取争议内容：config 里的结构化对象优先，其次按名字读证据目录，最后兜底当纯文本。"""
    raw = rc.cfg("dispute")
    if isinstance(raw, (dict, list)):
        return raw
    name = str(rc.cfg("dispute_evidence") or (raw if isinstance(raw, str) else "") or "")
    if name:
        stored = support.load_evidence(rc.run_id, name)
        if stored is not None:
            return stored
    if isinstance(raw, str) and raw.strip():
        return {"text": raw}
    return None

def _infer_stance(text: str) -> str:
    lowered = str(text or "").lower()
    if any(word in lowered for word in ("驳回", "不通过", "阻塞", "返工", "block", "fail", "reject")):
        return "block"
    if any(word in lowered for word in ("通过", "同意", "接受", "pass", "accept", "approve")):
        return "pass"
    return "unknown"

def _side_view(item: Any, index: int) -> dict:
    """把一方的主张收敛成 {name, stance, claim, targets}，结构容错。"""
    if isinstance(item, str):
        return {
            "name": f"第{index}方", "stance": _infer_stance(item),
            "claim": _text(item, 1200), "targets": [],
        }
    if not isinstance(item, dict):
        return {"name": f"第{index}方", "stance": "unknown", "claim": _text(item, 1200), "targets": []}
    targets = item.get("targets") or item.get("task_uids") or item.get("rework") or []
    if isinstance(targets, str):
        targets = [targets]
    claim = (
        item.get("claim") or item.get("summary") or item.get("opinion")
        or item.get("message") or item.get("conclusion") or json.dumps(item, ensure_ascii=False)
    )
    stance = str(item.get("verdict") or item.get("stance") or item.get("conclusion") or "")
    return {
        "name": str(item.get("name") or item.get("role") or item.get("side") or f"第{index}方"),
        "stance": _infer_stance(stance + " " + str(claim)),
        "claim": _text(claim, 1200),
        "targets": _unique([str(value) for value in targets or [] if value]),
    }

def _dispute_sides(payload: Any) -> list[dict]:
    """从任意常见结构里抽两方以上：{"a","b"} / {"sides":[...]} / [ ... ] 都认。"""
    candidates: list[Any] = []
    if isinstance(payload, list):
        candidates = list(payload)
    elif isinstance(payload, dict):
        for key in ("a", "b", "A", "B", "left", "right", "side_a", "side_b", "proposal", "objection"):
            if key in payload and payload[key] not in (None, "", [], {}):
                candidates.append(payload[key])
        if len(candidates) < 2:
            for key in ("sides", "parties", "positions", "items", "arguments"):
                value = payload.get(key)
                if isinstance(value, list):
                    candidates = list(value)
                    break
                if isinstance(value, dict):
                    candidates = list(value.values())
                    break
        if len(candidates) < 2 and isinstance(payload.get("text"), str):
            candidates = []
    return [_side_view(item, index) for index, item in enumerate(candidates[:4], start=1)]

def _side_score(side: dict) -> int:
    """论据强度：可定位引用数与返工目标数。谁说得能落地，就听谁的。"""
    return len(_refs(side["claim"])) + 2 * len(side["targets"])

def _rework_of(side: dict) -> list[str]:
    """一方能带来的返工项：只有「驳回/未表态」的一方才会给出返工目标。

    「通过」的一方哪怕在文本里点了任务号，那也是它认可的交付物，不该被当成返工。
    """
    if side["stance"] == "pass":
        return []
    return _unique(list(side["targets"]) or _tids(side["claim"]))

def _tids(text: str) -> list[str]:
    return _unique([match.group(0) for match in re.finditer(r"\bT(?:[-._]?\d+)+(?:\.\d+)*\b", text or "")])

async def arbiter_handler(rc: RoleContext) -> RoleResult:
    """仲裁（rubric）：只裁争议，不引新议题。

    结构容错地取两方结论（dict / list / 证据文件），按"论据可定位优先"裁决；
    ``rationale`` 必须写清牺牲了哪一方、为什么可接受；裁出返工目标 → block + targets。
    """
    payload = _load_dispute(rc)
    sides = _dispute_sides(payload) if payload is not None else []
    if len(sides) < 2:
        return _fail(
            "没有争议可裁：需要两方结论（config.dispute 或 support.load_evidence 取到的证据）",
            details={"dispute": payload if isinstance(payload, (dict, list)) else _text(payload, 400)},
        )

    first, second = sides[0], sides[1]
    score_a, score_b = _side_score(first), _side_score(second)
    refs_a, refs_b = _refs(first["claim"]), _refs(second["claim"])

    if score_a == score_b:
        decision = "折中"
        targets = _unique(_rework_of(first) + _rework_of(second))
        rationale = (
            f"两方论据强度相同（{first['name']} 可定位引用 {len(refs_a)} 处、"
            f"{second['name']} {len(refs_b)} 处），任一方全胜都会丢掉另一方的有效论据，故折中："
            f"保留 {first['name']} 的可定位意见与 {second['name']} 的可定位意见，"
            f"牺牲双方「互相否定」的部分——被牺牲的主张没有落到具体文件/任务号，"
            f"无法变成可验收的返工项，接受这个牺牲因为它不产生可执行工作。"
        )
        sacrificed = f"{first['name']} 与 {second['name']} 的绝对主张"
    else:
        winner, loser = (first, second) if score_a > score_b else (second, first)
        winner_refs = refs_a if score_a > score_b else refs_b
        loser_refs = refs_b if score_a > score_b else refs_a
        decision = f"采纳 {winner['name']}（{_STANCE_CN.get(winner['stance'], winner['stance'])}）"
        targets = _rework_of(winner)
        if winner["stance"] == "block" and not targets:
            targets = _tids(winner["claim"])
        rationale = (
            f"采纳 {winner['name']}：其主张含 {len(winner_refs)} 处可定位引用"
            f"（{('、'.join(winner_refs[:4]) or '任务号缺失')}），能落成返工项；"
            f"牺牲 {loser['name']} 的主张（{_text(loser['claim'], 120)}），"
            f"因为它只有 {len(loser_refs)} 处可定位引用，"
            f"按「论据可定位优先」规则无法验收，继续争执只会拖长回路而不产生可执行改动。"
        )
        sacrificed = loser["name"]

    route_to = _unique([str(value) for value in targets if value])
    verdict = "block" if route_to else "pass"
    summary = (
        f"裁决：{decision}；牺牲 {sacrificed}；"
        + (f"返工目标 {len(route_to)} 个（{'、'.join(route_to[:6])}）" if route_to else "无需返工")
    )
    return RoleResult(
        verdict=verdict,
        summary=summary,
        blocking=len(route_to),
        targets=route_to,
        evidences={
            "decision": decision,
            "rationale": rationale,
            "route_to": route_to,
            "sides": sides,
        },
        metrics={
            "sides": float(len(sides)),
            "score_gap": float(abs(score_a - score_b)),
            "rework_targets": float(len(route_to)),
        },
        details={"sacrificed": sacrificed, "score_a": score_a, "score_b": score_b,
                 "refs_a": refs_a, "refs_b": refs_b},
    )
