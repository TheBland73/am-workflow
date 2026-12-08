"""state：从 review.py 切出的state。"""


from app.artifacts.store import parse_front_matter, read_artifact
from app.conversation.builder import Segment
from app.engine.runners import NodeFailureError
from app.meeting import render, review_rules, store
from app.meeting.calls import meeting_input_budget

from .constants import MODE_NAMES


# ---------------- 会议状态与账本 ----------------
def _flow(mtg) -> int:
    """评审轮次：第一次评审、每次带着反馈续开或从等待返工恢复都加一。"""
    return mtg.meeting_round()


def _issues(mtg) -> list[dict]:
    return list(mtg.state().get("issues") or [])


def _set_issues(mtg, issues: list[dict]) -> None:
    mtg.set_state(issues=issues)


def _done(mtg, step: str) -> bool:
    return (mtg.state().get("done") or {}).get(step) == _flow(mtg)


def _mark(mtg, step: str) -> None:
    done_map = dict(mtg.state().get("done") or {})
    done_map[step] = _flow(mtg)
    mtg.set_state(done=done_map)


def _by_mode(mtg, mode: str) -> list[dict]:
    return mtg.participants(mode)


def _first(mtg, mode: str, label: str) -> dict:
    rows = _by_mode(mtg, mode)
    if not rows:
        raise NodeFailureError(f"评审会议缺少{label}，无法继续", fatal=True)
    return rows[0]


def _chair(mtg) -> dict:
    return _first(mtg, "chair", "评审主席")


def _author(mtg) -> dict:
    return _first(mtg, "author", "执笔者")


def _reviewers(mtg) -> list[dict]:
    return _by_mode(mtg, "reviewer")


def _proxy(mtg) -> dict | None:
    return next(iter(_by_mode(mtg, "proxy")), None)


# 补齐评审者时的偏好顺序：工程视角先上，能挑刺的排前面。
_FILL_ORDER = ("dev", "design", "task_breaker", "qa", "security", "ops_cost",
               "architect", "business", "ux")


def _fill_reviewers(library: dict, reviewers: list[dict], *, taken: set[str],
                    limit: int, minimum: int) -> list[dict]:
    """评审者不够时按角色库补齐，凑到 minimum（有 limit 就封顶）。"""
    picked = {row["role_key"] for row in reviewers}
    room = (limit - len(reviewers)) if limit else max(minimum, len(reviewers) + 1) - len(reviewers)
    if room <= 0:
        return reviewers

    def rank(key: str) -> tuple[int, str]:
        return (_FILL_ORDER.index(key) if key in _FILL_ORDER else len(_FILL_ORDER), key)

    candidates = [row for row in library.values()
                  if row["role_key"] not in picked and row["role_key"] not in taken
                  and "review" in ((row.get("meta") or {}).get("meeting_roles") or [])]
    for row in sorted(candidates, key=lambda item: rank(item["role_key"]))[:room]:
        reviewers.append({"role_key": row["role_key"], "display_name": row["name"],
                          "mode": "reviewer", "system_prompt": row["system_prompt"],
                          "model_id": None})
    return reviewers


def _discussion(mtg) -> dict | None:
    return store.latest_meeting(mtg.run_id, "discussion")


def _ledger_points(mtg) -> list[dict]:
    meeting = _discussion(mtg)
    return store.list_decision_points(meeting["id"]) if meeting else []


def _proposal_body(mtg) -> str:
    raw = read_artifact(mtg.run_id, "proposal")
    return parse_front_matter(raw)[1].strip() if raw else ""


def _ledger_snapshot(mtg) -> dict:
    return {point["index"]: {"status": point["status"], "conclusion": point["conclusion"]}
            for point in _ledger_points(mtg)}


def _changed_points(mtg) -> list[str]:
    snapshot = dict(mtg.state().get("ledger_snapshot") or {})
    if not snapshot:
        return []
    changed = []
    for point in _ledger_points(mtg):
        before = snapshot.get(point["index"])
        if before and (before.get("status") != point["status"]
                       or before.get("conclusion") != point["conclusion"]):
            changed.append(f"- {point['index']} {point.get('title') or ''}："
                           f"{render.STATUS_NAMES.get(before.get('status'), before.get('status'))}"
                           f"/{before.get('conclusion') or '—'} → "
                           f"{render.STATUS_NAMES.get(point['status'], point['status'])}"
                           f"/{point.get('conclusion') or '—'}")
    return changed


def _round_issues(mtg) -> list[dict]:
    return [issue for issue in _issues(mtg) if int(issue.get("round") or 0) < _flow(mtg)]


