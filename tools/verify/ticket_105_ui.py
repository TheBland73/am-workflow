#!/usr/bin/env python3
"""Real Chromium acceptance checks for ticket #105, driven through CDP.

No implementation module is imported.  The caller owns the real app-service
and supplies its verification callbacks; this file only uses the public HTTP
surface and the built UI served by that process.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from websockets.sync.client import connect


def _browser_exe() -> str:
    candidates = [
        os.environ.get("PROGRAMFILES", "") + r"\Google\Chrome\Application\chrome.exe",
        os.environ.get("PROGRAMFILES(X86)", "") + r"\Google\Chrome\Application\chrome.exe",
        os.environ.get("LOCALAPPDATA", "") + r"\Google\Chrome\Application\chrome.exe",
        os.environ.get("PROGRAMFILES(X86)", "") + r"\Microsoft\Edge\Application\msedge.exe",
        shutil.which("chrome") or "",
        shutil.which("chromium") or "",
    ]
    for path in candidates:
        if path and Path(path).is_file():
            return path
    raise RuntimeError("no local Chromium executable found")


class CDP:
    def __init__(self, ws_url: str, timeout: float = 20.0):
        self.ws = connect(ws_url, max_size=None, open_timeout=timeout, proxy=None)
        self.next_id = 0
        self.fire_ids: set[int] = set()
        self.events: list[dict[str, Any]] = []
        self.dialogs: list[str] = []

    def _send(self, method: str, params: dict[str, Any] | None = None) -> int:
        self.next_id += 1
        ident = self.next_id
        self.ws.send(json.dumps({"id": ident, "method": method, "params": params or {}}))
        return ident

    def call(
        self, method: str, params: dict[str, Any] | None = None, timeout: float = 20.0
    ) -> dict[str, Any]:
        ident = self._send(method, params)
        deadline = time.time() + timeout
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise TimeoutError(f"CDP {method} timed out")
            msg = json.loads(self.ws.recv(timeout=remaining))
            if "id" in msg:
                if msg["id"] == ident:
                    if "error" in msg:
                        raise RuntimeError(f"CDP {method}: {msg['error']}")
                    return msg.get("result", {})
                if msg["id"] in self.fire_ids:
                    self.fire_ids.remove(msg["id"])
                    continue
                continue
            self.events.append(msg)
            if msg.get("method") == "Page.javascriptDialogOpening":
                self.dialogs.append(str(msg.get("params", {}).get("message", "")))
                self.fire_ids.add(self._send("Page.handleJavaScriptDialog", {"accept": True}))

    def ev(self, expression: str, *, await_promise: bool = True, timeout: float = 20.0) -> Any:
        result = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "awaitPromise": await_promise,
                "returnByValue": True,
                "userGesture": True,
            },
            timeout,
        )
        if result.get("exceptionDetails"):
            details = result["exceptionDetails"]
            raise RuntimeError(
                f"page JavaScript exception: {details.get('text')} {details.get('exception', {}).get('description', '')}"
            )
        remote = result.get("result", {})
        return remote.get("value")

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass


def run_browser_checks(
    *,
    worktree: Path,
    service: Any,
    runs: Path,
    evidence: Path,
    check: Any,
    note: Any,
    write_json: Any,
    new_run: Any,
    base_state: Any,
    read_json: Any,
    tree_state: Any,
    new_key: Any,
) -> dict[str, Any]:
    shots = evidence / "screenshots"
    shots.mkdir(parents=True, exist_ok=True)
    # Fresh browser-scoped runs; HTTP scenarios use other run ids.
    browser_id = "run-105-browser"
    for stale in (runs / browser_id, runs / "run-105-formal"):
        if stale.exists():
            shutil.rmtree(stale)
    new_run(runs, browser_id, base_state(browser_id, "paused"))
    formal_run = new_run(runs, "run-105-formal", base_state("run-105-formal", "paused"))
    eval_base = formal_run / "evaluations" / "eval-1050"
    write_json(
        eval_base / "decision.json",
        {
            "decision_id": "evaldec-1050",
            "evaluation_id": "eval-1050",
            "round_no": 1,
            "outcome": "needs_human",
            "rule_id": "R-105",
            "reason_codes": ["HUMAN_REQUIRED"],
            "recorded_at": "2026-12-23T04:05:00.000Z",
        },
    )
    write_json(
        eval_base / "human-decisions" / "hd-1050.json",
        {
            "human_decision_id": "hd-1050",
            "evaluation_id": "eval-1050",
            "round_no": 1,
            "decision": "accept",
            "reason": "浏览器黑盒夹具：核对正式材料后人工接受",
            "conditions": ["保留正式回执与审核记录", "仅推进已签收的下游工作"],
            "required_changes": ["保留自动决定原文"],
            "waivers": [],
            "automation_decision_id": "evaldec-1050",
            "command_file": "control/done/formal-human-1050.json",
            "recorded_at": "2026-12-23T04:06:00.000Z",
        },
    )
    (eval_base / "human-decisions" / "hd-1050.md").write_text(
        "# 人工决定报告\n\n浏览器只读验收。\n", encoding="utf-8"
    )
    write_json(
        formal_run / "acceptances" / "acceptance-1050.json",
        {
            "acceptance_id": "acceptance-1050",
            "evaluation_id": "eval-1050",
            "acceptance_kind": "human",
            "human_decision_id": "hd-1050",
            "conditions": ["保留正式回执与审核记录", "仅推进已签收的下游工作"],
            "waived_blocking_findings": [],
            "accepted_at": "2026-12-23T04:06:05.000Z",
        },
    )

    profile = evidence / f"chromium-profile-{os.getpid()}-{time.time_ns()}"
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    chrome_log = (evidence / "chromium.stderr.log").open("wb")
    args = [
        _browser_exe(),
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-sync",
        "--disable-extensions",
        "--disable-default-apps",
        "--metrics-recording-only",
        "--no-proxy-server",
        "--remote-allow-origins=*",
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile}",
        "--window-size=1440,1200",
        "about:blank",
    ]
    proc = subprocess.Popen(args, stdout=chrome_log, stderr=subprocess.STDOUT)
    page: CDP | None = None
    try:
        ws_url = ""
        deadline = time.time() + 15
        while time.time() < deadline and not ws_url:
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
                conn.request("GET", "/json/list")
                listing = json.loads(conn.getresponse().read().decode("utf-8"))
                conn.close()
                target = next((x for x in listing if x.get("type") == "page"), None)
                if target:
                    ws_url = target["webSocketDebuggerUrl"]
            except Exception:
                time.sleep(0.12)
        check(bool(ws_url), "UI: local Chromium exposes a real page target over CDP", ws_url)
        page = CDP(ws_url)
        page.call("Page.enable")
        page.call("Runtime.enable")
        page.call("Network.enable")
        page.call("Log.enable")
        page.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 1200, "deviceScaleFactor": 1, "mobile": False},
        )
        cookie_result = page.call(
            "Network.setCookie",
            {
                "name": service.cookie_name,
                "value": service.cookie_value,
                "url": service.origin + "/",
                "path": "/",
                "httpOnly": True,
            },
        )
        check(
            cookie_result.get("success") is True,
            "UI: real Chromium receives the app-service session cookie",
        )

        def js(expression: str, timeout: float = 20.0) -> Any:
            assert page is not None
            return page.ev(expression, timeout=timeout)

        def wait_js(expression: str, label: str, timeout: float = 20.0) -> Any:
            end = time.time() + timeout
            value: Any = None
            while time.time() < end:
                value = js(expression)
                if value:
                    return value
                time.sleep(0.08)
            check(False, label, value)

        def navigate(route: str, ready_selector: str, label: str) -> None:
            assert page is not None
            page.call("Page.navigate", {"url": service.origin + route})
            wait_js(
                f"document.readyState === 'complete' && Boolean(document.querySelector({json.dumps(ready_selector)}))",
                label,
            )
            time.sleep(0.25)

        def rect(selector: str) -> dict[str, Any]:
            return js(f"""(() => {{
              const el = document.querySelector({json.dumps(selector)});
              if (!el) return null;
              el.scrollIntoView({{block:'center', inline:'center'}});
              const r = el.getBoundingClientRect();
              return {{x:r.left+r.width/2, y:r.top+r.height/2, w:r.width, h:r.height,
                disabled:el.disabled === true, text:(el.innerText||el.textContent||'').trim().slice(0,500)}};
            }})()""")

        def click_selector(selector: str, label: str) -> None:
            assert page is not None
            target = wait_js(
                f"(() => {{ const el=document.querySelector({json.dumps(selector)}); if(!el || el.disabled) return null; el.scrollIntoView({{block:'center'}}); const r=el.getBoundingClientRect(); return r.width>0&&r.height>0 ? {{x:r.left+r.width/2,y:r.top+r.height/2}} : null; }})()",
                label,
            )
            for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
                p: dict[str, Any] = {"type": kind, "x": target["x"], "y": target["y"]}
                if kind != "mouseMoved":
                    p.update({"button": "left", "clickCount": 1})
                page.call("Input.dispatchMouseEvent", p)
            time.sleep(0.18)

        def click_tab(text: str) -> None:
            assert page is not None
            target = wait_js(
                f"""(() => {{
              const el=[...document.querySelectorAll('[role=tab]')].find(e => (e.innerText||'').includes({json.dumps(text)}));
              if (!el) return null; const r=el.getBoundingClientRect(); return {{x:r.left+r.width/2,y:r.top+r.height/2}};
            }})()""",
                f"UI: role=tab 文本「{text}」存在",
            )
            page.call(
                "Input.dispatchMouseEvent",
                {
                    "type": "mousePressed",
                    "x": target["x"],
                    "y": target["y"],
                    "button": "left",
                    "clickCount": 1,
                },
            )
            page.call(
                "Input.dispatchMouseEvent",
                {
                    "type": "mouseReleased",
                    "x": target["x"],
                    "y": target["y"],
                    "button": "left",
                    "clickCount": 1,
                },
            )
            time.sleep(0.25)

        def screenshot(name: str, scroll_selector: str | None = None) -> str:
            assert page is not None
            if scroll_selector:
                js(
                    f"""(() => {{ const el=document.querySelector({json.dumps(scroll_selector)}); if(el) el.scrollIntoView({{block:'start'}}); }})()"""
                )
            else:
                js("window.scrollTo(0, 0)")
            js(
                "document.fonts && document.fonts.ready ? document.fonts.ready.then(() => true) : true"
            )
            time.sleep(0.35)
            data = page.call(
                "Page.captureScreenshot", {"format": "png", "fromSurface": True}, timeout=30
            )
            path = shots / name
            path.write_bytes(base64.b64decode(data["data"]))
            check(
                path.is_file() and path.stat().st_size > 8000,
                f"UI: real Chromium screenshot written for {name}",
                path.stat().st_size if path.exists() else 0,
            )
            return str(path)

        # 1. Real UI submit => 202 queued; local receipt appears distinctly non-authoritative.
        navigate(
            f"/runs/{browser_id}?tab=interventions",
            "input[type=radio][name='intervention-choice'][value='resume']",
            "UI: interventions module renders the paused runtime's controlled resume draft",
        )
        wait_js(
            "Boolean(document.querySelector('[data-testid=\"history-view\"]') === null || true) && document.querySelectorAll('input[name=intervention-choice]').length === 1",
            "UI: current authority yields one controlled option",
        )
        wait_js(
            "document.querySelector('.iv-primary') && !document.querySelector('.iv-primary').disabled",
            "UI: resume submit enabled only after authority settles",
        )
        click_selector(".iv-primary", "UI: real mouse clicks resume submit")
        wait_js(
            "Boolean(document.querySelector('.iv-receipt[data-kind=\"submitted\"]')) && document.querySelector('.iv-receipt').textContent.includes('已提交，等待编排器处理')",
            "UI: HTTP 202 result renders as waiting for orchestrator, not as applied",
        )
        ledger = service.receipt_ledger(browser_id)
        submitted = next(
            (r for r in reversed(ledger["receipts"]) if r["outcome"] == "submitted"), None
        )
        check(
            submitted is not None and submitted["httpStatus"] == 202,
            "UI: browser submission created a persisted local receipt with HTTP 202",
            submitted,
        )
        assert submitted is not None
        action_key = submitted["actionKey"]
        queued = runs / browser_id / "control" / f"{action_key}.json"
        check(
            queued.is_file(),
            "UI: browser submission queued exactly the action key stored in the local receipt",
            str(queued.name),
        )
        click_tab("历史与回执")
        wait_js(
            "location.search.includes('iv=history') && Boolean(document.querySelector('[data-testid=\"history-local\"] [data-authority=\"local_non_authoritative\"]'))",
            "UI: history tab updates URL query and shows authoritative source labels",
        )
        wait_js(
            "document.querySelector('[data-testid=\"history-local\"] [data-authority=\"local_non_authoritative\"] .hv-relation')?.textContent.includes('待核对：正式记录中尚无同一幂等键的确认')",
            "UI: waiting local receipt explicitly remains pending with no formal confirmation",
        )
        waiting_text = js("document.querySelector('[data-testid=\"history-local\"]').innerText")
        check(
            "已提交，待编排器处理" in waiting_text
            and "仅本机 · 非权威" in waiting_text
            and "已生效" not in waiting_text.replace("不代表已生效", "").replace("尚未生效", ""),
            "UI: waiting state distinguishes local observation from authoritative result",
            waiting_text[:600],
        )
        shot_waiting = screenshot("01-waiting-local-receipt.png")

        # 2. Orchestrator rejects the originally queued browser command (real file pair).
        # The command original is the exact queued bytes; only a synthetic orchestrator decision is added.
        rejected = runs / browser_id / "control" / "rejected"
        rejected.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(queued, rejected / f"{action_key}.json")
        reason = {
            "code": "TASK_RUNNING",
            "message": "真实编排器拒绝夹具：目标状态已变化",
            "at": "2026-12-23T04:10:00.000Z",
        }
        write_json(rejected / f"{action_key}.reason.json", reason)
        click_selector("[data-testid='history-refresh']", "UI: real mouse clicks refresh history")
        wait_js(
            "document.querySelector('[data-testid=\"history-local\"] .hv-relation')?.textContent.includes('待核对：同幂等键有编排器拒绝原件')",
            "UI: local receipt correlates with same-key rejected original without pretending to be formal proof",
        )
        wait_js(
            "Boolean(document.querySelector('[data-testid=\"rejected-entry\"]')) && document.querySelector('[data-testid=\"rejected-entry\"]').innerText.includes('TASK_RUNNING')",
            "UI: rejected original card shows rejection code from .reason.json",
        )
        rej_text = js("document.querySelector('[data-testid=\"history-rejected\"]').innerText")
        check(
            "真实编排器拒绝夹具：目标状态已变化" in rej_text
            and "只读 · 不生效" in rej_text
            and "不生效 · 原因随命令保存" in rej_text,
            "UI: reducer rejection reason and non-effective authority shown",
            rej_text[:700],
        )
        shot_rejected = screenshot("02-queued-rejected.png", "[data-testid='history-local']")

        # Missing reason and malformed reason remain visibly distinct and raw.
        missing_key = "11111111-1111-4111-8111-111111111111"
        broken_key = "22222222-2222-4222-8222-222222222222"
        write_json(rejected / f"{missing_key}.json", {"type": "pause", "kill_running": False})
        write_json(rejected / f"{broken_key}.json", {"type": "pause", "kill_running": False})
        broken_raw = '{"code": "BROKEN_REASON", "message": "未闭合}'
        (rejected / f"{broken_key}.reason.json").write_text(broken_raw, encoding="utf-8")
        click_selector(
            "[data-testid='history-refresh']",
            "UI: refresh history after missing/malformed rejection fixtures",
        )
        wait_js(
            "Boolean(document.querySelector('[data-key=\"11111111-1111-4111-8111-111111111111\"]')) && Boolean(document.querySelector('[data-key=\"22222222-2222-4222-8222-222222222222\"]'))",
            "UI: missing and malformed reason cards are both rendered",
        )
        missing_status = js(
            "document.querySelector('[data-key=\"11111111-1111-4111-8111-111111111111\"] .hv-card-status').textContent"
        )
        broken_status = js(
            "document.querySelector('[data-key=\"22222222-2222-4222-8222-222222222222\"] .hv-card-status').textContent"
        )
        broken_shown = js(
            'document.querySelector(\'[data-key="22222222-2222-4222-8222-222222222222"] [data-testid="rejection-raw-reason"]\')?.textContent'
        )
        check(
            missing_status == "rejected (no reason)",
            "UI: missing reason renders exact rejected (no reason) wording",
            missing_status,
        )
        check(
            "格式损坏" in broken_status and broken_shown == broken_raw,
            "UI: malformed reason is preserved verbatim and not presented as valid reason",
            {"status": broken_status, "raw": broken_shown},
        )

        # 3. Formal sources: old automatic conclusion and later human decision coexist, ordered and distinct.
        navigate(
            "/runs/run-105-formal?tab=interventions&iv=history",
            "[data-testid='history-formal'] [data-authority='formal_human']",
            "UI: formal history reads accepted human decision from run files",
        )
        wait_js(
            'Boolean(document.querySelector(\'[data-testid="history-formal"] [data-authority="formal_automatic"]\'))',
            "UI: old automatic evaluation conclusion remains visible alongside human decision",
        )
        formal_state = js("""(() => {
          const section = document.querySelector('[data-testid="history-formal"]');
          const cards = [...section.querySelectorAll('[data-history-entry]')];
          const timeline = [...document.querySelectorAll('[data-testid="history-timeline"] [data-history-entry]')];
          return {ids: cards.map(c=>c.getAttribute('data-entry-id')), authorities: cards.map(c=>c.getAttribute('data-authority')),
            text: section.innerText, timeline: timeline.map(c=>c.getAttribute('data-entry-id'))};
        })()""")
        check(
            "formal_human" in formal_state["authorities"]
            and "formal_automatic" in formal_state["authorities"]
            and "formal_acceptance" in formal_state["authorities"],
            "UI: formal human decision, earlier automatic conclusion and acceptance are separate authoritative records",
            formal_state["authorities"],
        )
        check(
            js(
                '!document.querySelector(\'[data-testid="history-formal"] [data-authority="local_non_authoritative"]\') && !document.querySelector(\'[data-testid="rejected-entry"]\')'
            ),
            "UI: formal run history is isolated from another run's local receipts and rejected originals",
        )
        check(
            all(
                t in formal_state["text"]
                for t in [
                    "人工接受",
                    "needs_human",
                    "hd-1050",
                    "保留正式回执与审核记录",
                    "仅推进已签收的下游工作",
                ]
            )
            and "正式记录 · 权威" in formal_state["text"],
            "UI: formal human record exposes decision, reason-related conditions, identity and authoritative label",
            formal_state["text"][:1300],
        )
        auto_pos = next(
            (i for i, x in enumerate(formal_state["timeline"]) if "decision:evaldec-1050" in x), -1
        )
        human_pos = next(
            (i for i, x in enumerate(formal_state["timeline"]) if "human:hd-1050" in x), -1
        )
        check(
            0 <= auto_pos < human_pos,
            "UI: timeline keeps earlier automatic decision before the later human decision",
            formal_state["timeline"],
        )
        # Raw fields can be expanded using the native details click.
        click_selector(
            "[data-authority='formal_human'] summary",
            "UI: real mouse expands formal human raw fields",
        )
        human_raw_open = js(
            "document.querySelector('[data-authority=\"formal_human\"] details')?.open === true"
        )
        check(
            human_raw_open, "UI: native details disclosure expands formal human decision raw fields"
        )
        shot_formal = screenshot("03-formal-human.png", "[data-testid='history-formal']")

        # 4. Real UI draft becomes read-only when the live run is sealed underneath it.
        live_id = "run-105-live"
        live = new_run(
            runs,
            live_id,
            base_state(
                live_id,
                "paused",
                tasks=[
                    {
                        "id": "T-105",
                        "status": "NEEDS_HUMAN",
                        "attempt": 0,
                        "retry_limit": 2,
                        "attempts": [],
                    }
                ],
            ),
        )
        navigate(
            f"/runs/{live_id}?tab=interventions",
            "input[name='intervention-choice'][value='reject']",
            "UI: live paused run with NEEDS_HUMAN task presents a real controlled draft",
        )
        live_radios = js(
            "[...document.querySelectorAll('.iv-form-card input[name=\"intervention-choice\"]')].map(el=>el.value)"
        )
        check(
            len(live_radios) >= 3,
            "UI: live task draft offers controlled task choices through radios before sealing",
            live_radios,
        )
        click_selector(
            "input[name='intervention-choice'][value='reject']",
            "UI: real mouse chooses reject on the task draft",
        )
        wait_js(
            "Boolean(document.querySelector('#iv-reason'))",
            "UI: choosing a task decision reveals its required reason field",
        )
        click_selector("#iv-reason", "UI: real mouse focuses reason textarea of the live draft")
        page.call("Input.insertText", {"text": "封存前未提交的真实浏览器草稿，用于核对只读锁定。"})
        wait_js(
            "document.querySelector('#iv-reason')?.value.includes('封存前未提交')",
            "UI: a dirty draft is created in the live page",
        )
        live_state = read_json(live / "state.json")
        live_state["status"] = "sealed"
        write_json(live / "state.json", live_state)
        live_manifest = read_json(live / "manifest.json")
        live_manifest["sealed_at"] = "2026-12-23T05:30:00.000Z"
        write_json(live / "manifest.json", live_manifest)
        click_selector(
            ".iv-rail-foot .iv-secondary",
            "UI: real mouse refreshes authority from disk after the run is sealed",
        )
        wait_js(
            "Boolean(document.querySelector('[data-testid=\"intervention-readonly\"]')) && Boolean(document.querySelector('.iv-form-card'))",
            "UI: dirty draft remains visible as read-only after live sealing",
            30,
        )
        readonly = js("""(() => {
          const form = document.querySelector('.iv-form-card');
          return {note: form.querySelector('[data-testid="intervention-readonly"]').textContent,
            fieldsetDisabled: form.querySelector('fieldset').disabled,
            controlsEffectivelyDisabled: [...form.querySelectorAll('input, textarea, button')].every(el => el.matches(':disabled')),
            submitDisabled: form.querySelector('.iv-primary').disabled,
            radioCount: form.querySelectorAll('input[name="intervention-choice"]').length,
            reasonValue: form.querySelector('#iv-reason')?.value};
        })()""")
        check(
            "运行已封存" in readonly["note"]
            and "不能修改草稿或提交人工操作" in readonly["note"]
            and readonly["fieldsetDisabled"]
            and readonly["controlsEffectivelyDisabled"]
            and readonly["submitDisabled"]
            and readonly["radioCount"] == 0
            and "封存前未提交" in (readonly["reasonValue"] or ""),
            "UI: live sealing removes stale actionable options, retains dirty draft content, and disables every remaining form control and submit with explicit reason",
            readonly,
        )
        shot_sealed = screenshot("04-sealed-readonly.png")

        # A sealed run opened afresh offers no editable draft at all and retains the sealed banner.
        sealed_before = tree_state(runs / "run-105-sealed")
        navigate(
            "/runs/run-105-sealed?tab=interventions",
            ".iv-empty",
            "UI: freshly opened sealed run remains viewable and settles to an empty authoritative view",
        )
        wait_js(
            "Boolean(document.querySelector('.iv-empty')) && !document.querySelector('.iv-form-card')",
            "UI: fresh sealed run exposes no editable draft controls",
        )
        fresh_sealed = js("""({
          page: document.querySelector('.iv-page').innerText,
          editableInputs: document.querySelectorAll('.iv-form-card input, .iv-form-card textarea').length,
          options: document.querySelectorAll('input[name="intervention-choice"]').length,
          empty: document.querySelector('.iv-empty').innerText
        })""")
        check(
            "已封存运行不会回到这里" in fresh_sealed["page"]
            and "当前没有需要你处理的事项" in fresh_sealed["empty"]
            and fresh_sealed["editableInputs"] == 0
            and fresh_sealed["options"] == 0,
            "UI: fresh sealed run communicates sealed non-actionability and has no actionable draft/options or editable controls",
            fresh_sealed,
        )
        shot_sealed_fresh = screenshot("04b-sealed-no-draft.png")
        bypass_key = new_key()
        bypass = js(
            """(async () => {
          const response = await fetch('/api/runs/run-105-sealed/control', {
            method:'POST', headers:{'Content-Type':'application/json','Idempotency-Key':"""
            + json.dumps(bypass_key)
            + """},
            body: JSON.stringify({type:'resume'})
          });
          return {status: response.status, body: await response.text()};
        })()"""
        )
        parsed_bypass = json.loads(bypass["body"])
        check(
            bypass["status"] == 409
            and parsed_bypass.get("ok") is False
            and parsed_bypass.get("error", {}).get("code") == "RUN_SEALED"
            and not (runs / "run-105-sealed" / "control" / f"{bypass_key}.json").exists()
            and tree_state(runs / "run-105-sealed") == sealed_before,
            "UI: page-context direct POST bypassing disabled controls is refused with RUN_SEALED and changes no sealed bytes",
            bypass,
        )
        # Still able to inspect history on sealed run, including surviving local receipts.
        click_tab("历史与回执")
        wait_js(
            "Boolean(document.querySelector('[data-testid=\"history-view\"]')) && Boolean(document.querySelector('[data-testid=\"history-local\"]'))",
            "UI: sealed run remains readable in local-history view",
        )

        # 5. Cross-source isolation and clear only app-local receipts for this run, via actual UI confirm dialog.
        navigate(
            f"/runs/{browser_id}?tab=interventions&iv=history",
            "[data-testid='history-local'] [data-authority='local_non_authoritative']",
            "UI: browser run history reloads with all three independent sources",
        )
        wait_js(
            'document.querySelectorAll(\'[data-testid="history-local"] [data-authority="local_non_authoritative"]\').length === 1 && document.querySelectorAll(\'[data-testid="rejected-entry"]\').length === 3 && document.querySelectorAll(\'[data-testid="history-formal"] [data-history-entry]\').length === 0',
            "UI: local receipt and three rejected originals coexist while another run's formal records do not leak in",
        )
        local_in_timeline = js(
            "[...document.querySelectorAll('[data-testid=\"history-timeline\"] [data-history-entry]')].map(e=>e.getAttribute('data-authority'))"
        )
        check(
            "local_non_authoritative" in local_in_timeline
            and not any(x.startswith("formal_") for x in local_in_timeline),
            "UI: run-scoped timeline includes the non-authoritative local receipt without another run's formal decisions",
            local_in_timeline,
        )
        other_ledgers = [
            p
            for p in (evidence / "user-data" / "local-receipts").glob("*.json")
            if p.name != f"{browser_id}.json"
        ]
        check(
            len(other_ledgers) > 0,
            "UI: another run's persisted local ledger is available to check cross-run isolation",
            len(other_ledgers),
        )
        other_bytes = {p.name: p.read_bytes() for p in other_ledgers}
        rejected_before = tree_state(runs / browser_id / "control" / "rejected")
        formal_before = tree_state(formal_run)
        dialog_before = len(page.dialogs)
        click_selector(
            "[data-testid='history-clear-receipts']", "UI: real mouse clicks clear local receipts"
        )
        wait_js(
            "Boolean(document.querySelector('[data-testid=\"history-notice\"]')) && Boolean(document.querySelector('[data-testid=\"history-local\"] .hv-empty'))",
            "UI: accepted native confirm clears only local section and shows status notice",
        )
        check(
            len(page.dialogs) > dialog_before
            and "只清除这台电脑上的本机回执" in page.dialogs[-1]
            and "不删除编排器正式记录、被拒原件或运行文件" in page.dialogs[-1],
            "UI: native browser confirm explicitly limits clearing to local receipts",
            page.dialogs[-1],
        )
        notice_text = js("document.querySelector('[data-testid=\"history-notice\"]').textContent")
        local_empty = js("document.querySelector('[data-testid=\"history-local\"]').innerText")
        check(
            "已清除" in notice_text or "清除" in notice_text,
            "UI: clear operation reports its local-only result",
            notice_text,
        )
        check(
            "损坏" not in local_empty
            and "不可读" not in local_empty
            and "还没有本机提交或失败回执" in local_empty,
            "UI: cleared readable local section is empty rather than damaged/unreadable",
            local_empty,
        )
        remaining_rejected = js(
            "document.querySelectorAll('[data-testid=\"rejected-entry\"]').length"
        )
        remaining_formal = js(
            "document.querySelectorAll('[data-testid=\"history-formal\"] [data-history-entry]').length"
        )
        check(
            remaining_rejected == 3 and remaining_formal == 0,
            "UI: clearing local receipts leaves rejected originals visible and still keeps other runs' formal records isolated",
            {"rejected": remaining_rejected, "formal": remaining_formal},
        )
        check(
            tree_state(runs / browser_id / "control" / "rejected") == rejected_before
            and tree_state(formal_run) == formal_before
            and queued.is_file(),
            "UI: clear leaves rejected bytes, formal archive and queued commands untouched",
        )
        check(
            {p.name: p.read_bytes() for p in other_ledgers} == other_bytes,
            "UI: clearing current run leaves every other run's local ledger byte-identical",
        )
        after_clear = service.receipt_ledger(browser_id)
        check(
            after_clear.get("receipts") == [] and after_clear.get("readable") is True,
            "UI: service confirms cleared run ledger is empty and readable",
            after_clear,
        )
        shot_cleared = screenshot("05-cleared-local-only.png", "[data-testid='history-local']")

        severe = []
        for event in page.events:
            method = event.get("method")
            params = event.get("params", {})
            if method == "Runtime.exceptionThrown":
                severe.append(params.get("exceptionDetails", {}).get("text", "page exception"))
            elif method == "Log.entryAdded" and params.get("entry", {}).get("level") == "error":
                text = params.get("entry", {}).get("text", "")
                # Chromium may log generic resource-load failures for probes that
                # the UI intentionally handles. Asset and control failures are
                # checked with their URL below instead of treating them as JS errors.
                if not text.startswith("Failed to load resource:"):
                    severe.append(text)
            elif method == "Network.responseReceived":
                status = params.get("response", {}).get("status", 0)
                url = params.get("response", {}).get("url", "")
                path = urlparse(url).path
                # Missing code/style/font assets are real UI defects; API probes
                # handled by the UI are not. The deliberate sealed bypass is 409.
                static_asset = path.startswith("/assets/") or path.endswith(
                    (".js", ".mjs", ".css", ".woff2", ".woff", ".ttf")
                )
                if int(status) >= 400 and (
                    static_asset or (path.rstrip("/").endswith("/control") and int(status) != 409)
                ):
                    severe.append(f"unexpected HTTP {status}: {url}")
        check(
            not severe,
            "UI: real browser session records no uncaught JS exceptions, missing assets or unexpected control failures",
            severe,
        )
        return {
            "browser": "headless Chromium via local CDP",
            "screenshots": [
                shot_waiting,
                shot_rejected,
                shot_formal,
                shot_sealed,
                shot_sealed_fresh,
                shot_cleared,
            ],
            "waiting": shot_waiting,
            "rejected": shot_rejected,
            "formal": shot_formal,
            "sealed": shot_sealed,
            "sealed_fresh": shot_sealed_fresh,
            "dialogs": list(page.dialogs),
        }
    finally:
        if page is not None:
            page.close()
        if os.name == "nt":
            # Chromium can relaunch itself: the Popen handle may be a launcher
            # that exits while a new browser process owns the whole tree.
            # Target only processes carrying this run's unique profile path.
            cleanup = (
                f"$needle = '{profile}'; "
                "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
                "Where-Object { $_.CommandLine -and $_.CommandLine.Contains($needle) } | "
                "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
            )
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cleanup],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            time.sleep(0.4)
        elif proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        chrome_log.close()
        shutil.rmtree(profile, ignore_errors=True)
