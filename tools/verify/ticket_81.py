#!/usr/bin/env python3
"""#81 验收（D-098 独立编写）：评价契约失败保留底层错误并区分原因。

仅经包根公开入口 se.runtime / se.orchestrator / se.config 离线校验：
A. 执行器：ProviderError 可选 finish_reason；OpenAI choices[0].finish_reason /
   Direct stop_reason(max_tokens→length) 截断按 contract 失败；run 失败 error 含
   kind/attempts/status_code/message/finish_reason；成功与 401/500 分类不变。
B. 编排器：经 Orchestrator + PlanningExecutor 子类驱动真实评价轮次到作者修订票，
   注入 provider contract+length、fatal+401、result=None 无 error、files_modified
   非空、payload 非对象/缺字段/非法 author_response；断言 ticket/event 错误具体且
   同源、provider_error 结构化、各类消息互异、attempts 全 FAIL_CONTRACT、耗尽停
   needs_human、无接受记录或错误 PASS/DONE。
C. 默认 PlanningExecutor 正常评价回归 PASS/acceptance-0001，成功无错误详情字段。
离线、不联网、不读密钥、仅临时目录、不触碰 runs/。全过打印 OK #81 ... 退出 0；
失败抛 #81 前缀 AssertionError（退出 1）。
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import openai

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))
for _s in (sys.stdout, sys.stderr):
    _r = getattr(_s, "reconfigure", None)
    if callable(_r):
        _r(encoding="utf-8", errors="replace")
for _env in ("SE_PROVIDER", "SE_MODEL_PROVIDER"):
    os.environ.pop(_env, None)

from se.config import load_config  # noqa: E402
from se.orchestrator import Orchestrator  # noqa: E402
from se.runtime import (  # noqa: E402
    DirectModelExecutor,
    OpenAICompatibleExecutor,
    PlanningExecutor,
    ProviderError,
)

SCHEMA: dict[str, Any] = {"type": "object", "required": ["ok"]}
SCHEMA["properties"] = {"ok": {"type": "boolean"}}
SCHEMA["additionalProperties"] = False
TICKET: dict[str, Any] = {"system": "s", "prompt": "p", "schema": SCHEMA, "kind": "doc"}
TICKET.update(id="T1-a1-N_doc", task_id="T1", attempt_no=1, node_id="N_doc", role="pm")
ERR_KEYS = ("kind", "attempts", "status_code", "message", "finish_reason")
COMPLETE = {"system": "s", "prompt": "p", "schema": SCHEMA}


def _ok(condition: Any, message: str) -> None:
    if not condition:
        text = str(message)
        raise AssertionError(text if text.startswith("#81") else f"#81 {text}")


class _Client:
    """Fake SDK client: scripts replies/exceptions, never network."""

    def __init__(self, outcomes: Sequence[Any]) -> None:
        self._outcomes = list(outcomes)
        self.calls = 0
        self.max_retries = 2
        self.messages = self
        self.chat = SimpleNamespace(completions=self)

    def create(self, **_: Any) -> Any:
        self.calls += 1
        item = self._outcomes.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def _os_reply(text: str, finish_reason: str | None = "stop") -> Any:
    choice = SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish_reason)
    return SimpleNamespace(choices=[choice])


def _an_reply(text: str, stop_reason: str | None = "end_turn") -> Any:
    block = SimpleNamespace(type="text", text=text)
    return SimpleNamespace(content=[block], stop_reason=stop_reason)


def _os_error(status: int) -> openai.APIStatusError:
    body = {"error": {"message": "boom", "type": "test_error"}}
    req = httpx2.Request("POST", "http://provider.test/v1/chat/completions")
    resp = httpx2.Response(status, request=req, json=body)
    return openai.APIStatusError("boom", response=resp, body=body)


def _an_error(status: int) -> anthropic.APIStatusError:
    body = {"type": "error", "error": {"type": "test_error", "message": "boom"}}
    req = httpx2.Request("POST", "http://provider.test/v1/messages")
    resp = httpx2.Response(status, request=req, json=body)
    cls = anthropic.AuthenticationError if status == 401 else anthropic.APIStatusError
    return cls("boom", response=resp, body=body)


def _make(cls: type[Any], client: _Client, **kwargs: Any) -> Any:
    opts = {"max_attempts": 3, "timeout_s": 5.0, "backoff_s": 0.0, "client": client}
    opts.update(kwargs)
    return cls(**opts)


def _provider_error(call: Callable[[], Any]) -> ProviderError:
    try:
        call()
    except ProviderError as exc:
        return exc
    raise AssertionError("#81 expected ProviderError")


def _check_provider_error_attr() -> None:
    try:
        explicit = ProviderError("contract", "x", attempts=1, finish_reason="length")
    except TypeError as exc:
        _ok(False, f"ProviderError must accept optional finish_reason: {exc}")
    _ok(getattr(explicit, "finish_reason", None) == "length", "ProviderError.finish_reason")
    plain = ProviderError("fatal", "x", attempts=1, status_code=401)
    _ok(getattr(plain, "finish_reason", "x") is None, "ProviderError default finish_reason")
    _ok((plain.kind, plain.attempts, plain.status_code) == ("fatal", 1, 401), "ProviderError attrs")


ADAPTERS = (
    ("openai", OpenAICompatibleExecutor, _os_reply, _os_error, "length"),
    ("direct", DirectModelExecutor, _an_reply, _an_error, "max_tokens"),
)


def _check_executors() -> None:
    for name, cls, reply, err_fn, token in ADAPTERS:
        for content in ('{"ok": tru', '{"ok": true}'):
            client = _Client([reply(content, token)])
            exc = _provider_error(lambda p=_make(cls, client): p.complete(**COMPLETE))
            _ok((exc.kind, exc.attempts, exc.status_code) == ("contract", 1, None), name)
            _ok(getattr(exc, "finish_reason", None) == "length", f"{name} finish_reason")
            low = str(exc).lower()
            _ok(any(t in low for t in ("length", "trunc", "截断")), f"{name} msg {exc!r}")
            _ok(client.calls == 1, f"{name} truncation retried")
        client = _Client([reply('{"ok": true}')])
        provider = _make(cls, client)
        _ok(provider.complete(**COMPLETE) == {"ok": True} and client.calls == 1, name)
        client = _Client([err_fn(401)])
        exc = _provider_error(lambda p=_make(cls, client): p.complete(**COMPLETE))
        got = (exc.kind, exc.attempts, exc.status_code, getattr(exc, "finish_reason", "x"))
        _ok(got == ("fatal", 1, 401, None), f"{name} fatal: {got!r}")
        client = _Client([err_fn(500), err_fn(500)])
        exc = _provider_error(lambda p=_make(cls, client, max_attempts=2): p.complete(**COMPLETE))
        _ok((exc.kind, exc.attempts) == ("retryable", 2), f"{name} retryable")
        cases = (
            ([reply('{"ok": tru', token)], ("contract", 1, None, "length")),
            ([err_fn(401)], ("fatal", 1, 401, None)),
        )
        for outcomes, expected in cases:
            outcome = _make(cls, _Client(outcomes)).run(TICKET, Path("."))
            _ok(outcome.get("returncode") == 1 and outcome.get("result") is None, name)
            error = outcome.get("error")
            _ok(isinstance(error, Mapping), f"{name} run error missing")
            _ok(all(k in error for k in ERR_KEYS), f"{name} run error keys: {error!r}")
            _ok(isinstance(error.get("message"), str) and error["message"], f"{name} msg")
            got = (error["kind"], error["attempts"], error["status_code"], error["finish_reason"])
            _ok(got == expected, f"{name} run fields {got!r} != {expected!r}")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _events(run_dir: Path) -> list[dict[str, Any]]:
    text = (run_dir / "events.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _mutate(ticket: Mapping[str, Any], change: Callable[..., None]) -> Mapping[str, Any]:
    base = PlanningExecutor().run(ticket, Path("."))
    result = dict(base["result"])
    change(result)
    return {**base, "result": result}


def _with(ticket: Mapping[str, Any], **updates: Any) -> Mapping[str, Any]:
    def change(result: dict[str, Any]) -> None:
        for key, value in updates.items():
            if key == "author_response":
                result["payload"][key] = value
            else:
                result[key] = value

    return _mutate(ticket, change)


def _mk(**updates: Any) -> Callable[[Mapping[str, Any]], Mapping[str, Any]]:
    return lambda ticket: _with(ticket, **updates)


def _finding(ticket: Mapping[str, Any]) -> dict[str, Any]:
    eid, seat = ticket["evaluation_id"], ticket["evaluation_seat"]
    rid = ticket["target"]["proposal_revision_id"]
    d: dict[str, Any] = {"id": f"{eid}/{seat}/F01", "seat": seat, "severity": "blocking"}
    d.update(kind="fixable", category="scope", claim="需要修订", rationale="缺少细节")
    d.update(missing_material="", required_change="补充细节", status="open")
    d.update(affected_goal_or_rule="G-01", target={"artifact": "proposal", "revision": rid})
    d["target"].update(anchor="## Proposed Solution", quote="模板")
    d["evidence"] = [{"source": "proposal", "ref": f"{rid}#Solution", "quote": "模板"}]
    return d


class _Planner(PlanningExecutor):
    def __init__(self, author_reply: Callable[[Mapping[str, Any]], Mapping[str, Any]]) -> None:
        self._author_reply = author_reply

    def run(self, ticket: Mapping[str, Any], run_dir: Path, *, on_start=None) -> Mapping[str, Any]:
        kind = ticket.get("response_kind")
        if kind == "evaluation_review":
            if ticket["evaluation_seat"] == "requirement" and ticket["round_no"] == 1:
                return _mutate(ticket, lambda r: r["payload"].update(findings=[_finding(ticket)]))
        elif kind == "evaluation_revision":
            return self._author_reply(ticket)
        return super().run(ticket, run_dir, on_start=on_start)


def _provider_failure(kind: str, status: int | None, fr: str | None, msg: str) -> Mapping[str, Any]:
    error: dict[str, Any] = {"kind": kind, "attempts": 1, "status_code": status}
    error.update(message=msg, finish_reason=fr)
    return {"returncode": 1, "pid": None, "result": None, "error": error}


def _check_provider_text(text: str, expected: Mapping[str, Any]) -> None:
    low = text.lower()
    _ok("provider" in low, f"must mention provider: {text!r}")
    for key in ("kind", "attempts"):
        val = expected[key]
        _ok(re.search(rf"{key}\s*[=:]\s*{re.escape(str(val))}\b", text), f"no {key}: {text!r}")
    sc, fr = expected["status_code"], expected["finish_reason"]
    sc_pat = (
        r"status_code\s*[=:]\s*(?:None|null|-)" if sc is None else rf"status_code\s*[=:]\s*{sc}\b"
    )
    fr_none = r"finish_reason\s*[=:]\s*(?:None|null|-)"
    fr_pat = fr_none if fr is None else rf"finish_reason\s*[=:]\s*{re.escape(str(fr))}\b"
    _ok(re.search(sc_pat, text, re.I), f"no status_code={sc}: {text!r}")
    _ok(re.search(fr_pat, text, re.I), f"no finish_reason={fr}: {text!r}")
    if str(fr) == "length":
        trunc = re.search(r"finish_reason\s*[=:]\s*length\b", text, re.I)
        _ok("trunc" in low or "截断" in text or bool(trunc), f"not truncated: {text!r}")
    _ok(str(expected["message"]) in text, f"provider message lost: {text!r}")
    _ok("evaluation envelope invalid" not in low, f"collapsed error: {text!r}")


def _check_msg_groups(text, groups, *, no_provider):
    low = text.lower()
    _ok("evaluation envelope invalid" not in low, f"collapsed error: {text!r}")
    if no_provider:
        _ok("provider" not in low, f"non-provider blamed provider: {text!r}")
    for tokens, label in groups:
        _ok(any(t in low for t in tokens), f"message must identify {label}: {text!r}")


def _verify_failure_run(root, name, author_reply, groups, no_provider, expected_provider):
    orchestrator = Orchestrator(
        root / "runs",
        config=load_config(root / "missing.toml"),
        direct_executor=_Planner(author_reply),
        doc_verify=PlanningExecutor.verify,
        probe=lambda _t, _r: 0,
    )
    run_dir = orchestrator.run_to_completion("评价错误保真验证")
    state, graph, events = (
        _read_json(run_dir / "state.json"),
        _read_json(run_dir / "graph.json"),
        _events(run_dir),
    )
    limit = next(int(t.get("retry_limit", 3)) for t in graph["tasks"] if t["id"] == "P-EVALUATION")
    _ok(state["status"] == "needs_human", f"{name}: run status={state['status']!r}")
    eval_task = next(t for t in state["tasks"] if t["id"] == "P-EVALUATION")
    _ok(eval_task["status"] == "NEEDS_HUMAN", f"{name}: eval status={eval_task['status']!r}")
    outcomes = [a.get("outcome") for a in eval_task.get("attempts") or []]
    _ok(outcomes == ["FAIL_CONTRACT"] * limit, f"{name}: attempts={outcomes!r}")
    ev = state.get("evaluation") or {}
    _ok(
        ev.get("current_acceptance_id") is None
        and not list((run_dir / "acceptances").glob("*.json")),
        f"{name}: acceptance written",
    )
    tickets = [t for t in state["tickets"] if t.get("response_kind") == "evaluation_revision"]
    _ok(len(tickets) == limit, f"{name}: author tickets={len(tickets)}")
    ids = {str(t["id"]) for t in tickets}
    finished = [e for e in events if e.get("event") == "ticket_finished" and e.get("ticket") in ids]
    derived = [e for e in events if e.get("event") == "outcome_derived" and e.get("ticket") in ids]
    _ok({str(e.get("ticket")) for e in finished} == ids, f"{name}: finished events missing")
    first_error = ""
    for ticket in tickets:
        tid = str(ticket["id"])
        _ok(ticket.get("status") in {"FAILED", "NEEDS_HUMAN"}, f"{name}: {tid} status")
        error = ticket.get("error")
        _ok(isinstance(error, str) and bool(error), f"{name}: {tid} error missing")
        if expected_provider is not None:
            _check_provider_text(error, expected_provider)
        else:
            _check_msg_groups(error, groups or (), no_provider=no_provider)
        first_error = first_error or error
        fin = [e for e in finished if str(e.get("ticket")) == tid]
        _ok(len(fin) == 1, f"{name}: {tid} finished count={len(fin)}")
        event = fin[0]
        _ok(event.get("status") == "FAILED", f"{name}: finished status")
        _ok(event.get("error") == error, f"{name}: ticket_finished.error mismatch")
        matched = any(
            e.get("ticket") == tid
            and e.get("outcome") == "FAIL_CONTRACT"
            and e.get("reason") == error
            for e in derived
        )
        _ok(matched, f"{name}: outcome_derived.reason mismatch for {tid}")
        if expected_provider is not None:
            for label, mapping in (
                ("ticket", ticket.get("provider_error")),
                ("ticket_finished", event.get("provider_error")),
            ):
                _ok(isinstance(mapping, Mapping), f"{name}: {label} provider_error missing")
                for key in ERR_KEYS:
                    expected = expected_provider[key]
                    _ok(
                        key in mapping and mapping[key] == expected,
                        f"{name}: {label}.provider_error.{key}={mapping.get(key)!r}",
                    )
        else:
            _ok(not ticket.get("provider_error"), f"{name}: invented ticket provider_error")
            _ok(not event.get("provider_error"), f"{name}: invented event provider_error")
    _ok(any(t.get("status") == "FAILED" for t in tickets), f"{name}: no FAILED author ticket")
    _ok(
        all(e.get("status") != "DONE" for e in finished)
        and all(e.get("outcome") != "PASS" for e in derived),
        f"{name}: false PASS/DONE",
    )
    return first_error


G_RESULT = ((("result",), "result"), (("mapping", "object", "missing", "invalid"), "mapping"))
G_FILES = ((("files_modified",), "files"), (("empty", "invalid", "must", "non"), "constraint"))
G_OBJ = ((("payload",), "payload"), (("object", "mapping", "invalid"), "shape"))
G_PF = ((("payload", "author"), "payload"), (("field", "missing", "invalid"), "field"))
G_AR = ((("author_response", "author"), "author"), (("invalid", "missing", "校验"), "detail"))


def _none(_ticket: Mapping[str, Any]) -> Mapping[str, Any]:
    return {"returncode": 1, "pid": None, "result": None}


def _check_orchestrator() -> None:
    plen = {"kind": "contract", "attempts": 1, "status_code": None, "finish_reason": "length"}
    plen["message"] = "truncated"
    pfat = {"kind": "fatal", "attempts": 1, "status_code": 401, "finish_reason": None}
    pfat["message"] = "HTTP 401 fatal"
    plen_out = _provider_failure("contract", None, "length", plen["message"])
    pfat_out = _provider_failure("fatal", 401, None, pfat["message"])
    scenarios = [
        ("provider-length", lambda _t: plen_out, None, False, plen),
        ("provider-fatal", lambda _t: pfat_out, None, False, pfat),
        ("result-none", _none, G_RESULT, True, None),
        ("files-modified", _mk(files_modified=[{"path": "x"}]), G_FILES, False, None),
        ("payload-not-object", _mk(payload=["x"]), G_OBJ, False, None),
        ("payload-missing-fields", _mk(payload={"proposal_content": "x"}), G_PF, False, None),
        ("author-response-invalid", _mk(author_response={"bad": True}), G_AR, False, None),
    ]
    with tempfile.TemporaryDirectory(prefix="se-verify-81-") as td:
        messages: list[str] = []
        for name, reply, groups, no_provider, expected in scenarios:
            root = Path(td) / name
            root.mkdir()
            messages.append(_verify_failure_run(root, name, reply, groups, no_provider, expected))
        _ok(len(set(messages)) == len(messages), f"messages not distinct: {messages!r}")


def _check_normal_regression() -> None:
    with tempfile.TemporaryDirectory(prefix="se-verify-81-ok-") as td:
        root = Path(td)
        orchestrator = Orchestrator(
            root / "runs",
            config=load_config(root / "missing.toml"),
            direct_executor=PlanningExecutor(),
            doc_verify=PlanningExecutor.verify,
            probe=lambda _t, _r: 0,
        )
        run_dir = orchestrator.run_to_completion("离线正常评价回归")
        state, events = _read_json(run_dir / "state.json"), _events(run_dir)
        evaluation = state.get("evaluation") or {}
        _ok(state["status"] == "completed", f"normal run status={state['status']!r}")
        _ok(evaluation.get("status") == "accepted", f"normal evaluation={evaluation!r}")
        _ok(evaluation.get("current_acceptance_id") == "acceptance-0001", "acceptance id")
        eval_task = next(t for t in state["tasks"] if t["id"] == "P-EVALUATION")
        attempts = [a.get("outcome") for a in eval_task.get("attempts") or []]
        _ok(eval_task["status"] == "DONE" and attempts == ["PASS"], "normal eval task")
        _ok(eval_task.get("evaluation_acceptance_id") == "acceptance-0001", "eval acceptance")
        _ok(all(t.get("status") == "DONE" for t in state["tickets"]), "all tickets DONE")
        for ticket in state["tickets"]:
            _ok(
                not ticket.get("error") and not ticket.get("provider_error"),
                f"success ticket error: {ticket!r}",
            )
        finished = [e for e in events if e.get("event") == "ticket_finished"]
        _ok(finished and all(e.get("status") == "DONE" for e in finished), "finished DONE")
        for event in finished:
            _ok(
                not event.get("error") and not event.get("provider_error"),
                f"success event error: {event!r}",
            )
        derived = [e for e in events if e.get("event") == "outcome_derived"]
        _ok(bool(derived) and all(e.get("outcome") == "PASS" for e in derived), "derived PASS")
        _ok(not any(e.get("event") == "evaluation_author_revised" for e in events), "revised?")
        _ok((run_dir / "evaluations" / "eval-0001" / "decision.json").is_file(), "no decision.json")


def main() -> None:
    for label, func in (
        ("provider-error-attr", _check_provider_error_attr),
        ("executors", _check_executors),
        ("orchestrator-failures", _check_orchestrator),
        ("normal-regression", _check_normal_regression),
    ):
        try:
            func()
        except AssertionError as exc:
            if str(exc).startswith("#81"):
                raise
            raise AssertionError(f"#81 {label}: {exc}") from exc
        except Exception as exc:
            raise AssertionError(f"#81 {label}: {type(exc).__name__}: {exc}") from exc
    print(
        "OK #81 executors preserve finish_reason/error fields; orchestrator distinguishes "
        "failure causes; normal evaluation passes"
    )


if __name__ == "__main__":
    main()