def _charter_dict(mtg, *, include_proposal: bool = True) -> dict:
    state = mtg.state()
    sections: list[dict] = []
    if include_proposal:
        sections.append({"title": "被评审的建设方案", "text": _proposal_body(mtg)})
    sections.append({
        "title": "决策点账本",
        "text": render.ledger_text(_ledger_points(mtg), round_no=_flow(mtg),
                                   budget=10 ** 9).rstrip()})
    if _flow(mtg) > 1:
        lines = []
        for issue in _round_issues(mtg):
            if issue.get("category") != "decision":
                continue
            state_text = "仍然成立" if issue.get("standing", True) else "已处理"
            lines.append(f"- {issue['id']} [{issue.get('location') or '—'}] "
                         f"{review_rules.SEVERITY_NAMES[issue['severity']]}："
                         f"{issue.get('problem')}（{state_text}；"
                         f"{issue.get('disposition') or '—'}）")
        sections.append({"title": "上一轮的决策级意见与处理情况",
                         "text": "\n".join(lines) or "（无）"})
        changed = _changed_points(mtg)
        sections.append({"title": "改动的决策点", "text": "\n".join(changed) or "（无）"})
    sections.append({"title": "检查单",
                     "text": "\n".join(f"- {item}" for item in state.get("checklist") or [])
                     or "（无）"})
    sections.append({
        "title": "参与者",
        "text": "\n".join(f"- {row['display_name']}（{MODE_NAMES.get(row['mode'], row['mode'])}）"
                          for row in mtg.participants()) or "（无）"})
    materials, _truncated = mtg.materials()
    return {"title": "评审会议章程", "sections": sections, "materials": materials}


def _charter(mtg, *, include_proposal: bool = True) -> list[Segment]:
    return render.charter_segments(_charter_dict(mtg, include_proposal=include_proposal),
                                   input_budget=meeting_input_budget(mtg))


def _idea_segments(mtg) -> list[Segment]:
    """先写要点时用的想法与简报：这次调用读它们与账本，不读方案。"""
    segments = []
    idea = (mtg.ctx.idea or "").strip()
    if idea:
        segments.append(Segment("append", f"## 想法原文\n{idea}", name="想法"))
    discussion = _discussion(mtg)
    brief = str((discussion["state"] if discussion else {}).get("brief") or "").strip()
    if brief:
        segments.append(Segment("append", f"## 想法简报\n{brief}", name="简报"))
    return segments


def _finish_step(mtg, step: str, **changes) -> None:
    """把这一步的产物与完成标记一次写完：崩溃重试不会把同一批意见写两遍。"""
    done_map = dict(mtg.state().get("done") or {})
    done_map[step] = _flow(mtg)
    mtg.set_state(done=done_map, **changes)


def _add_issues(mtg, rows: list[dict], *, origin: str, round_no: int) -> list[dict]:
    """把一批原始意见规范化、编号；返回写完的整份列表，由调用方与完成标记一起落盘。

    追加前按（轮次、出处、位置、问题）签名去重：崩溃重入按已落盘的发言重跑入账时，
    同一批意见不会以新编号重复入账。
    """
    issues = _issues(mtg)
    signatures = {(issue.get("round"), issue.get("origin"), issue.get("location"),
                   issue.get("problem")) for issue in issues}
    numbers = [int(issue["id"][1:]) for issue in issues
               if str(issue.get("id", "")).startswith("I") and str(issue.get("id"))[1:].isdigit()]
    number = max(numbers, default=0) + 1
    for raw in rows:
        normalized = review_rules.normalize_issue(raw)
        signature = (round_no, origin, normalized.get("location"), normalized.get("problem"))
        if signature in signatures:
            continue
        signatures.add(signature)
        issue_id = f"I{number}"
        number += 1
        issues.append({
            **normalized, "id": issue_id,
            "raised_by": list(raw.get("raised_by") or []),
            "disputed": bool(raw.get("disputed")),
            "standing": True, "accepted": None, "response": "", "disposition": "",
            "origin": origin, "round": round_no, "dissent": ""})
    return issues


def _update_issue(mtg, issue_id: str, **fields) -> None:
    issues = _issues(mtg)
    for issue in issues:
        if issue["id"] == issue_id:
            issue.update(fields)
    _set_issues(mtg, issues)


def _targets(mtg, predicate) -> list[dict]:
    return [issue for issue in _issues(mtg) if predicate(issue)]


def _issue_states(targets: list[dict]) -> str:
    """这组意见当前的处置状态：同一步骤重跑前与重跑后状态不同，键也必须不同。"""
    return "|".join(f"{row['id']}={row.get('disposition') or ''}"
                    for row in sorted(targets, key=lambda row: str(row["id"])))


def _step_key(step: str, mtg, ids: list[str], *, extra: str = "") -> str:
    """同一步骤、同一轮、同一组意见（同一状态）共用一个键：据此找回已落盘的发言。"""
    return f"{step}:{_flow(mtg)}:{','.join(sorted(ids))}:{extra}"


def _speaker_for(mtg, issue: dict) -> dict | None:
    """这条意见的提出者：按 raised_by 里的显示名找评审者，找不到就用第一名评审者。"""
    names = set(issue.get("raised_by") or [])
    for reviewer in _reviewers(mtg):
        if reviewer["display_name"] in names:
            return reviewer
    reviewers = _reviewers(mtg)
    return reviewers[0] if reviewers else None


def _patch_round(mtg, step: str) -> None:
    """这一步没有状态产物，只记完成标记。"""
    _mark(mtg, step)

