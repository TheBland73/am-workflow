import hashlib
import json
import os
import re
import tempfile
from collections.abc import Mapping
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from . import models as _m
from . import prompts as _p
from . import report as _r
from . import rules as _ru

_Err, _Immut = _m.EvaluationContractError, _m.ImmutabilityError
_SCHEMA, _SEATS = _m.SCHEMA_VERSIONS, _m.EVALUATION_SEATS
_canon, _chash, _validate = _m.canonical_hash, _m.content_hash, _m.validate_record
_render, _review_ok = _r.render_evaluation_report, _ru.validate_review_against_request
_decide, _build_rr = _ru.decide_round, _ru.build_revision_request
_jd = partial(json.dumps, ensure_ascii=False, sort_keys=True)
CYCLE_ID, PROPOSAL_ID = "ecycle-0001", "proposal-0001"
_EVAL_RE, _HD_RE = re.compile(r"eval-\d{4}"), re.compile(r"hd-(\d{4})\.json")
_PROP_RE = re.compile(r"^proposal-(\d{4})-r([1-9]\d*)\.md$")
_ACC_RE = re.compile(r"^acceptance-(\d{4})\.json$")


def _req(ok, message):
    if not ok:
        raise _Err(message)


def _wbytes(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as h:
            h.write(data)
            h.flush()
            os.fsync(h.fileno())
        for _ in range(3):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                pass
        os.replace(tmp, path)
    finally:
        os.path.exists(tmp) and os.unlink(tmp)


def _rj(path, label="记录"):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise _Err(f"{label} 无法读取或非法 JSON：{path}") from exc
    _req(isinstance(value, dict), f"{label} 必须是 JSON 对象：{path}")
    return value


def _read(path, kind):
    return (_validate(kind, rec := _rj(path, kind)), rec)[1]


def _wj(path, value, label):
    if path.exists():
        old = _rj(path, label)
        _req(_canon(old) == _canon(value), f"{label} 内容冲突：{path}")
        return old
    _wbytes(path, _jd(value).encode())
    return value


def _wt(path, text, label):
    if path.exists():
        old = path.read_text(encoding="utf-8")
        _req(_chash(old) == _chash(text), f"{label} 内容冲突：{path}")
        return old
    _wbytes(path, text.encode())
    return text


_DRAFT_SCHEMA = "se.evaluation.author-draft.v1"
_DRAFT_KEYS = frozenset(
    "schema_version evaluation_id cycle_id round_no new_revision_id parent_revision_id "
    "parent_content_hash human_decision_id author_revision_chunk_chars parts".split()
)
_AUTHOR_HEADINGS = ("## Context", "## Proposed Solution", "## ROI", "## 决策依据")


def _author_fragments(text, limit):
    """Split a long proposal into deterministic provider-sized fragments."""
    normal = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normal.splitlines(keepends=True)
    starts = [(i, line.strip()) for i, line in enumerate(lines) if line.strip() in _AUTHOR_HEADINGS]
    _req(
        len(starts) == 4 and {h for _, h in starts} == set(_AUTHOR_HEADINGS), "长方案必需标题不完整"
    )
    prefix, sections = "".join(lines[: starts[0][0]]), []
    for pos, (line_no, heading) in enumerate(starts):
        end_line = starts[pos + 1][0] if pos + 1 < len(starts) else len(lines)
        body = "".join(lines[line_no + 1 : end_line])
        _req(bool(body.strip()), f"长方案章节正文为空：{heading}")
        cut = 0
        while cut < len(body):
            end = min(cut + limit, len(body))
            if end < len(body):
                for sep in ("\n\n", "\n", " "):
                    found = body.rfind(sep, cut, end)
                    while found >= cut and not body[cut : found + len(sep)].strip():
                        found = body.rfind(sep, cut, found)
                    if found >= cut:
                        end = found + len(sep)
                        break
                _req(bool(body[cut:end].strip()), f"长方案片段为空：{heading}")
            sections.append((heading, body[cut:end]))
            cut = end
    _req(len(sections) > 1 and all(bool(piece.strip()) for _, piece in sections), "长方案分段不足")
    return prefix, sections


def _load_author_draft(path, header, fragments):
    """Validate an existing draft against the current revision inputs."""
    if not path.exists():
        return []
    draft = _rj(path, "作者分段草稿")
    _req(isinstance(draft, Mapping) and set(draft) == _DRAFT_KEYS, "作者分段草稿字段非法")
    _req(
        all(_canon(draft[key]) == _canon(value) for key, value in header.items()),
        "作者分段草稿绑定不一致",
    )
    parts = draft["parts"]
    _req(isinstance(parts, list) and 1 <= len(parts) <= len(fragments), "作者分段草稿片段数非法")
    limit = header["author_revision_chunk_chars"]
    for index, (saved, (heading, original)) in enumerate(zip(parts, fragments), 1):
        content = saved.get("content") if isinstance(saved, Mapping) else None
        want = {
            "part_no": index,
            "part_total": len(fragments),
            "heading": heading,
            "original_hash": _chash(original),
            "content": content,
        }
        ok = type(content) is str and bool(content.strip()) and len(content) <= limit
        _req(ok and _canon(saved) == _canon(want), "作者分段草稿片段校验失败")
    return list(parts)


def _assemble_author_draft(prefix, fragments, parts):
    _req(len(parts) == len(fragments), "作者分段草稿尚未完成")
    out, previous = [prefix], None
    for saved, (heading, _original) in zip(parts, fragments, strict=True):
        if heading != previous:
            if not out[-1].endswith("\n"):
                out.append("\n")
            out.append(f"{heading}\n")
            previous = heading
        if not out[-1].endswith("\n"):
            out.append("\n")
        out.append(saved["content"])
    return "".join(out)


def _latest_proposal_snapshot(root):
    d = root / "targets"
    ms = [_PROP_RE.fullmatch(p.name) for p in (d.iterdir() if d.is_dir() else []) if p.is_file()]
    nums = sorted(int(m.group(2)) for m in ms if m is not None)
    _req(bool(nums) and nums == list(range(1, nums[-1] + 1)), f"快照缺失/不连续：{nums}")
    rid = f"{PROPOSAL_ID}-r{nums[-1]}"
    text = (d / f"{rid}.md").read_text(encoding="utf-8")
    return nums[-1], rid, text


def load_goal_snapshot(run_dir):
    path = Path(run_dir) / "targets" / "goal.json"
    return _read(path, "goal_snapshot")


def freeze_goal_snapshot(run_dir, goal_payload):
    _validate("goal_snapshot", goal_payload)
    return _wj(Path(run_dir) / "targets" / "goal.json", dict(goal_payload), "goal")


def freeze_proposal_snapshot(run_dir, text, revision_no=1, proposal_id="proposal-0001"):
    _req(type(revision_no) is int and revision_no >= 1, "revision_no 必须是正整数")
    rid = f"{proposal_id}-r{revision_no}"
    parent = None if revision_no == 1 else f"{proposal_id}-r{revision_no - 1}"
    rec = {"schema_version": _SCHEMA["proposal_revision"], "proposal_id": proposal_id}
    rec.update(revision_id=rid, revision_no=revision_no, path=f"targets/{rid}.md")
    rec.update(content_hash=_chash(text), parent_revision_id=parent)
    _validate("proposal_revision", rec)
    _wt(Path(run_dir) / rec["path"], text, "snapshot")
    return rec


def resolve_accepted_proposal(run_dir):
    root = Path(run_dir)
    sp = root / "state.json"
    se, cur = None, None
    if sp.is_file():
        se = _rj(sp, "state.json").get("evaluation")
        ks = ("current_acceptance_id", "current_proposal_revision_id", "current_proposal_hash")
        _req(isinstance(se, Mapping) and all(k in se for k in ks), "state.evaluation 缺失")
        cur = se["current_acceptance_id"]
        _req(isinstance(cur, str) and bool(cur.strip()), "current_acceptance_id 缺失")
    adir = root / "acceptances"
    if cur is not None:
        _req(bool(re.fullmatch(r"acceptance-\d{4}", cur)), "current_acceptance_id 非法")
        path = adir / f"{cur}.json"
    else:
        paths = [p for p in adir.iterdir() if p.is_file()] if adir.is_dir() else []
        ms = [_ACC_RE.fullmatch(p.name) for p in paths]
        nums = [int(m.group(1)) for m in ms if m is not None]
        _req(bool(nums), "没有接受记录")
        path = adir / f"acceptance-{max(nums):04d}.json"
    acc = _read(path, "acceptance_record")
    _req(acc["acceptance_id"] == path.stem, "acceptance_id 与选择不符")
    no, rid, text = _latest_proposal_snapshot(root)
    digest = _chash(text)
    bind = (acc["proposal_revision_id"], acc["proposal_hash"], acc["proposal_path"])
    _req(bind == (rid, digest, f"targets/{rid}.md"), "接受记录过期或哈希不符")
    goal = load_goal_snapshot(root)
    gref = {"goal_id": goal["goal_id"], "version": _m.version_of(goal)}
    gref.update(content_hash=_canon(goal), path="targets/goal.json")
    _req(acc["goal_ref"] == gref, "goal_ref 不一致")
    if se is not None:
        ok = se["current_proposal_revision_id"] == rid and se["current_proposal_hash"] == digest
        _req(ok, "state 不一致")
    parent = None if no == 1 else f"{PROPOSAL_ID}-r{no - 1}"
    prop = {"schema_version": _SCHEMA["proposal_revision"], "proposal_id": PROPOSAL_ID}
    prop.update(revision_id=rid, revision_no=no, path=f"targets/{rid}.md")
    prop.update(content_hash=digest, parent_revision_id=parent)
    return {"acceptance": acc, "proposal": prop, "proposal_text": text, "goal": gref}


def _validate_proposal_doc(text):
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    front, sep, body = t.partition("\n---\n")
    need = ("doc_id:", "doc_status:", "version:", "depends_on:", "created_at:")
    ok = t.startswith("---\n") and bool(sep) and all(k in front for k in need)
    ok = ok and "type: proposal" in front and "author_role: pm" in front
    ls = [line.strip() for line in body.split("\n")]
    ok = ok and all(
        h in ls for h in ("## Context", "## Proposed Solution", "## ROI", "## 决策依据")
    )
    _req(ok, "proposal 文档格式非法")


def _hash(ticket):
    body = {k: v for k, v in ticket.items() if k != "input_hash"}
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _payload(result):
    ok = isinstance(result, Mapping) and result.get("ok") is True
    payload = result.get("payload") if ok else None
    return dict(payload) if isinstance(payload, Mapping) else None


def _ar_ok(ar, eid, n, rid, ids, hd=None):
    try:
        _validate("author_response", ar)
    except Exception:
        return False
    got = (ar["cycle_id"], ar["evaluation_id"], ar["round_no"], ar["proposal_revision_id"])
    ok = got == (CYCLE_ID, eid, n, rid) and ar["human_decision_id"] == hd
    return ok and {i["finding_id"] for i in ar["items"]} == set(ids)


class EvaluationRunner:
    def __init__(self, **kw):
        self.run_dir, self.dispatch = Path(kw["run_dir"]), kw["dispatch"]
        self.idea = kw.get("idea", "")
        self.gate, self.max_revisions = kw.get("gate"), kw.get("max_revisions", 2)
        self.run_id = kw.get("run_id") or (self.run_dir.name or "run")
        self.task_id, self.attempt_no = kw.get("task_id", "P-EVALUATION"), kw.get("attempt_no", 1)
        self.author_chunk_chars = kw.get("author_revision_chunk_chars", 8000)
        _req(
            type(self.author_chunk_chars) is int and self.author_chunk_chars > 0,
            "author_revision_chunk_chars 必须是正整数",
        )
        self._tries = {}

    def run_attempt(self):
        self._freeze_inputs()
        evals = self.run_dir / "evaluations"
        paths = evals.glob("eval-*") if evals.is_dir() else []
        rounds = [int(p.name[5:]) for p in paths if p.is_dir() and _EVAL_RE.fullmatch(p.name)]
        n = max(rounds) if rounds else 1
        while True:
            if n > 1 and self._round_inputs(n) is None:
                return "FAIL_CONTRACT"
            d = evals / f"eval-{n:04d}"
            r = self._resume(n, d) if (d / "decision.json").exists() else self._run_round(n, d)
            if r != "NEXT":
                return r
            n += 1

    def _freeze_inputs(self):
        freeze_goal_snapshot(self.run_dir, load_goal_snapshot(self.run_dir))
        copy_path = self.run_dir / "artifacts" / "proposal.md"
        if not list((self.run_dir / "targets").glob("proposal-*-r*.md")):
            text = copy_path.read_text(encoding="utf-8") if copy_path.is_file() else None
            _req(text is not None, "缺少初始方案 artifacts/proposal.md")
            freeze_proposal_snapshot(self.run_dir, text, 1)
            return
        no, _, latest = _latest_proposal_snapshot(self.run_dir)
        cur = copy_path.read_text(encoding="utf-8") if copy_path.is_file() else None
        if no == 1 and cur != latest:
            _wbytes(copy_path, latest.encode())

    def _findings_for_ids(self, d, req, ids):
        rdir = d / "reviews"
        paths = sorted(rdir.glob("*.json")) if rdir.is_dir() else []
        fs = [f for p in paths for f in _read(p, "review").get("findings", [])]
        fs += list(req.get("prior_blocking_findings", []))
        by = {f["id"]: f for f in fs if isinstance(f, dict) and isinstance(f.get("id"), str)}
        for fid in ids:
            f = by.get(fid)
            _req(f is not None, f"找不到阻断项：{fid}")
            _req(f["severity"] == "blocking" and f["status"] == "open", f"非 open blocking：{fid}")
        return [by[fid] for fid in ids]

    def _round_inputs(self, n):
        if n == 1:
            return [], None, None, None
        pid = f"eval-{n - 1:04d}"
        pdir = self.run_dir / "evaluations" / pid
        dec = _read(pdir / "decision.json", "decision")
        req = _read(pdir / "request.json", "evaluation_request")
        ids = dec["open_blocking_finding_ids"]
        prior = self._findings_for_ids(pdir, req, ids)
        rid = f"{PROPOSAL_ID}-r{req['proposal']['revision_no'] + 1}"
        arp = pdir / "author-response.json"
        ar = _rj(arp, "author_response") if arp.is_file() else None
        hd = self._pending_hd(pdir) if dec["outcome"] == "needs_human" else None
        exp = hd["human_decision_id"] if hd else None
        if ar is not None and not _ar_ok(ar, pid, n - 1, rid, ids, exp):
            return None
        rev = f"evaluations/{pid}/revision-request.json" if dec["outcome"] == "revise" else None
        return prior, ar, rev, f"evaluations/{pid}/author-response.json" if ar else None

    def _pending_hd(self, d):
        hd = d / "human-decisions"
        it = hd.iterdir() if hd.is_dir() else []
        files = sorted(
            ((int(m.group(1)), p) for p in it if (m := _HD_RE.fullmatch(p.name))),
            reverse=True,
        )
        if not files:
            return None
        for _no, path in files:
            rec = _read(path, "human_decision")
            _req(rec["evaluation_id"] == d.name, "人工决定 evaluation_id 不符")
            if rec["decision"] == "retry_evaluation":
                continue
            return rec if rec["decision"] == "request_revision" else None
        return None

    def _all_hd(self):
        evals = self.run_dir / "evaluations"
        paths = sorted(evals.glob("*/human-decisions/hd-*.json")) if evals.is_dir() else []
        recs = [_read(p, "human_decision") for p in paths if _HD_RE.fullmatch(p.name)]
        return sorted(recs, key=lambda r: r["human_decision_id"])

    def _review_ticket(self, eid, n, seat, req, plan_ref, seat_prior, try_no):
        prop = req["proposal"]
        target = {"proposal_revision_id": prop["revision_id"], "content_hash": prop["content_hash"]}
        bound_plan_ref = {
            "plan_id": plan_ref["plan_id"],
            "content_hash": plan_ref["content_hash"],
        }
        prior_ids = [
            item["id"]
            for item in seat_prior
            if isinstance(item, Mapping) and isinstance(item.get("id"), str)
        ]
        prompt = (
            f"想法：{self.idea.strip() or '（未提供）'}；{eid}/{CYCLE_ID} 第{n}轮；席位：{seat}\n"
            f"方案：{prop['revision_id']} content_hash={prop['content_hash']}；计划：{plan_ref['plan_id']} {plan_ref['content_hash']}\n"
            f"目标{_jd(req['goal_snapshot'])}｜旧阻断{_jd(seat_prior)}｜作者{_jd(req['author_response'])}\n"
            f"方案全文：\n{prop['full_text']}\n"
            "【输出绑定（必须逐字采用，不得沿用旧轮次或其它评价的编号）】\n"
            f'- schema_version="se.evaluation.review.v1"；status="complete"；evaluation_id="{eid}"；cycle_id="{CYCLE_ID}"；round_no={n}（整数）；seat="{seat}"；review_id="{eid}/{seat}/R{n}"\n'
            f"- target={_jd(target)}\n"
            f"- plan_ref={_jd(bound_plan_ref)}\n"
            f'- findings[].id 必须以 "{eid}/{seat}/F" 开头（两位以上数字编号，如 {eid}/{seat}/F01）；findings[].seat="{seat}"；findings[].target.revision="{prop["revision_id"]}"；findings[].status="open"\n'
            f"- prior_finding_reviews 必须恰好覆盖本席旧阻断项 id：{_jd(prior_ids)}（每项含 finding_id/resolution/reason/evidence；无旧阻断项时必须为 []，不得漏写、多写或复核其他席位）\n"
            "- 顶层字段与嵌套字段必须严格符合 REVIEW_OUTPUT_SCHEMA，不得添加未声明字段。\n"
            "仅返回符合 REVIEW_OUTPUT_SCHEMA 的 JSON 对象；只读评审，不得修改文件。"
        )
        t = {"id": f"{self.task_id}-a{self.attempt_no}-{eid}-{seat}-try{try_no}", "evidence": []}
        t.update(task_id=self.task_id, attempt_no=self.attempt_no, node_id="N_evaluation")
        t.update(role="evaluator", executor="direct", status="QUEUED", technical_try=try_no)
        t.update(evaluation_id=eid, cycle_id=CYCLE_ID, round_no=n, evaluation_seat=seat)
        t.update(target=target, plan_ref=plan_ref, prior_blocking_findings=seat_prior)
        t.update(request=req, system=_p.evaluator_system_prompt(seat), prompt=prompt)
        t.update(schema=_p.REVIEW_OUTPUT_SCHEMA, response_kind="evaluation_review", kind="doc")
        return {**t, "input_hash": _hash(t)}

    def _run_round(self, n, d):
        eid = f"eval-{n:04d}"
        prior, ar, rev_ref, ar_ref = self._round_inputs(n)
        goal = load_goal_snapshot(self.run_dir)
        goal_ref = {"goal_id": goal["goal_id"], "version": _m.version_of(goal)}
        goal_ref.update(content_hash=_canon(goal), path="targets/goal.json")
        plan = _wj(d / "plan.json", _m.default_evaluation_plan(self.max_revisions), f"{eid} plan")
        plan_ref = {"plan_id": plan["plan_id"], "policy_version": plan["policy_version"]}
        plan_ref["content_hash"] = _canon(plan)
        rev_no, rid, text = _latest_proposal_snapshot(self.run_dir)
        req = {"schema_version": _SCHEMA["evaluation_request"], "run_id": self.run_id}
        req.update(evaluation_id=eid, cycle_id=CYCLE_ID, round_no=n)
        req.update(revisions_used=rev_no - 1, template_version=_m.REPORT_TEMPLATE_VERSION)
        req.update(policy_version=_m.POLICY_VERSION, checklist_version=_m.CHECKLIST_VERSION)
        req.update(goal_ref=goal_ref, goal_snapshot=goal, plan_ref=plan_ref, plan=plan)
        req.update(seats=list(_SEATS), discussion_open_questions=[], prior_blocking_findings=prior)
        req.update(author_response=ar, revision_request_ref=rev_ref, author_response_ref=ar_ref)
        prop = {"proposal_id": PROPOSAL_ID, "revision_id": rid, "revision_no": rev_no}
        prop.update(path=f"targets/{rid}.md", content_hash=_chash(text), full_text=text)
        req["proposal"] = prop
        req = _wj(d / "request.json", req, f"{eid} request")
        body = {"schema_version": _SCHEMA["input_snapshot"], "run_id": self.run_id}
        body.update(evaluation_id=eid, cycle_id=CYCLE_ID, round_no=n)
        body.update(request_ref=f"evaluations/{eid}/request.json", request_hash=_canon(req))
        body.update(goal_hash=goal_ref["content_hash"], plan_hash=plan_ref["content_hash"])
        body.update(proposal_revision_id=prop["revision_id"], proposal_hash=prop["content_hash"])
        body.update(prior_findings_hash=_canon(prior))
        body["author_response_hash"] = None if ar is None else _canon(ar)
        snap = {**body, "input_hash": _canon(body)}
        _wj(d / "input-snapshot.json", snap, f"{eid} snapshot")
        reviews = {}
        for seat in _SEATS:
            path = d / "reviews" / f"{seat}.json"
            if path.is_file():
                try:
                    cand = _rj(path, "评审")
                    _review_ok(cand, req, prior)
                    if cand["seat"] == seat:
                        reviews[seat] = cand
                        continue
                except Exception:
                    pass
            if self.gate is not None and not self.gate():
                return "PAUSED"
            try_no = self._tries.get((eid, seat), 1)
            sp = [f for f in prior if f.get("seat") == seat]
            ticket = self._review_ticket(eid, n, seat, req, plan_ref, sp, try_no)
            self._tries[(eid, seat)] = try_no + 1
            try:
                payload = _payload(self.dispatch(ticket))
                _review_ok(payload, req, prior)
                _req(payload["seat"] == seat, f"评审席位不符：{seat}")
            except Exception:
                return "FAIL_CONTRACT"
            reviews[seat] = _wj(path, payload, f"{eid}/{seat} review")
        reviews_list = [reviews[s] for s in _SEATS]
        target = {"proposal_revision_id": prop["revision_id"], "content_hash": prop["content_hash"]}
        ri = {"evaluation_id": eid, "cycle_id": CYCLE_ID, "round_no": n}
        ri.update(target=target, plan_ref=plan_ref, reviews=reviews_list)
        ri.update(prior_findings=prior, author_response=req["author_response"])
        ex = sum(int(h["extra_revisions"]) for h in self._all_hd())
        ri["budget"] = {"max_revisions": plan["max_revisions"] + ex, "revisions_used": rev_no - 1}
        dec = _decide(ri)
        if dec.get("execution_status") != "complete":
            return "FAIL_CONTRACT"
        dec = _wj(d / "decision.json", dec, f"{eid} decision")
        rr = _build_rr(dec, reviews_list, prior) if dec["outcome"] == "revise" else None
        if rr is not None:
            _wj(d / "revision-request.json", rr, f"{eid} revreq")
        report = _render(req, reviews_list, dec, human_decisions=self._all_hd())
        _wt(d / "evaluation.md", report, f"{eid} report")
        if dec["outcome"] != "revise":
            if dec["outcome"] == "pass":
                self._ensure_acceptance(req, reviews_list, dec)
            return "PASS" if dec["outcome"] == "pass" else "NEEDS_HUMAN"
        result = self._author_step(n, eid, d, req, rr, None, dec["open_blocking_finding_ids"])
        return "NEXT" if result == "OK" else result

    def _resume(self, n, d):
        eid = d.name
        dec = _read(d / "decision.json", "decision")
        if (dec["evaluation_id"], dec["cycle_id"], dec["round_no"]) != (eid, CYCLE_ID, n):
            raise _Err(f"{eid} decision 身份不符")
        req = _read(d / "request.json", "evaluation_request")
        p = req["proposal"]
        target = {"proposal_revision_id": p["revision_id"], "content_hash": p["content_hash"]}
        ok = dec["target"] == target and dec["budget"]["revisions_used"] == req["revisions_used"]
        _req(ok, "decision 与 request 不一致")
        if dec["outcome"] == "pass":
            reviews = [_read(d / "reviews" / f"{seat}.json", "review") for seat in _SEATS]
            for rec, seat in zip(reviews, _SEATS):
                _review_ok(rec, req, req["prior_blocking_findings"])
                _req(rec["seat"] == seat, f"评审席位不符：{seat}")
            rp = d / "evaluation.md"
            if not rp.is_file():
                _wt(rp, _render(req, reviews, dec, human_decisions=self._all_hd()), "report")
            self._ensure_acceptance(req, reviews, dec)
            return "PASS"
        if dec["outcome"] == "needs_human":
            hd = self._pending_hd(d)
            if hd is None:
                return "NEEDS_HUMAN"
            required = list(dec["open_blocking_finding_ids"])
            findings = self._findings_for_ids(d, req, required)
            probe = dict(dec)
            probe.update(outcome="revise", rule_id="R7", reason_codes=["REVISE_BLOCKING_FINDINGS"])
            ref = f"evaluations/{eid}/revision-request.json"
            probe["next_action"] = {"type": "revise", "revision_request_ref": ref}
            rr = _build_rr(probe, [{"findings": findings}], findings)
        else:
            hd = None
            rr = _read(d / "revision-request.json", "revision_request")
            required = [i["finding_id"] for i in rr["items"]]
        result = self._author_step(n, eid, d, req, rr, hd, required)
        return "NEXT" if result == "OK" else result

    def _author_step(self, n, eid, d, req, rr, human, required):
        p = req["proposal"]
        pno = p["revision_no"]
        nno, nrid = pno + 1, f"{PROPOSAL_ID}-r{pno + 1}"
        ptext, prid = p["full_text"], p["revision_id"]
        arp = d / "author-response.json"
        draft_path = d / "author-draft.json"
        snap = self.run_dir / "targets" / f"{nrid}.md"
        exp = human["human_decision_id"] if human else None
        old = None
        try:
            if arp.is_file():
                old = _rj(arp, "author_response")
                _req(_ar_ok(old, eid, n, nrid, required, exp), "author_response 非法")
        except Exception:
            return "FAIL_CONTRACT"
        if old is not None and snap.is_file():
            draft_path.unlink(missing_ok=True)
            return "OK"
        kw = dict(idea=self.idea, request=req, revision_request=rr)
        kw.update(human_decision=human, prior_proposal_text=ptext, new_revision_id=nrid)
        try:
            if len(ptext) <= self.author_chunk_chars:
                info = _p.author_revision_request(**kw)
                t = self._author_ticket(eid, n, nno, nrid, pno, prid, ptext, rr, human, exp)
                t.update(system=info["system"], prompt=info["prompt"], schema=info["schema"])
                t.update(response_kind="evaluation_revision")
                t["input_hash"] = _hash(t)
                if self.gate is not None and not self.gate():
                    return "PAUSED"
                payload = _payload(self.dispatch(t))
                _req(set(payload) == {"proposal_content", "author_response"}, "作者字段不符")
                content = payload["proposal_content"]
                resp = dict(payload["author_response"])
            else:
                result = self._segmented_author(
                    n, eid, d, draft_path, req, rr, human, exp, ptext, pno, nno, nrid, prid
                )
                if result == "PAUSED":
                    return result
                content, resp = result
            _validate_proposal_doc(content)
            if snap.is_file():
                _req(_chash(content) == _chash(snap.read_text(encoding="utf-8")), "快照哈希不符")
            _validate("author_response", resp)
            ok = (resp["evaluation_id"], resp["cycle_id"], resp["round_no"]) == (eid, CYCLE_ID, n)
            ok = ok and (resp["proposal_revision_id"], resp["human_decision_id"]) == (nrid, exp)
            _req(ok, "author_response 绑定不一致")
            _req({i["finding_id"] for i in resp["items"]} == set(required), "回应未覆盖 finding")
        except Exception:
            return "FAIL_CONTRACT"
        if old is None:
            _wj(arp, resp, f"{eid} author-response")
        if not snap.is_file():
            freeze_proposal_snapshot(self.run_dir, content, nno, PROPOSAL_ID)
            _wbytes(self.run_dir / "artifacts" / "proposal.md", content.encode())
        draft_path.unlink(missing_ok=True)
        return "OK"

    def _author_ticket(self, eid, n, nno, nrid, pno, prid, ptext, rr, human, exp):
        t = {"id": f"{self.task_id}-a{self.attempt_no}-{eid}-author-r{nno}", "evidence": []}
        t.update(task_id=self.task_id, attempt_no=self.attempt_no, node_id="N_evaluation")
        t.update(kind="doc", role="pm", executor="direct", status="QUEUED", human_decision=human)
        t.update(evaluation_id=eid, cycle_id=CYCLE_ID, round_no=n, proposal_revision_id=nrid)
        t.update(revision_request=rr, prior_proposal=ptext, human_decision_id=exp)
        tgt = {"proposal_id": PROPOSAL_ID, "parent_revision_id": prid, "parent_revision_no": pno}
        tgt.update(parent_content_hash=_chash(ptext), revision_id=nrid, revision_no=nno)
        t["target"] = tgt
        return t

    def _segmented_author(
        self, n, eid, d, draft_path, req, rr, human, exp, ptext, pno, nno, nrid, prid
    ):
        limit = self.author_chunk_chars
        prefix, fragments = _author_fragments(ptext, limit)
        header = {
            "schema_version": _DRAFT_SCHEMA,
            "evaluation_id": eid,
            "cycle_id": CYCLE_ID,
            "round_no": n,
            "new_revision_id": nrid,
            "parent_revision_id": prid,
            "parent_content_hash": _chash(ptext),
            "human_decision_id": exp,
            "author_revision_chunk_chars": limit,
        }
        saved = _load_author_draft(draft_path, header, fragments)
        for index in range(len(saved), len(fragments)):
            if self.gate is not None and not self.gate():
                return "PAUSED"
            heading, original = fragments[index]
            info = _p.author_revision_part_request(
                idea=self.idea,
                request=req,
                revision_request=rr,
                human_decision=human,
                prior_proposal_text=ptext,
                new_revision_id=nrid,
                heading=heading,
                part_no=index + 1,
                part_total=len(fragments),
                original_part=original,
                chunk_chars=limit,
            )
            t = self._author_ticket(eid, n, nno, nrid, pno, prid, ptext, rr, human, exp)
            t.update(id=f"{self.task_id}-a{self.attempt_no}-{eid}-author-r{nno}-p{index + 1}")
            t.update(system=info["system"], prompt=info["prompt"], schema=info["schema"])
            t.update(response_kind="evaluation_author_part", evaluation_part_no=index + 1)
            t.update(evaluation_part_total=len(fragments), evaluation_part_chars=limit)
            t["input_hash"] = _hash(t)
            payload = _payload(self.dispatch(t))
            _req(
                isinstance(payload, Mapping) and set(payload) == {"part_content"},
                "作者分段字段不符",
            )
            revised = payload["part_content"]
            ok = type(revised) is str and bool(revised.strip()) and len(revised) <= limit
            _req(ok, "作者分段正文为空或超过预算")
            saved.append(
                {
                    "part_no": index + 1,
                    "part_total": len(fragments),
                    "heading": heading,
                    "original_hash": _chash(original),
                    "content": revised,
                }
            )
            _wbytes(draft_path, _jd({**header, "parts": saved}).encode())
        content = _assemble_author_draft(prefix, fragments, saved)
        if self.gate is not None and not self.gate():
            return "PAUSED"
        info = _p.author_revision_response_request(
            idea=self.idea,
            request=req,
            revision_request=rr,
            human_decision=human,
            proposal_text=content,
            new_revision_id=nrid,
        )
        t = self._author_ticket(eid, n, nno, nrid, pno, prid, ptext, rr, human, exp)
        t.update(id=f"{self.task_id}-a{self.attempt_no}-{eid}-author-response-r{nno}")
        t.update(system=info["system"], prompt=info["prompt"], schema=info["schema"])
        t.update(response_kind="evaluation_author_meta")
        t["input_hash"] = _hash(t)
        payload = _payload(self.dispatch(t))
        _req(
            isinstance(payload, Mapping)
            and set(payload) == {"author_response"}
            and isinstance(payload["author_response"], Mapping),
            "作者分段回应字段不符",
        )
        return content, dict(payload["author_response"])

    def _ensure_acceptance(self, req, reviews, dec):
        by = {f["id"]: f for review in reviews for f in review["findings"]}
        adv = []
        for fid in dec["advisory_finding_ids"]:
            f = by.get(fid)
            _req(f is not None, f"缺少建议项：{fid}")
            row = {"finding_id": fid, "seat": f["seat"], "claim": f["claim"]}
            row["required_change"] = f["required_change"]
            adv.append(row)
        adir = self.run_dir / "acceptances"
        existing = []
        for p in sorted(adir.glob("acceptance-*.json")) if adir.is_dir() else []:
            if m := _ACC_RE.fullmatch(p.name):
                existing.append((int(m.group(1)), _read(p, "acceptance_record")))
        ev, did = dec["evaluation_id"], dec["decision_id"]
        tid, th = dec["target"]["proposal_revision_id"], dec["target"]["content_hash"]
        want = (ev, did, tid, th)
        for _, r in existing:
            g = r["evaluation_id"], r["decision_id"], r["proposal_revision_id"], r["proposal_hash"]
            if g == want and r["goal_ref"] == req["goal_ref"] and r["advisory_findings"] == adv:
                return r
        no = max((n for n, _ in existing), default=0) + 1
        acc = {"schema_version": _SCHEMA["acceptance_record"]}
        acc.update(acceptance_id=f"acceptance-{no:04d}", cycle_id=CYCLE_ID)
        acc.update(evaluation_id=ev, decision_id=did, human_decision_id=None)
        acc.update(acceptance_kind="auto", conditions=[], proposal_revision_id=tid)
        acc.update(proposal_hash=th, proposal_path=f"targets/{tid}.md")
        acc.update(goal_ref=dict(req["goal_ref"]), waived_blocking_findings=[])
        acc.update(advisory_findings=adv)
        acc["accepted_at"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        return _wj(adir / f"acceptance-{no:04d}.json", acc, "acceptance")
