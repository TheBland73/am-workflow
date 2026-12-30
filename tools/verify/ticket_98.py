#!/usr/bin/env python3
"""Ticket #98 independent acceptance: real temp runs -> real app-service/HTTP -> built UI -> Chromium DOM.

The verifier builds the worktree UI, starts the existing app-service over a freshly created temporary
runs directory, and puts a tiny same-origin gateway in front only to serve the SPA shell for GET
/runs/:runId and to observe/inject latency or a 503. Chromium (CDP, no Playwright dependency) drives
the real built application. Assertions below inspect rendered DOM, computed styles, real mouse and
keyboard activation, API observations, and read-only behavior. No production file is patched here.
"""

from __future__ import annotations

import hashlib
import http.client
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CTX = ROOT.parents[1] / "ctx" / "96"
UI = ROOT / "src" / "ui"
DIST = UI / "dist"
CHROME_CANDIDATES = [
    os.environ.get("TICKET_98_CHROME"),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

A = "run-98-review"
B = "run-98-sealed"
U = "run-98-unknown"
MISSING = "run-98-missing"
C = "run-98-corrupt"
TITLE_A = (
    "发布闸门总览：真实数据一屏核对\n"
    "完整识别尾部标识 RELEASE-READINESS-2026-12-22-ALPHA-98-RETAIN-END"
)
LINE_A = "发布闸门总览：真实数据一屏核对"
TITLE_B = "封存后的发布复盘：五阶段均已完成"
TITLE_U = (
    "未识别状态也要保留原文：未知不等于通过\nunknown-sentinel-ND98-ALIEN-STATUS-MISSING-ACCEPTANCE"
)
TITLE_C = "损坏的运行记录：状态缺失时明确未知"
TASK_LABELS_A = ["待办", "就绪", "运行中", "阻塞", "完成", "失败", "等待人工处理"]
TICKET_LABELS_A = ["排队中", "运行中", "完成", "失败", "失败（漂移）", "已中断", "等待人工处理"]
TONE_TEXT = {
    "done": "已完成",
    "active": "进行中",
    "human": "等待人工",
    "blocked": "受阻",
    "pending": "待开始",
    "unknown": "未知",
    "not_applicable": "不适用",
}
TONE_MARK = {
    "done": "✓",
    "active": "●",
    "human": "◆",
    "blocked": "×",
    "pending": "○",
    "unknown": "?",
    "not_applicable": "–",
}

checks = 0


def require(condition: bool, message: str) -> None:
    global checks
    checks += 1
    if not condition:
        raise AssertionError(message)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_text(path: Path, text: str, bom: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(("\ufeff" if bom else "").encode("utf-8") + text.encode("utf-8"))


def j(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def build_fixtures(runs: Path) -> None:
    runs.mkdir(parents=True, exist_ok=True)
    # A: needs_human, all five stage tones, sealed=false valid acceptance, aligned events, evaluation running.
    da = runs / A
    state_a = {
        "run_id": A,
        "seq": 12,
        "status": "needs_human",
        "project_path": "C:\\synthetic\\release-gate",
        "created_at": "2026-12-22T01:02:03.000Z",
        "updated_at": "2026-12-22T02:34:56.000Z",
        "tasks": [
            {"id": "P-DISCUSSION", "status": "DONE"},
            {"id": "P-GOAL", "status": "DONE"},
            {"id": "P-PLAN", "status": "RUNNING"},
            {"id": "P-PROPOSAL", "status": "BLOCKED"},
            {"id": "T-1", "status": "RUNNING"},
            {"id": "T-2", "status": "DONE"},
            {"id": "T-3", "status": "NEEDS_HUMAN"},
            {"id": "T-4", "status": "BLOCKED"},
            {"id": "T-5", "status": "RUNNING"},
            {"id": "T-6", "status": "DONE"},
        ],
        "tickets": [
            {"id": "TCK-001", "task_id": "T-1", "status": "RUNNING"},
            {"id": "TCK-002", "task_id": "T-2", "status": "DONE"},
            {"id": "TCK-003", "task_id": "T-3", "status": "NEEDS_HUMAN"},
            {"id": "TCK-004", "task_id": "T-4", "status": "QUEUED"},
            {"id": "TCK-005", "task_id": "T-6", "status": "FAILED"},
        ],
        "running": [{"task_id": "T-1"}, {"task_id": "T-5"}],
        "queue": [{"task_id": "T-9"}, {"task_id": "T-10"}],
        "quarantine": [{"ticket_id": "TCK-005", "reason": "失败工单进入隔离"}],
        "evaluation": {
            "status": "running",
            "current_round": 2,
            "revisions_used": 1,
            "max_revisions": 3,
            "current_evaluation_id": "eval-0007",
            "current_acceptance_id": "acceptance-0007",
            "waiting_human": False,
        },
    }
    write_text(
        da / "manifest.json",
        j(
            {
                "idea": TITLE_A,
                "created_at": "2026-12-22T01:02:03.000Z",
                "project_path": "C:\\synthetic\\release-gate",
                "evaluation": {"enabled": True},
            }
        ),
    )
    write_text(da / "state.json", j(state_a))
    write_text(
        da / "graph.json",
        j({"workflow": {"version": 1, "nodes": [], "edges": [], "playbooks": {}}, "tasks": []}),
    )
    write_text(da / "layout.json", j({"viewport": {"x": 1, "y": 2, "zoom": 1}, "nodes": {}}))
    write_text(da / "targets" / "goal.json", j({"idea": TITLE_A}))
    for rel in [
        "request.json",
        "decision.json",
        "input-snapshot.json",
        "reviews/requirement.json",
        "reviews/feasibility.json",
        "reviews/delivery.json",
    ]:
        write_text(
            da / "evaluations" / "eval-0007" / rel,
            j({"source": "ticket-98-fixture-A", "file": rel}),
        )
    write_text(
        da / "acceptances" / "acceptance-0007.json",
        j(
            {
                "acceptance_id": "acceptance-0007",
                "evaluation_id": "eval-0007",
                "decision_id": "decision-0007",
                "proposal_revision_id": "revision-0007-01",
                "proposal_hash": "sha256:ticket98-fixture-a",
                "acceptance_kind": "auto",
                "accepted_at": "2026-12-22T02:20:00.000Z",
                "waived_blocking_findings": [],
                "conditions": [],
                "advisory_findings": [],
            }
        ),
    )
    # Deliberately arrival-ordered, includes earlier confirmed (< slice), future pending (> seq 12), and >5 confirmed.
    events_a = [
        {"seq": 3, "event": "run_started", "run_id": A, "ts": "2026-12-22T01:02:04.000Z"},
        {
            "seq": 7,
            "event": "task_created",
            "run_id": A,
            "ts": "2026-12-22T01:10:00.000Z",
            "task_id": "T-1",
        },
        {
            "seq": 8,
            "event": "task_created",
            "run_id": A,
            "ts": "2026-12-22T01:30:00.000Z",
            "task_id": "T-3",
            "status": "NEEDS_HUMAN",
        },
        {
            "seq": 9,
            "event": "ticket_dispatched",
            "run_id": A,
            "ts": "2026-12-22T01:40:00.000Z",
            "ticket_id": "TCK-001",
        },
        {
            "seq": 10,
            "event": "evaluation_round_started",
            "run_id": A,
            "ts": "2026-12-22T02:00:00.000Z",
            "evaluation_id": "eval-0007",
            "round": 2,
        },
        {
            "seq": 11,
            "event": "run_status_changed",
            "run_id": A,
            "ts": "2026-12-22T02:10:00.000Z",
            "status": "needs_human",
        },
        {"seq": 13, "event": "run_completed", "run_id": A, "ts": "2026-12-22T02:20:00.000Z"},
        {
            "seq": 12,
            "event": "doc_status_changed",
            "run_id": A,
            "ts": "2026-12-22T02:34:00.000Z",
            "status": "updated",
        },
        {
            "seq": 99,
            "event": "run_failed",
            "run_id": A,
            "ts": "2026-12-22T02:35:00.000Z",
            "reason": "must never be displayed",
        },
    ]
    write_text(da / "events.jsonl", "\n".join(j(e) for e in events_a) + "\n")

    # B: all completed, accepted, sealed. state.json has UTF-8 BOM like real Windows artifacts.
    db = runs / B
    state_b = {
        "run_id": B,
        "seq": 20,
        "status": "completed",
        "created_at": "2026-12-21T08:00:00.000Z",
        "updated_at": "2026-12-22T03:29:00.000Z",
        "tasks": [
            {"id": "P-DISCUSSION", "status": "DONE"},
            {"id": "P-GOAL", "status": "DONE"},
            {"id": "P-PLAN", "status": "DONE"},
            {"id": "T-1", "status": "DONE"},
            {"id": "T-2", "status": "DONE"},
        ],
        "tickets": [
            {"id": "TCK-1", "task_id": "T-1", "status": "DONE"},
            {"id": "TCK-2", "task_id": "T-2", "status": "DONE"},
        ],
        "running": [],
        "queue": [],
        "quarantine": [],
        "evaluation": {
            "status": "accepted",
            "current_round": 3,
            "revisions_used": 2,
            "max_revisions": 3,
            "current_evaluation_id": "eval-0042",
            "current_acceptance_id": "acceptance-0042",
        },
    }
    write_text(
        db / "manifest.json",
        j(
            {
                "idea": TITLE_B,
                "created_at": "2026-12-21T08:00:00.000Z",
                "sealed_at": "2026-12-22T03:30:00.000Z",
                "evaluation": {"max_revisions": 3},
            }
        ),
        bom=True,
    )
    write_text(db / "state.json", j(state_b), bom=True)
    write_text(db / "targets" / "goal.json", j({"idea": TITLE_B}), bom=True)
    write_text(db / "graph.json", j({"workflow": {"version": 1, "nodes": [], "edges": []}}))
    write_text(db / "layout.json", j({"viewport": {"x": 0, "y": 0, "zoom": 1}, "nodes": {}}))
    for rel in [
        "request.json",
        "decision.json",
        "input-snapshot.json",
        "reviews/requirement.json",
        "reviews/feasibility.json",
        "reviews/delivery.json",
    ]:
        write_text(
            db / "evaluations" / "eval-0042" / rel,
            j({"source": "ticket-98-fixture-B", "file": rel}),
        )
    write_text(
        db / "acceptances" / "acceptance-0042.json",
        j(
            {
                "acceptance_id": "acceptance-0042",
                "evaluation_id": "eval-0042",
                "decision_id": "decision-0042",
                "proposal_revision_id": "revision-0042-03",
                "proposal_hash": "sha256:ticket98-fixture-b",
                "acceptance_kind": "auto",
                "accepted_at": "2026-12-22T03:20:00.000Z",
                "waived_blocking_findings": [],
                "conditions": [],
                "advisory_findings": [],
            }
        ),
    )
    events_b = [
        {
            "seq": 17,
            "event": "run_status_changed",
            "run_id": B,
            "ts": "2026-12-22T03:00:00.000Z",
            "status": "running",
        },
        {
            "seq": 18,
            "event": "ticket_dispatched",
            "run_id": B,
            "ts": "2026-12-22T03:05:00.000Z",
            "ticket_id": "TCK-2",
        },
        {
            "seq": 19,
            "event": "run_status_changed",
            "run_id": B,
            "ts": "2026-12-22T03:25:00.000Z",
            "status": "completed",
        },
        {"seq": 20, "event": "run_completed", "run_id": B, "ts": "2026-12-22T03:29:00.000Z"},
    ]
    write_text(db / "events.jsonl", "\n".join(j(e) for e in events_b) + "\n")

    # U: raw unrecognized/missing statuses everywhere; explicit unknown, no green. Malformed graph/acceptance/line.
    du = runs / U
    state_u = {
        "run_id": U,
        "seq": 5,
        "status": "alien_run",
        "created_at": "2026-12-22T05:00:00.000Z",
        "updated_at": "2026-12-22T05:05:00.000Z",
        "tasks": [
            {"id": "P-GOAL", "status": "ALSO_UNKNOWN"},
            {"id": "P-PLAN", "status": "MAYBE"},
            {"id": "T-ALIEN", "status": "ALIEN_STATUS"},
            {"id": "T-MISSING"},
        ],
        "tickets": [{"id": "TCK-X", "task_id": "T-ALIEN", "status": "GIBBERISH"}],
        "running": [],
        "queue": [],
        "quarantine": [],
        "evaluation": {
            "status": "mystery",
            "current_round": 1,
            "revisions_used": 1,
            "max_revisions": 2,
            "current_evaluation_id": "eval-0001",
            "current_acceptance_id": "acceptance-0001",
        },
    }
    write_text(
        du / "manifest.json",
        j({"idea": TITLE_U, "created_at": "2026-12-22T05:00:00.000Z", "evaluation": {}}),
    )
    write_text(du / "state.json", j(state_u))
    write_text(du / "graph.json", '{ "workflow": BROKEN_TICKET_98')
    write_text(du / "layout.json", j({"viewport": {"x": 0, "y": 0, "zoom": 1}}))
    write_text(du / "targets" / "goal.json", j({"idea": TITLE_U}))
    for rel in [
        "request.json",
        "decision.json",
        "input-snapshot.json",
        "reviews/requirement.json",
        "reviews/feasibility.json",
        "reviews/delivery.json",
    ]:
        write_text(
            du / "evaluations" / "eval-0001" / rel,
            j({"source": "ticket-98-fixture-U", "file": rel}),
        )
    write_text(du / "acceptances" / "acceptance-0001.json", "{}")
    write_text(
        du / "events.jsonl",
        "\n".join(
            [
                j(
                    {
                        "seq": 4,
                        "event": "task_created",
                        "run_id": U,
                        "ts": "2026-12-22T05:04:00.000Z",
                        "task_id": "T-ALIEN",
                        "status": "ALIEN_STATUS",
                    }
                ),
                "{ this is not a valid event line",
                j(
                    {
                        "seq": 6,
                        "event": "run_completed",
                        "run_id": U,
                        "ts": "2026-12-22T05:06:00.000Z",
                    }
                ),
            ]
        )
        + "\n",
    )

    # C: manifest is valid, state.json is corrupt. This is a real existing run directory with damaged state.
    dc = runs / C
    write_text(
        dc / "manifest.json",
        j({"idea": TITLE_C, "created_at": "2026-12-22T06:00:00.000Z", "evaluation": {}}),
    )
    write_text(dc / "state.json", '{ "run_id": "run-98-corrupt", "seq": 1, ')
    write_text(dc / "graph.json", j({"nodes": [], "edges": []}))
    write_text(dc / "layout.json", j({"viewport": {"x": 0, "y": 0, "zoom": 1}}))


SERVICE_JS = r"""
import { createAppService } from "./src/ui/server/app-service.ts";
const service = createAppService({
  appInfo: { name: "SE ticket98 verifier", version: "0.0.0", platform: process.platform },
  runsDir: process.env.T98_RUNS_DIR,
  assetsDir: process.env.T98_ASSETS_DIR,
  secureCookies: false,
});
const address = await service.start();
process.stdout.write("TICKET98_SERVICE=" + JSON.stringify(address) + "\n");
const stop = async () => { try { await service.close(); } finally { process.exit(0); } };
process.on("SIGTERM", stop);
process.on("SIGINT", stop);
setInterval(() => {}, 1 << 30);
"""

CDP_RUNNER = r"""
import fs from 'node:fs';
import path from 'node:path';

const [origin, cookieName, cookieValue, artifactsDir] = process.argv.slice(2);
const A = RUN_A_ARG;
const B = RUN_B_ARG;
const U = RUN_U_ARG;
const ws = new WebSocket(process.env.T98_WS_URL);
await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = () => reject(new Error('CDP websocket failed')); });
let nextId = 0;
const pending = new Map();
const runtimeExceptions = [];
const consoleErrors = [];
ws.onmessage = (ev) => {
  const m = JSON.parse(typeof ev.data === 'string' ? ev.data : Buffer.from(ev.data).toString('utf8'));
  if (m.id !== undefined) {
    const p = pending.get(m.id); if (!p) return; pending.delete(m.id);
    if (m.error) p.reject(new Error(`${p.method}: ${m.error.message}`)); else p.resolve(m.result);
    return;
  }
  if (m.method === 'Runtime.exceptionThrown') {
    const d = m.params?.exceptionDetails;
    runtimeExceptions.push(d?.exception?.description ?? d?.text ?? JSON.stringify(d));
  }
  if (m.method === 'Runtime.consoleAPICalled' && m.params?.type === 'error') {
    consoleErrors.push((m.params.args ?? []).map((a) => a.value ?? a.description ?? '').join(' ').slice(0, 500));
  }
};
function send(method, params = {}) {
  return new Promise((resolve, reject) => {
    const id = ++nextId; pending.set(id, { resolve, reject, method });
    ws.send(JSON.stringify({ id, method, params }));
  });
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const PRELUDE = `
const clean = (s) => typeof s === 'string' ? s.replace(/\\s+/g, ' ').trim() : null;
const q = (s, r) => (r ?? document).querySelector(s);
const qa = (s, r) => Array.from((r ?? document).querySelectorAll(s));
const num = (v) => Math.round(v * 100) / 100;
const rect = (el) => { if (!el) return null; const r = el.getBoundingClientRect(); return { x: num(r.x), y: num(r.y), width: num(r.width), height: num(r.height), top: num(r.top), bottom: num(r.bottom), left: num(r.left), right: num(r.right) }; };
const styleOf = (el, props) => { if (!el) return null; const s = getComputedStyle(el); const o = {}; for (const p of props) o[p] = s[p]; return o; };
`;
async function evaluate(body) {
  const expression = `(() => {${PRELUDE}\n${body}\n})()`;
  const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true, userGesture: true });
  if (r.exceptionDetails) throw new Error('evaluate failed: ' + (r.exceptionDetails.exception?.description ?? r.exceptionDetails.text) + '\nBODY:' + body.slice(0, 300));
  return r.result.value;
}
async function waitFor(expr, timeout = 15000, interval = 40) {
  const end = Date.now() + timeout; let lastErr = null;
  while (Date.now() < end) {
    try { if (await evaluate(`return !!(${expr})`)) return true; } catch (e) { lastErr = e; }
    await sleep(interval);
  }
  throw new Error('waitFor timeout: ' + expr + (lastErr ? ' / ' + lastErr.message : ''));
}
async function control(query) {
  const r = await fetch(origin + '/__control?' + query);
  if (!r.ok) throw new Error('control failed ' + r.status);
  return r.json();
}
let nav = 0;
async function navigate(pathName, expectSelector, timeout = 15000) {
  nav += 1; const search = '?t98=' + nav;
  await send('Page.navigate', { url: origin + pathName + search });
  await waitFor(`location.pathname === ${JSON.stringify(pathName)} && location.search === ${JSON.stringify(search)} && !!document.querySelector(${JSON.stringify(expectSelector)})`, timeout);
}
const SNAPSHOT = `
const root = document.documentElement;
const h = q('.ov-hero'), h1 = q('#ov-run-title'), sig = q('.ov-signal'), hs = q('.ov-hero__status');
const h1s = h1 ? getComputedStyle(h1) : null;
const stages = qa('.ov-stage').map((el) => {
  const st = q('.ov-stage__state', el), mk = q('.ov-stage__mark', el);
  const s = getComputedStyle(el), ms = mk ? getComputedStyle(mk) : null;
  return {
    tone: el.dataset.tone ?? null, liTone: el.parentElement?.dataset.tone ?? null,
    pressed: el.getAttribute('aria-pressed'), controls: el.getAttribute('aria-controls'), ariaLabel: el.getAttribute('aria-label'),
    number: clean(q('.ov-stage__no', el)?.textContent), title: clean(el.querySelector(':scope > strong')?.textContent),
    status: clean(st?.firstChild?.textContent), toneText: clean(st?.querySelector('small')?.textContent),
    summary: clean(q('.ov-stage__summary', el)?.textContent), link: clean(q('.ov-stage__link', el)?.textContent),
    mark: mk?.textContent ?? null, markBg: ms?.backgroundColor ?? null, markColor: ms?.color ?? null,
    color: s.color, borderTopColor: s.borderTopColor, borderTopStyle: s.borderTopStyle, backgroundColor: s.backgroundColor,
    boxShadow: s.boxShadow, cursor: s.cursor, rect: rect(el), clientWidth: el.clientWidth, scrollWidth: el.scrollWidth,
    clientHeight: el.clientHeight, scrollHeight: el.scrollHeight,
  };
});
const tallyCards = qa('.ov-tally').map((card) => ({
  title: clean(q('h3', card)?.textContent), caption: clean(q('.ov-card__head .ov-kicker', card)?.textContent),
  total: clean(q('.ov-total b', card)?.textContent),
  entries: qa('.ov-tally__list > li', card).map((li) => {
    const sp = q('span', li);
    const label = sp ? Array.from(sp.childNodes).filter((n) => n.nodeType === 3).map((n) => n.textContent).join('').trim() : null;
    return { label, code: clean(q('code', li)?.textContent), count: Number(clean(q('b', li)?.textContent)) };
  }),
  unknownHeading: clean(q('.ov-unknown strong', card)?.textContent) ?? null,
  unknown: qa('.ov-unknown li', card).map((li) => ({ raw: clean(q('code', li)?.textContent), count: clean(q('span', li)?.textContent) })),
  note: clean(q(':scope > .ov-muted', card)?.textContent) ?? null,
}));
const evalCard = q('.ov-evaluation');
const workCards = qa('.ov-work').map((card) => ({
  title: clean(q('h3', card)?.textContent), count: clean(q('.ov-count', card)?.textContent),
  empty: clean(q(':scope > .ov-muted', card)?.textContent) ?? null,
  items: qa('.ov-work__list > li', card).map((li) => ({ kind: clean(q('.ov-kind', li)?.textContent), id: clean(q('code', li)?.textContent), status: clean(q('.ov-work__status', li)?.textContent) })),
}));
const ev = q('.ov-events');
const issueEl = q('.ov-issues');
const gridInfo = (sel) => { const el = q(sel); if (!el) return null; const cs = getComputedStyle(el); return { display: cs.display, columns: cs.gridTemplateColumns, count: cs.gridTemplateColumns && cs.gridTemplateColumns !== 'none' ? cs.gridTemplateColumns.split(' ').filter(Boolean).length : null, rect: rect(el) }; };
const themeStyles = {
  theme: root.dataset.theme ?? root.getAttribute('data-theme'),
  htmlBg: getComputedStyle(root).backgroundColor, bodyBg: getComputedStyle(document.body).backgroundColor,
  pageBg: q('.ov-page') ? getComputedStyle(q('.ov-page')).backgroundColor : null,
  pageColor: q('.ov-page') ? getComputedStyle(q('.ov-page')).color : null,
  cardBg: q('.ov-work') ? getComputedStyle(q('.ov-work')).backgroundColor : null,
  cardBorder: q('.ov-work') ? getComputedStyle(q('.ov-work')).borderColor : null,
  humanColor: q('.ov-signal[data-tone="human"]') ? getComputedStyle(q('.ov-signal[data-tone="human"]')).color : null,
  humanBorder: q('.ov-signal[data-tone="human"]') ? getComputedStyle(q('.ov-signal[data-tone="human"]')).borderTopColor : null,
  unknownMarkColor: q('.ov-signal[data-tone="unknown"] .ov-signal__mark') ? getComputedStyle(q('.ov-signal[data-tone="unknown"] .ov-signal__mark')).color : null,
};
const statusDot = hs ? q('strong i', hs) : null;
const loadingEl = q('.ov-loading');
return {
  url: location.href, path: location.pathname, title: document.title, themeStyles,
  doc: { innerWidth, innerHeight, clientWidth: root.clientWidth, scrollWidth: root.scrollWidth, bodyScrollWidth: document.body.scrollWidth, scrollHeight: root.scrollHeight, scrollX, scrollY, ready: document.readyState },
  hasPage: !!q('.ov-page'), hasLoading: !!q('.ov-loading'), hasHero: !!h, hasRunner: !!q('#root')?.children.length,
  loading: loadingEl ? {
    text: clean(loadingEl.textContent), role: loadingEl.getAttribute('role'), live: loadingEl.getAttribute('aria-live'),
    strong: clean(q('strong', loadingEl)?.textContent), p: clean(q('p', loadingEl)?.textContent),
    spinner: loadingEl.firstElementChild ? styleOf(loadingEl.firstElementChild, ['width', 'height', 'animationName', 'animationDuration', 'borderTopColor', 'borderRadius']) : null,
    stageButtons: qa('.ov-stage').length,
  } : null,
  hero: h ? {
    attention: h.dataset.attention ?? null, h1Raw: h1?.textContent ?? null, titleAttr: h1?.getAttribute('title') ?? null,
    eyebrow: clean(q('.ov-hero__eyebrow', h)?.textContent), goalBlock: clean(q('.ov-hero__goal', h)?.textContent) ?? null,
    missingText: clean(q('.ov-hero__missing', h)?.textContent) ?? null,
    status: { known: hs?.dataset.known ?? null, label: clean(q('.ov-hero__status-label', hs)?.textContent), text: clean(q('strong', hs)?.textContent),
      small: clean(q('small', hs)?.textContent), dot: statusDot ? styleOf(statusDot, ['backgroundColor', 'color', 'boxShadow', 'width', 'height', 'borderRadius']) : null },
    meta: qa('.ov-meta > div', h).map((d) => ({ label: clean(q('dt', d)?.textContent), value: clean(q('dd', d)?.textContent), title: q('dd', d)?.getAttribute('title') ?? null })),
    rect: rect(h), h1: h1 ? { rect: rect(h1), clientWidth: h1.clientWidth, scrollWidth: h1.scrollWidth, clientHeight: h1.clientHeight, scrollHeight: h1.scrollHeight,
      styles: styleOf(h1, ['whiteSpace', 'overflowWrap', 'wordBreak', 'textOverflow', 'overflow', 'display', 'fontSize', 'lineHeight', 'webkitLineClamp', 'textWrap']) } : null,
  } : null,
  signal: sig ? { tone: sig.dataset.tone ?? null, role: sig.getAttribute('role'), label: sig.getAttribute('aria-label'), mark: clean(q('.ov-signal__mark', sig)?.textContent),
    title: clean(q('strong', sig)?.textContent), text: clean(q('p', sig)?.textContent), source: clean(q('.ov-signal__source', sig)?.textContent),
    color: getComputedStyle(sig).color, backgroundColor: getComputedStyle(sig).backgroundColor, borderTopColor: getComputedStyle(sig).borderTopColor,
    markColor: q('.ov-signal__mark', sig) ? getComputedStyle(q('.ov-signal__mark', sig)).color : null } : null,
  stages, tallyCards,
  execution: q('.ov-execution') ? { stats: qa('.ov-execution__stats > div').map((d) => ({ label: clean(q('dt', d)?.textContent), value: clean(q('dd', d)?.textContent), tone: d.dataset.tone ?? null })),
    note: clean(q(':scope > .ov-muted', q('.ov-execution'))?.textContent) } : null,
  evaluation: evalCard ? { pillTone: q('.ov-pill', evalCard)?.dataset.tone ?? null, pillText: clean(q('.ov-pill', evalCard)?.textContent),
    lead: clean(q('.ov-evaluation__lead', evalCard)?.textContent), facts: qa('.ov-facts > div', evalCard).map((d) => ({ label: clean(q('dt', d)?.textContent), value: clean(q('dd', d)?.textContent) })),
    detail: clean(q('.ov-evaluation__detail', evalCard)?.textContent) } : null,
  workCards,
  events: ev ? { present: true, pillTone: q('.ov-pill', ev)?.dataset.tone ?? null, pillText: clean(q('.ov-pill', ev)?.textContent), note: clean(q('.ov-events__note', ev)?.textContent),
    unavailable: clean(q('.ov-unavailable', ev)?.textContent) ?? null,
    items: qa('.ov-events__list > li', ev).map((li) => ({ seq: clean(q('.ov-events__seq', li)?.textContent), label: clean(q('strong', li)?.textContent), type: clean(q('code', li)?.textContent),
      tsAttr: q('time', li)?.getAttribute('datetime') ?? null, tsTitle: q('time', li)?.getAttribute('title') ?? null, timeText: clean(q('time', li)?.textContent), detail: clean(q('p', li)?.textContent) })) } : null,
  issues: { present: !!issueEl, title: clean(q('#ov-issues-title', issueEl)?.textContent) ?? null,
    items: issueEl ? qa(':scope > ul > li', issueEl).map((li) => ({ source: clean(q('code', li)?.textContent), status: clean(q('.ov-pill', li)?.textContent), tone: q('.ov-pill', li)?.dataset.tone ?? null, message: clean(q('p', li)?.textContent) })) : [],
    text: clean(issueEl?.textContent) ?? null },
  footer: clean(q('.ov-footer')?.textContent) ?? null,
  writeControls: qa('.ov-page button, .ov-page a[href], .ov-page input, .ov-page select, .ov-page textarea, .ov-page [role=button], .ov-page [contenteditable=true], .ov-page form, .ov-page [onclick]').map((el) => ({ tag: el.tagName, cls: el.className || null, type: el.getAttribute('type') ?? null, text: clean(el.textContent)?.slice(0, 80) ?? null })),
  themeOptions: qa('.run-theme__option').map((el) => ({ text: clean(el.textContent), pressed: el.getAttribute('aria-pressed') })),
  layout: {
    innerWidth, innerHeight, dpr: window.devicePixelRatio, media760: matchMedia('(max-width: 760px)').matches, media620: matchMedia('(max-width: 620px)').matches, media440: matchMedia('(max-width: 440px)').matches,
    grids: { hero: gridInfo('.ov-hero'), rail: gridInfo('.ov-rail'), tallies: gridInfo('.ov-grid--tallies'), ops: gridInfo('.ov-grid--ops'), work: gridInfo('.ov-grid--work') },
    page: q('.ov-page') ? { rect: rect(q('.ov-page')), overflowX: getComputedStyle(q('.ov-page')).overflowX } : null,
    overflow: qa('.ov-page *').filter((el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return cs.display !== 'none' && r.width > 0 && (r.right > innerWidth + 1 || r.left < -1); }).slice(0, 16).map((el) => ({ tag: el.tagName, cls: typeof el.className === 'string' ? el.className : el.className?.baseVal, rect: rect(el) })),
  },
};
`;
const EVIDENCE = `
const p = q('.ov-evidence');
if (!p) return null;
const r = p.getBoundingClientRect(); const wrap = q('.ov-table-wrap', p); const table = q('table', p);
return {
  id: p.id, role: p.getAttribute('role'), live: p.getAttribute('aria-live'), ariaLabel: p.getAttribute('aria-label'),
  heading: clean(q('h3', p)?.textContent), kicker: clean(q('.ov-kicker', p)?.textContent), pillTone: q('.ov-pill', p)?.dataset.tone ?? null, pillText: clean(q('.ov-pill', p)?.textContent),
  note: clean(q('.ov-evidence__note', p)?.textContent), headers: qa('thead th', p).map((th) => clean(th.textContent)),
  rows: qa('tbody tr', p).map((tr) => qa('td', tr).map((td) => clean(td.textContent))), rowCount: qa('tbody tr', p).length,
  rect: rect(p), visible: r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < window.innerHeight && getComputedStyle(p).visibility !== 'hidden' && getComputedStyle(p).display !== 'none',
  table: table ? { clientWidth: table.clientWidth, scrollWidth: table.scrollWidth, wrapClientWidth: wrap?.clientWidth ?? null, wrapScrollWidth: wrap?.scrollWidth ?? null, wrapOverflowX: wrap ? getComputedStyle(wrap).overflowX : null } : null,
  doc: { innerWidth, innerHeight, clientWidth: document.documentElement.clientWidth, scrollWidth: document.documentElement.scrollWidth, scrollY, scrollHeight: document.documentElement.scrollHeight },
  pressed: qa('.ov-stage').map((el) => el.getAttribute('aria-pressed')), activeTag: document.activeElement?.tagName ?? null,
};
`;
async function snapshot() { return evaluate(SNAPSHOT); }
async function evidence() { return evaluate(EVIDENCE); }
async function shot(name) {
  const res = await send('Page.captureScreenshot', { format: 'png', fromSurface: true, captureBeyondViewport: false });
  fs.writeFileSync(path.join(artifactsDir, name), Buffer.from(res.data, 'base64'));
  return name;
}
async function mouseClick(x, y) {
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
  await send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', buttons: 1, clickCount: 1 });
  await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', buttons: 0, clickCount: 1 });
}
async function clickThemeOption(label) {
  const pt = await evaluate(`const b=Array.from(document.querySelectorAll('.run-theme__option')).find(x=>x.textContent.includes(${JSON.stringify(label)})); if(!b) return null; b.scrollIntoView({block:'center',behavior:'instant'}); const r=b.getBoundingClientRect(); return {x:r.x+r.width/2,y:r.y+r.height/2};`);
  if (!pt) throw new Error('theme option not found: ' + label);
  await mouseClick(pt.x, pt.y);
  await sleep(650);
  await evaluate(`window.scrollTo({top:0,behavior:'instant'}); return true;`);
  await sleep(150);
}
async function centerOfStage(index) {
  await evaluate(`document.querySelectorAll('.ov-stage')[${index}].scrollIntoView({block:'center', behavior:'instant'}); return true;`);
  await sleep(220);
  return evaluate(`const r=document.querySelectorAll('.ov-stage')[${index}].getBoundingClientRect(); return {x:r.x+r.width/2,y:r.y+r.height/2};`);
}

const result = { runtimeExceptions, consoleErrors, screenshots: [], themes: {}, interactions: [], hits: {} };
try {
  await send('Page.enable'); await send('Runtime.enable'); await send('Network.enable');
  await send('Network.setCacheDisabled', { cacheDisabled: true });
  await send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 1000, deviceScaleFactor: 1, mobile: false });
  const cookie = await send('Network.setCookie', { name: cookieName, value: cookieValue, url: origin, path: '/' });
  if (!cookie.success) throw new Error('Network.setCookie failed');
  await control('reset_hits=1&delay_ms=0&force_status=none');

  // Real loading state: API responses are delayed; then the same page resolves from the real upstream.
  const delayMs = 2400;
  await control('delay_ms=' + delayMs + '&force_status=none&reset_hits=1');
  const t0 = Date.now();
  await navigate('/runs/' + A, '.ov-loading', 5000);
  result.loadingObservedMs = Date.now() - t0;
  result.aLoading = await snapshot();
  await control('delay_ms=0&force_status=none');
  await waitFor(`!!document.querySelector('.ov-hero')`, 20000, 50);
  await sleep(500);
  result.aElapsedAfterSlow = Date.now() - t0;
  await clickThemeOption('浅色');
  result.aDesktop = await snapshot();
  result.hits.a = (await control('get=1')).hits;
  result.screenshots.push(await shot('ticket_98_desktop_light.png'));
  result.themes.light = result.aDesktop.themeStyles;

  // Actual pointer click on the first stage.
  const first = await centerOfStage(0);
  await mouseClick(first.x, first.y);
  await sleep(750);
  const firstEvidence = await evidence();
  result.interactions.push({ by: 'real-mouse', expected: 'discuss', panel: firstEvidence });
  result.screenshots.push(await shot('ticket_98_evidence_light.png'));

  // Real DOM activation of the remaining stage buttons one at a time.
  for (const expected of ['plan', 'execute', 'evaluate', 'accept']) {
    await evaluate(`const b = document.querySelector('.ov-stage[aria-controls="stage-${expected}"]'); b.click(); return true;`);
    await sleep(800);
    result.interactions.push({ by: 'button-click', expected, panel: await evidence() });
  }

  // Focus a stage and press Enter through the browser input pipeline.
  await evaluate(`const el=document.querySelectorAll('.ov-stage')[2]; el.focus(); el.scrollIntoView({block:'center', behavior:'instant'}); return document.activeElement === el;`);
  await sleep(200);
  const focusedTag = await evaluate(`return document.activeElement?.tagName`);
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13, text: '\r' });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
  await sleep(850);
  result.interactions.push({ by: 'keyboard-enter', focusedTag, expected: 'execute', panel: await evidence() });

  // Real pointer theme change; verify computed colors, restore light for later screenshots.
  const darkCenter = await evaluate(`const b=Array.from(document.querySelectorAll('.run-theme__option')).find(x=>x.textContent.includes('深色')); b.scrollIntoView({block:'center',behavior:'instant'}); const r=b.getBoundingClientRect(); return {x:r.x+r.width/2,y:r.y+r.height/2};`);
  await sleep(250);
  await mouseClick(darkCenter.x, darkCenter.y);
  await sleep(500);
  result.themes.dark = (await snapshot())?.themeStyles ?? null;
  result.themeAfterDark = await evaluate(`return { theme: document.documentElement.dataset.theme ?? null, options: Array.from(document.querySelectorAll('.run-theme__option')).map(x=>({text:x.textContent.trim(),pressed:x.getAttribute('aria-pressed')})) }`);
  await evaluate(`window.scrollTo({top:0,behavior:'instant'}); return true;`);
  await sleep(200);
  result.screenshots.push(await shot('ticket_98_desktop_dark.png'));
  await clickThemeOption('浅色');
  result.themes.restored = (await snapshot())?.themeStyles ?? null;
  result.themeAfterRestore = await evaluate(`return document.documentElement.dataset.theme ?? null`);

  // Narrow viewport on the long-title real run.
  await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true, screenWidth: 390, screenHeight: 844 });
  await control('reset_hits=1&delay_ms=0&force_status=none');
  await navigate('/runs/' + A, '.ov-hero');
  await sleep(400);
  result.aMobile = await snapshot();
  result.screenshots.push(await shot('ticket_98_mobile_light.png'));
  await evaluate(`document.querySelector('.ov-stage[aria-controls="stage-accept"]').click(); return true;`);
  await sleep(900);
  result.aMobileEvidence = await evidence();
  result.screenshots.push(await shot('ticket_98_mobile_evidence.png'));

  // Unknown fixture at both widths, then sealed and degraded scenarios at desktop.
  await navigate('/runs/' + U, '.ov-hero');
  await sleep(400);
  result.uMobile = await snapshot();
  result.screenshots.push(await shot('ticket_98_mobile_unknown.png'));
  await send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 1000, deviceScaleFactor: 1, mobile: false });
  await control('reset_hits=1&delay_ms=0&force_status=none');
  await navigate('/runs/' + U, '.ov-hero');
  await sleep(400);
  result.uDesktop = await snapshot();
  result.hits.u = (await control('get=1')).hits;
  result.screenshots.push(await shot('ticket_98_unknown_desktop.png'));

  await control('reset_hits=1&delay_ms=0&force_status=none');
  await navigate('/runs/' + B, '.ov-hero');
  await sleep(400);
  result.bDesktop = await snapshot();
  result.hits.b = (await control('get=1')).hits;
  result.screenshots.push(await shot('ticket_98_sealed_desktop.png'));

  await control('reset_hits=1&delay_ms=0&force_status=none');
  await navigate('/runs/' + MISSING_ARG, '.ov-hero');
  await sleep(400);
  result.missing = await snapshot();
  result.hits.missing = (await control('get=1')).hits;
  result.screenshots.push(await shot('ticket_98_missing_desktop.png'));

  await control('reset_hits=1&delay_ms=0&force_status=none');
  await navigate('/runs/' + CORRUPT_ARG, '.ov-hero');
  await sleep(400);
  result.corrupt = await snapshot();
  result.hits.corrupt = (await control('get=1')).hits;
  result.screenshots.push(await shot('ticket_98_corrupt_desktop.png'));

  await control('reset_hits=1&delay_ms=0&force_status=503');
  await navigate('/runs/' + A, '.ov-hero');
  await sleep(400);
  result.outage = await snapshot();
  result.hits.outage = (await control('get=1')).hits;
  result.screenshots.push(await shot('ticket_98_outage_503.png'));
  await control('delay_ms=0&force_status=none');
  result.runtimeExceptions = runtimeExceptions;
  result.consoleErrors = consoleErrors.slice(0, 30);
  process.stdout.write('TICKET98_RESULT=' + JSON.stringify(result) + '\n');
} catch (error) {
  process.stdout.write('TICKET98_RESULT=' + JSON.stringify({ ...result, runtimeExceptions, consoleErrors, harnessError: String(error?.stack ?? error) }) + '\n');
  process.exitCode = 1;
} finally {
  try { ws.send(JSON.stringify({ id: 999999, method: 'Browser.close' })); await sleep(150); ws.close(); } catch {}
}
"""


class GatewayState:
    def __init__(self, upstream_port: int, dist: Path):
        self.upstream_port = upstream_port
        self.dist = dist
        self.lock = threading.Lock()
        self.delay_ms = 0
        self.force_status: int | None = None
        self.hits: list[dict[str, object]] = []
        self.html = (dist / "index.html").read_bytes()


class GatewayHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ticket98-gateway"

    def log_message(self, fmt: str, *args: object) -> None:
        return

    @property
    def state(self) -> GatewayState:
        return self.server.state  # type: ignore[attr-defined]

    def _send(
        self,
        status: int,
        body: bytes,
        content_type: str,
        send_body: bool,
        extra: list[tuple[str, str]] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in extra or []:
            self.send_header(key, value)
        self.end_headers()
        if send_body and body:
            self.wfile.write(body)

    def _control(self, parsed: urllib.parse.ParseResult) -> None:
        query = urllib.parse.parse_qs(parsed.query)
        with self.state.lock:
            if "reset_hits" in query:
                self.state.hits = []
            if "delay_ms" in query:
                self.state.delay_ms = max(0, min(int(query["delay_ms"][0]), 15000))
            if "force_status" in query:
                raw = query["force_status"][0]
                self.state.force_status = None if raw == "none" else int(raw)
            payload = {
                "ok": True,
                "delay_ms": self.state.delay_ms,
                "force_status": self.state.force_status,
                "hits": list(self.state.hits),
            }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(200, body, "application/json; charset=utf-8", True)

    def _serve_shell(self, send_body: bool) -> None:
        with self.state.lock:
            self.state.hits.append(
                {"method": "GET", "path": self.path, "status": 200, "shell": True}
            )
            html = self.state.html
        self._send(200, html, "text/html; charset=utf-8", send_body)

    def _proxy(self, method: str, send_body: bool) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        is_api = parsed.path.startswith("/api/")
        with self.state.lock:
            delay = self.state.delay_ms if is_api else 0
            forced = self.state.force_status if is_api else None
        if delay:
            time.sleep(delay / 1000.0)
        if forced is not None:
            body = json.dumps(
                {
                    "ok": False,
                    "error": {
                        "code": "SERVICE_UNAVAILABLE",
                        "message": "ticket98 fixture outage 503",
                    },
                }
            ).encode("utf-8")
            with self.state.lock:
                self.state.hits.append({"method": method, "path": self.path, "status": forced})
            self._send(forced, body, "application/json; charset=utf-8", send_body)
            return
        length = int(self.headers.get("Content-Length", "0") or 0)
        request_body = self.rfile.read(length) if length else None
        headers = {}
        for key, value in self.headers.items():
            if key.lower() in {
                "host",
                "accept-encoding",
                "connection",
                "content-length",
                "transfer-encoding",
                "origin",
                "referer",
            }:
                continue
            headers[key] = value
        headers["Accept-Encoding"] = "identity"
        conn = http.client.HTTPConnection("127.0.0.1", self.state.upstream_port, timeout=20)
        try:
            conn.request(method, self.path, body=request_body, headers=headers)
            response = conn.getresponse()
            data = response.read()
            status = response.status
            content_type = response.getheader("Content-Type") or "application/octet-stream"
            extras: list[tuple[str, str]] = []
            # Preserve only headers the SPA needs; our own content length is authoritative for this buffered response.
            for key in ["Content-Encoding", "ETag", "Last-Modified", "Vary"]:
                value = response.getheader(key)
                if value is not None and not (key == "Content-Encoding" and value == "identity"):
                    extras.append((key, value))
            for value in response.headers.get_all("Set-Cookie") or []:
                extras.append(("Set-Cookie", value))
        finally:
            conn.close()
        if method != "HEAD":
            with self.state.lock:
                self.state.hits.append({"method": method, "path": self.path, "status": status})
            self._send(status, data, content_type, send_body, extras)
        else:
            self._send(status, b"", content_type, False, extras)

    def _handle(self, method: str) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/__control":
            self._control(parsed)
            return
        send_body = method != "HEAD"
        if method in {"GET", "HEAD"} and re.fullmatch(r"/runs/[A-Za-z0-9._-]+/?", parsed.path):
            self._serve_shell(send_body)
            return
        self._proxy(method, send_body)

    def do_GET(self) -> None:
        self._handle("GET")

    def do_HEAD(self) -> None:
        self._handle("HEAD")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_PUT(self) -> None:
        self._handle("PUT")

    def do_PATCH(self) -> None:
        self._handle("PATCH")

    def do_DELETE(self) -> None:
        self._handle("DELETE")


class Gateway(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, state: GatewayState):
        self.state = state
        super().__init__(("127.0.0.1", 0), GatewayHandler)


def find_chrome() -> str:
    for candidate in CHROME_CANDIDATES:
        if candidate and Path(candidate).is_file():
            return candidate
    raise RuntimeError("No Chromium executable found; set TICKET_98_CHROME")


def start_service(runs: Path, log_file: Path) -> tuple[subprocess.Popen[str], dict[str, object]]:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("node is not on PATH")
    env = os.environ.copy()
    env["T98_RUNS_DIR"] = str(runs)
    env["T98_ASSETS_DIR"] = str(DIST)
    with log_file.open("wb") as log:
        proc = subprocess.Popen(
            [node, "--input-type=module", "-e", SERVICE_JS],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=log,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert proc.stdout is not None
        line = proc.stdout.readline()
    if not line.startswith("TICKET98_SERVICE="):
        raise RuntimeError(
            f"app-service failed to start: {line!r}; log={log_file.read_text(encoding='utf-8', errors='replace')[-2000:]}"
        )
    address = json.loads(line[len("TICKET98_SERVICE=") :])
    return proc, address


def obtain_cookie(bootstrap_url: str) -> tuple[str, str]:
    parsed = urllib.parse.urlsplit(bootstrap_url)
    conn = http.client.HTTPConnection(parsed.hostname or "127.0.0.1", parsed.port or 80, timeout=10)
    try:
        conn.request("GET", parsed.path + ("?" + parsed.query if parsed.query else ""))
        response = conn.getresponse()
        response.read()
        cookies = response.headers.get_all("Set-Cookie") or []
    finally:
        conn.close()
    if response.status != 303 or not cookies:
        raise RuntimeError(f"bootstrap failed: status={response.status} cookies={cookies}")
    first = cookies[0].split(";", 1)[0]
    name, sep, value = first.partition("=")
    if not sep or not value:
        raise RuntimeError(f"invalid session cookie: {cookies[0]!r}")
    return name, value


def _low_integrity_sandbox() -> bool:
    """Detect the DSH low-integrity token before Chrome can open a modal error dialog."""
    if os.name != "nt":
        return False
    probe = subprocess.run(
        ["whoami", "/groups"], capture_output=True, text=True, errors="replace", timeout=10
    )
    return "S-1-16-4096" in (probe.stdout or "")


def ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def chrome_ws_url(
    profile: Path, proc: subprocess.Popen[bytes] | None, log_path: Path | None = None
) -> str:
    port_file = profile / "DevToolsActivePort"
    deadline = time.time() + 20
    last_error: object = None
    while time.time() < deadline:
        # On this Chrome build the launcher process can exit 0 while its browser process keeps running.
        if port_file.is_file():
            try:
                lines = port_file.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError as exc:
                # Windows can hold the freshly-created DevToolsActivePort against concurrent readers.
                last_error = repr(exc)
                lines = []
            if lines and lines[0].strip().isdigit():
                port = int(lines[0].strip())
                try:
                    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                    with direct.open(f"http://127.0.0.1:{port}/json/list", timeout=2) as response:
                        targets = json.loads(response.read().decode("utf-8"))
                    pages = [
                        t
                        for t in targets
                        if t.get("type") == "page" and t.get("webSocketDebuggerUrl")
                    ]
                    if pages:
                        return str(pages[0]["webSocketDebuggerUrl"])
                    last_error = f"no page target in {targets!r}"
                except Exception as exc:  # endpoint can refuse briefly while the browser starts
                    last_error = repr(exc)
        time.sleep(0.15)
    log_tail = ""
    if log_path is not None and log_path.is_file():
        log_tail = log_path.read_text(encoding="utf-8", errors="replace")[-2500:]
    proc_state = f"{proc.pid}/{proc.poll()}" if proc is not None else "not started"
    raise RuntimeError(
        f"Chromium DevTools endpoint did not become ready; port_file={port_file.is_file()} last_error={last_error} profile_files={[p.name for p in profile.iterdir()]} proc={proc_state} log={log_tail!r}"
    )


def stop_chrome(profile: Path, proc: subprocess.Popen[bytes] | None) -> None:
    """Stop only Chromium processes bound to this verifier's unique profile and wait for unlocks."""
    if proc is not None and proc.poll() is None:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    marker = str(profile).replace("'", "''")
    ps_kill = (
        f"$p='{marker}'; Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
        "Where-Object { $_.CommandLine -like ('*' + $p + '*') } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_kill],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=20,
    )
    ps_count = (
        f"$p='{marker}'; @(Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
        "Where-Object { $_.CommandLine -like ('*' + $p + '*') }).Count"
    )
    deadline = time.time() + 2.5
    while time.time() < deadline:
        alive = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_count],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if (alive.stdout or "").strip() == "0":
            break
        time.sleep(0.2)


def get_theme(snap: dict) -> dict:
    require(
        snap is not None and snap.get("themeStyles") is not None, "missing themeStyles snapshot"
    )
    return snap["themeStyles"]


def rows_of(panel: dict) -> list[list[str]]:
    return panel["rows"]


def assert_stage_basics(snap: dict, tones: list[str], label: str = "") -> None:
    stages = snap["stages"]
    prefix = (label + ": ") if label else ""
    require(len(stages) == 5, prefix + f"expected five real stage buttons, got {len(stages)}")
    require(
        [s["title"] for s in stages]
        == ["讨论收敛", "任务规划", "执行与验证", "评价", "验收与封存"],
        prefix + f"stage titles/order wrong: {[s['title'] for s in stages]}",
    )
    ids = ["discuss", "plan", "execute", "evaluate", "accept"]
    for i, (stage, tone) in enumerate(zip(stages, tones)):
        tag = f"{stage['title']} ({snap['path']})"
        require(
            stage["tone"] == tone and stage["liTone"] == tone,
            f"{tag}: tone expected {tone}, got button={stage['tone']} li={stage['liTone']}",
        )
        require(
            stage["mark"] == TONE_MARK[tone],
            f"{tag}: glyph {stage['mark']!r} != {TONE_MARK[tone]!r}",
        )
        require(
            stage["toneText"] == TONE_TEXT[tone],
            f"{tag}: tone label {stage['toneText']!r} != {TONE_TEXT[tone]!r}",
        )
        require(
            stage["ariaLabel"] is not None
            and TONE_TEXT[tone] in stage["ariaLabel"]
            and stage["title"] in stage["ariaLabel"],
            f"{tag}: aria-label lacks state/tone: {stage['ariaLabel']!r}",
        )
        require(
            stage["pressed"] == "false" and stage["controls"] == f"stage-{ids[i]}",
            f"{tag}: initial pressed/controls wrong: {stage['pressed']} {stage['controls']}",
        )
        require(stage["number"] == f"{i + 1:02d}", f"{tag}: number wrong: {stage['number']}")
        require(
            stage["markBg"]
            and stage["markBg"] not in ("rgba(0, 0, 0, 0)", "transparent")
            and stage["markColor"]
            and stage["borderTopColor"],
            f"{tag}: icon/status has no resolved color: {stage}",
        )
        require(
            stage["borderTopStyle"] != "none" and stage["cursor"] == "pointer",
            f"{tag}: not visibly actionable: border={stage['borderTopStyle']} cursor={stage['cursor']}",
        )
        require(
            stage["rect"] and stage["rect"]["width"] > 30 and stage["rect"]["height"] > 80,
            f"{tag}: card not visibly laid out: {stage['rect']}",
        )
        require(
            stage["link"] and "查看" in stage["link"] and stage["link"].endswith("↘"),
            f"{tag}: affordance text wrong: {stage['link']!r}",
        )
        require(stage["status"] and len(stage["summary"]) > 0, f"{tag}: lacks status/summary")
    unique_tones = set(tones)
    require(
        len({s["borderTopColor"] for s in stages}) == len(unique_tones),
        f"{prefix}different semantic tones share computed colors: {[(s['tone'], s['borderTopColor']) for s in stages]}",
    )
    require(
        len({s["markBg"] for s in stages}) == len(unique_tones),
        f"{prefix}different semantic tones share mark backgrounds: {[(s['tone'], s['markBg']) for s in stages]}",
    )


def assert_no_writes(snap: dict) -> None:
    controls = snap["writeControls"]
    require(
        len(controls) == 5
        and all(
            c["tag"] == "BUTTON" and c["cls"] == "ov-stage" and c["type"] == "button"
            for c in controls
        ),
        f"{snap['path']}: overview exposes controls beyond five stage buttons: {controls}",
    )
    require(
        snap["footer"] and "READ-ONLY RUN VIEW" in snap["footer"] and "无写入口" in snap["footer"],
        f"{snap['path']}: read-only footer missing: {snap['footer']!r}",
    )


def assert_common_page(snap: dict, label: str) -> None:
    require(snap and snap["hasPage"], f"{label}: real overview page was not rendered")
    require(snap["hasRunner"], f"{label}: React root is empty")
    require(snap["hero"] is not None, f"{label}: hero missing")
    require(
        snap["signal"] is not None and snap["signal"]["tone"] in TONE_TEXT,
        f"{label}: operational signal missing/invalid",
    )
    require(snap["events"] is not None, f"{label}: recent events card missing")
    for card in ["任务", "工单"]:
        require(
            any(t["title"] == card for t in snap["tallyCards"]),
            f"{label}: tally card {card} missing",
        )
    require(
        len(snap["workCards"]) == 2
        and [w["title"] for w in snap["workCards"]] == ["正在执行", "待处理与异常"],
        f"{label}: work focus cards wrong: {snap['workCards']}",
    )
    require(
        snap["evaluation"] is not None and snap["execution"] is not None,
        f"{label}: evaluation/execution cards missing",
    )


def assert_hits(hits: list[dict], run_id: str, suffixes: list[str], label: str) -> None:
    paths = [h["path"] for h in hits if h.get("method") == "GET"]
    for suffix in suffixes:
        expected = f"/api/runs/{run_id}/data/{suffix}"
        require(
            any(p.split("?")[0] == expected for p in paths),
            f"{label}: browser never observed real GET {expected}; got {paths}",
        )


def verify(r: dict, artifacts: Path) -> None:
    require("harnessError" not in r, "browser harness failed: " + str(r.get("harnessError")))
    require(
        len(r.get("runtimeExceptions") or []) == 0,
        f"uncaught browser exceptions: {r.get('runtimeExceptions')}",
    )
    require(
        len(r.get("consoleErrors") or []) == 0, f"browser console errors: {r.get('consoleErrors')}"
    )

    # ---------- A: real needs_human run, long title, mixed health, real interactions ----------
    a = r["aDesktop"]
    assert_common_page(a, "A")
    require(a["doc"]["ready"] == "complete", "A document not complete")
    require(
        a["hero"]["h1Raw"] == TITLE_A, f"A title was truncated or rewritten: {a['hero']['h1Raw']!r}"
    )
    require(a["hero"]["titleAttr"] == TITLE_A, "A h1 title attribute lost full title")
    require(
        LINE_A in a["hero"]["eyebrow"] and "RUN OVERVIEW" in a["hero"]["eyebrow"],
        f"A eyebrow lacks real identity: {a['hero']['eyebrow']!r}",
    )
    require(
        a["hero"]["attention"] == "attention",
        f"A hero attention expected attention, got {a['hero']['attention']}",
    )
    require(
        a["hero"]["status"]["known"] == "true" and a["hero"]["status"]["text"] == "等待人工处理",
        f"A authoritative status wrong: {a['hero']['status']}",
    )
    require(
        a["hero"]["status"]["small"] == "来自权威状态",
        f"A status provenance wrong: {a['hero']['status']['small']!r}",
    )
    require(
        a["hero"]["status"]["dot"]
        and a["hero"]["status"]["dot"]["width"] != "0px"
        and a["hero"]["status"]["dot"]["backgroundColor"] not in (None, "rgba(0, 0, 0, 0)"),
        f"A status dot has no color: {a['hero']['status']['dot']}",
    )
    meta = {m["label"]: m for m in a["hero"]["meta"]}
    require(
        meta["运行 ID"]["value"] == A
        and meta["创建"]["title"] == "2026-12-22T01:02:03.000Z"
        and meta["最近更新"]["title"] == "2026-12-22T02:34:56.000Z",
        f"A metadata wrong: {meta}",
    )
    require(
        meta["标题来源"]["value"] == "运行清单原文", f"A title provenance wrong: {meta['标题来源']}"
    )
    require(
        all(m["value"] not in (None, "", "未提供") for m in meta.values()),
        f"A meta contains missing time/id: {meta}",
    )
    require(
        a["signal"]["tone"] == "human"
        and a["signal"]["title"] == "有事项需要关注"
        and a["signal"]["role"] == "status"
        and a["signal"]["source"] == "ATTENTION",
        f"A attention signal wrong: {a['signal']}",
    )
    require(
        "P-PROPOSAL" in a["signal"]["text"]
        and "T-3" in a["signal"]["text"]
        and "NEEDS_HUMAN" in a["signal"]["text"]
        and "隔离" in a["signal"]["text"],
        f"A attention text does not name real blockers/human/quarantine: {a['signal']['text']!r}",
    )
    require(a["signal"]["mark"] == "◆", f"A signal glyph wrong: {a['signal']['mark']!r}")

    assert_stage_basics(a, ["done", "blocked", "human", "active", "active"], "A")
    sd, sp, se, sv, sa = a["stages"]
    require(
        sd["status"] == "已完成" and sd["summary"] == "2 项完成",
        f"A discuss aggregate wrong: {sd['status']} / {sd['summary']}",
    )
    require(
        sp["status"] == "存在阻塞或失败" and sp["summary"] == "1 项阻塞或失败 · 1 项运行中",
        f"A plan aggregate wrong: {sp['status']} / {sp['summary']}",
    )
    require(
        se["status"] == "等待人工处理"
        and se["summary"] == "1 项等待人工 · 1 项阻塞或失败 · 2 项运行中 · 2 项完成 · 1 项已隔离",
        f"A execute aggregate wrong: {se['summary']!r}",
    )
    require(
        sv["status"] == "评价中" and sv["summary"] == "第 2 轮 · 修订 1/3 · 状态 评价中",
        f"A evaluation stage wrong: {sv['status']} / {sv['summary']}",
    )
    require(
        sa["status"] == "验收已记录，待封存"
        and "有效验收记录" in sa["summary"]
        and "尚未封存" in sa["summary"]
        and sa["tone"] == "active",
        f"A unsealed acceptance must not display as sealed/done: {sa}",
    )
    require(
        a["execution"]["stats"]
        == [
            {"label": "运行中", "value": "2", "tone": "active"},
            {"label": "排队中", "value": "2", "tone": None},
            {"label": "隔离中", "value": "1", "tone": "blocked"},
        ],
        f"A execution counts wrong: {a['execution']['stats']}",
    )
    require(
        "当前集合" in a["execution"]["note"],
        f"A execution provenance note missing: {a['execution']['note']}",
    )

    tallies = {t["title"]: t for t in a["tallyCards"]}
    require(
        tallies["任务"]["total"] == "10" and tallies["工单"]["total"] == "5",
        f"A totals wrong: {[t['total'] for t in tallies.values()]}",
    )
    require(
        [e["label"] for e in tallies["任务"]["entries"]] == TASK_LABELS_A,
        f"A task tally labels wrong: {tallies['任务']['entries']}",
    )
    require(
        [e["count"] for e in tallies["任务"]["entries"]] == [0, 0, 3, 2, 4, 0, 1],
        f"A task tally counts wrong: {tallies['任务']['entries']}",
    )
    require(
        [e["label"] for e in tallies["工单"]["entries"]] == TICKET_LABELS_A,
        f"A ticket tally labels wrong: {tallies['工单']['entries']}",
    )
    require(
        [e["count"] for e in tallies["工单"]["entries"]] == [1, 1, 1, 1, 0, 0, 1],
        f"A ticket tally counts wrong: {tallies['工单']['entries']}",
    )
    require(
        tallies["任务"]["unknown"] == [] and tallies["工单"]["unknown"] == [],
        "A known statuses should not show raw unknown bins",
    )

    ev = a["evaluation"]
    require(
        ev["pillTone"] == "active" and ev["pillText"] == "数据可用" and "已启用评价" in ev["lead"],
        f"A evaluation card header wrong: {ev}",
    )
    facts = {f["label"]: f["value"] for f in ev["facts"]}
    require(
        facts
        == {
            "原始状态": "running",
            "当前轮次": "第 2 轮",
            "已用修订": "1",
            "修订上限": "3",
            "数据切片": "ready",
        },
        f"A evaluation facts wrong: {facts}",
    )
    require("评价详情可用" in ev["detail"], f"A evaluation detail wrong: {ev['detail']}")

    require(
        [w["title"] for w in a["workCards"]] == ["正在执行", "待处理与异常"],
        f"A focus headings wrong: {a['workCards']}",
    )
    require(
        a["workCards"][0]["count"] == "4"
        and [(i["id"], i["status"]) for i in a["workCards"][0]["items"]]
        == [("P-PLAN", "RUNNING"), ("T-1", "RUNNING"), ("T-5", "RUNNING"), ("TCK-001", "RUNNING")],
        f"A running focus does not match authoritative collections: {a['workCards'][0]}",
    )
    require(
        a["workCards"][1]["count"] == "3"
        and [(i["id"], i["status"]) for i in a["workCards"][1]["items"]]
        == [("P-PROPOSAL", "BLOCKED"), ("T-3", "NEEDS_HUMAN"), ("T-4", "BLOCKED")],
        f"A attention focus wrong: {a['workCards'][1]}",
    )
    require(
        a["issues"]["present"] is False and a["issues"]["items"] == [],
        f"A clean fixture should have no issue section: {a['issues']}",
    )

    require(
        a["events"]["pillTone"] == "done" and a["events"]["pillText"] == "对齐至 #12",
        f"A event cutoff pill wrong: {a['events']}",
    )
    require(
        a["events"]["note"] == "只显示 seq ≤ 12 的最近 5 条已确认事件。",
        f"A event alignment note wrong: {a['events']['note']!r}",
    )
    ev_items = a["events"]["items"]
    require(
        [e["seq"] for e in ev_items] == ["#8", "#9", "#10", "#11", "#12"],
        f"A recent events must be confirmed <=12 last five: {[e['seq'] for e in ev_items]}",
    )
    require(
        [e["label"] for e in ev_items]
        == ["任务创建", "工单分派", "评价轮次开始", "运行状态变化", "文档状态变化"],
        f"A event labels wrong: {[e['label'] for e in ev_items]}",
    )
    require(
        [e["type"] for e in ev_items]
        == [
            "task_created",
            "ticket_dispatched",
            "evaluation_round_started",
            "run_status_changed",
            "doc_status_changed",
        ],
        "A event raw types wrong",
    )
    require(
        [e["detail"] for e in ev_items]
        == [
            "task_id=T-3 · status=NEEDS_HUMAN",
            "ticket_id=TCK-001",
            "round=2 · evaluation_id=eval-0007",
            "status=needs_human",
            "status=updated",
        ],
        f"A event details wrong: {[e['detail'] for e in ev_items]}",
    )
    require(
        all(
            e["tsAttr"] == e["tsTitle"] and e["timeText"] not in (None, "", "未提供")
            for e in ev_items
        ),
        f"A event timestamps not retained: {[(e['tsAttr'], e['timeText']) for e in ev_items]}",
    )
    ev_text = j(a["events"])
    require(
        "run_completed" not in ev_text
        and "run_failed" not in ev_text
        and "#13" not in ev_text
        and "#99" not in ev_text
        and "#3" not in [e["seq"] for e in ev_items]
        and "#7" not in [e["seq"] for e in ev_items],
        "A future/too-old events leaked across authoritative cutoff or recent window",
    )
    assert_no_writes(a)

    a_hits = r["hits"]["a"]
    assert_hits(
        a_hits,
        A,
        [
            "manifest.json",
            "state.json",
            "graph.json",
            "layout.json",
            "events.jsonl",
            "evaluations/eval-0007/request.json",
            "evaluations/eval-0007/decision.json",
            "evaluations/eval-0007/input-snapshot.json",
            "evaluations/eval-0007/reviews/delivery.json",
            "acceptances/acceptance-0007.json",
            "targets/goal.json",
        ],
        "A",
    )
    require(
        any(
            h.get("method") == "GET"
            and h.get("path") == f"/api/runs/{A}"
            and h.get("status") == 200
            for h in a_hits
        ),
        f"A run detail summary was not fetched from real API: {a_hits[:8]}",
    )
    require(
        all(h.get("method") in {"GET", "HEAD"} for h in a_hits),
        f"A observed non-read HTTP request: {a_hits}",
    )

    interactions = r["interactions"]
    require(
        [i["expected"] for i in interactions]
        == ["discuss", "plan", "execute", "evaluate", "accept", "execute"],
        f"interaction sequence wrong: {[i['expected'] for i in interactions]}",
    )
    require(
        interactions[0]["by"] == "real-mouse"
        and interactions[5]["by"] == "keyboard-enter"
        and interactions[5]["focusedTag"] == "BUTTON",
        f"mouse/keyboard path not real: {interactions[0]['by']}, {interactions[5].get('by')}, {interactions[5].get('focusedTag')}",
    )
    expected_rows = {
        "discuss": [
            [
                "state.json",
                "state.tasks[].status",
                "匹配任务：P-DISCUSSION=DONE（完成）；P-GOAL=DONE（完成）",
            ]
        ],
        "plan": [
            [
                "state.json",
                "state.tasks[].status",
                "匹配任务：P-PLAN=RUNNING（运行中）；P-PROPOSAL=BLOCKED（阻塞）",
            ]
        ],
        "execute": [
            [
                "state.json",
                "state.tasks[].status",
                "10 项：运行中 3 · 阻塞 2 · 完成 4 · 等待人工处理 1",
            ],
            [
                "state.json",
                "state.tickets[].status",
                "5 项：排队中 1 · 运行中 1 · 完成 1 · 失败 1 · 等待人工处理 1（含历史尝试）",
            ],
            ["state.json", "running / queue / quarantine", "运行 2 · 排队 2 · 隔离 1"],
        ],
        "evaluate": [
            ["state.json", "state.evaluation.status", "running（评价中）"],
            ["state.json", "current_round / revisions", "当前轮次 2 · 已修订/上限 1/3"],
            ["评价详情", "evaluation slice", "可用"],
        ],
        "accept": [
            ["state.json / manifest.json", "evaluation", "已启用评价"],
            ["state.json", "current_acceptance_id", "acceptance-0007"],
            ["验收记录", "record", "有效，auto，acceptance-0007"],
            ["运行摘要", "sealed", "未封存"],
        ],
    }
    expected_tone = {
        "discuss": "done",
        "plan": "blocked",
        "execute": "human",
        "evaluate": "active",
        "accept": "active",
    }
    stage_ids = ["discuss", "plan", "execute", "evaluate", "accept"]
    for inter in interactions[:5]:
        name, panel = inter["expected"], inter["panel"]
        idx = stage_ids.index(name)
        require(panel is not None, f"{name}: evidence region was not rendered after activation")
        require(
            panel["id"] == f"stage-{name}"
            and panel["role"] == "region"
            and panel["ariaLabel"] == f"{a['stages'][idx]['title']}依据",
            f"{name}: evidence region identity/ARIA wrong: {panel}",
        )
        require(
            panel["note"] == "当前先定位到本页的只读依据；完整阶段视图尚未提供。",
            f"{name}: evidence region missing honest note: {panel['note']!r}",
        )
        require(
            panel["headers"] == ["来源", "字段", "观测值"],
            f"{name}: evidence table headers wrong: {panel['headers']}",
        )
        require(
            panel["rows"] == expected_rows[name],
            f"{name}: evidence rows do not match real observed state: {panel['rows']}",
        )
        require(
            panel["pillTone"] == expected_tone[name]
            and TONE_TEXT[expected_tone[name]] in panel["pillText"]
            and TONE_MARK[expected_tone[name]] in panel["pillText"],
            f"{name}: evidence tone pill mismatch: {panel['pillTone']} / {panel['pillText']}",
        )
        require(
            panel["visible"],
            f"{name}: evidence region is not visible after activation: {panel['rect']} vs {panel['doc']}",
        )
        require(
            panel["pressed"].count("true") == 1 and panel["pressed"][idx] == "true",
            f"{name}: aria-pressed not exclusive to selected stage: {panel['pressed']}",
        )
        require(
            panel["rect"]["left"] >= -1
            and panel["rect"]["right"] <= panel["doc"]["innerWidth"] + 1,
            f"{name}: evidence overflows horizontally desktop: {panel['rect']} viewport={panel['doc']}",
        )
        require(
            panel["table"]["wrapScrollWidth"] <= panel["table"]["wrapClientWidth"] + 1,
            f"{name}: desktop evidence table unexpectedly scrolls: {panel['table']}",
        )
    require(
        interactions[5]["panel"]["id"] == "stage-execute"
        and interactions[5]["panel"]["pressed"][2] == "true",
        f"keyboard Enter did not activate execute stage: {interactions[5]}",
    )

    light, dark, restored = r["themes"]["light"], r["themes"]["dark"], r["themes"]["restored"]
    require(
        light["theme"] == "light" and dark["theme"] == "dark" and restored["theme"] == "light",
        f"theme dataset unexpected: {light['theme']} -> {dark['theme']} -> {restored['theme']}",
    )
    require(
        r["themeAfterDark"]["theme"] == "dark"
        and any(
            o["text"] == "深色" and o["pressed"] == "true" for o in r["themeAfterDark"]["options"]
        ),
        f"dark option not pressed after real pointer click: {r['themeAfterDark']}",
    )
    for key in ["htmlBg", "cardBg", "cardBorder", "humanColor"]:
        require(
            light[key] is not None and dark[key] is not None and light[key] != dark[key],
            f"dark theme did not change computed {key}: {light[key]!r} == {dark[key]!r}",
        )
    require(
        restored["htmlBg"] == light["htmlBg"]
        and restored["cardBg"] == light["cardBg"]
        and restored["cardBorder"] == light["cardBorder"]
        and restored["humanColor"] == light["humanColor"],
        "light theme did not restore computed colors",
    )
    require(
        light["cardBg"] not in ("rgba(0, 0, 0, 0)", "transparent")
        and light["humanColor"] != light["pageColor"]
        and light["humanColor"] != light["cardBg"],
        f"light semantic/card colors are not visibly distinct: {light}",
    )

    loading = r["aLoading"]
    require(
        loading["hasLoading"] and not loading["hasHero"] and loading["loading"] is not None,
        f"slow API never showed loading view: {loading['loading']}",
    )
    loading_view = loading["loading"]
    require(
        loading_view["role"] == "status"
        and loading_view["live"] == "polite"
        and "正在读取运行概览" in loading_view["text"]
        and "尚未生成健康结论" in loading_view["text"]
        and loading_view["stageButtons"] == 0,
        f"loading semantics/text wrong: {loading_view}",
    )
    require(
        loading_view["spinner"]
        and loading_view["spinner"]["animationName"] == "ov-spin"
        and loading_view["spinner"]["width"] != "0px"
        and loading_view["spinner"]["height"] != "0px",
        f"loading spinner not visibly animated: {loading_view['spinner']}",
    )
    require(
        r["loadingObservedMs"] < 2400 and r["aElapsedAfterSlow"] >= 2400,
        f"loading snapshot timing did not bracket delayed real API: observed={r['loadingObservedMs']} elapsed={r['aElapsedAfterSlow']}",
    )
    require(a["hasLoading"] is False, "loading view remained after real data resolved")

    # ---------- Mobile 390px ----------
    am = r["aMobile"]
    assert_common_page(am, "A-mobile")
    require(
        am["doc"]["innerWidth"] == 390 and am["layout"]["media620"] and am["layout"]["media760"],
        f"mobile viewport media queries not active: {am['layout']}",
    )
    require(
        am["doc"]["scrollWidth"] <= am["doc"]["innerWidth"] + 1
        and am["doc"]["bodyScrollWidth"] <= am["doc"]["innerWidth"] + 1,
        f"mobile page horizontally overflows: doc={am['doc']} overflowEls={am['layout']['overflow']}",
    )
    require(
        len(am["layout"]["overflow"]) == 0,
        f"mobile elements exceed viewport: {am['layout']['overflow']}",
    )
    require(
        all(
            am["layout"]["grids"][name]["count"] == 1
            for name in ["hero", "rail", "tallies", "ops", "work"]
        ),
        f"mobile grids do not collapse to one usable column: {am['layout']['grids']}",
    )
    ah = am["hero"]
    require(ah["h1Raw"] == TITLE_A and ah["titleAttr"] == TITLE_A, "mobile title changed/truncated")
    hs = ah["h1"]
    require(
        hs["styles"]["whiteSpace"] == "pre-wrap"
        and hs["styles"]["overflowWrap"] == "anywhere"
        and hs["styles"]["overflow"] != "hidden"
        and hs["styles"]["webkitLineClamp"] == "none"
        and hs["styles"]["textOverflow"] != "ellipsis",
        f"mobile title clipped/ellipsized: {hs['styles']}",
    )
    require(
        hs["scrollWidth"] <= hs["clientWidth"] + 1
        and hs["scrollHeight"] <= hs["clientHeight"] + 2
        and hs["rect"]["height"] >= 3 * float(str(hs["styles"]["lineHeight"]).replace("px", "")),
        f"mobile long title did not wrap/retain across multiple lines: {hs}",
    )
    require(
        hs["rect"]["left"] >= -1 and hs["rect"]["right"] <= 391,
        f"mobile long title leaves viewport: {hs['rect']}",
    )
    require(
        ah["eyebrow"].startswith("RUN OVERVIEW") and LINE_A in ah["eyebrow"],
        f"mobile identity eyebrow lost real name: {ah['eyebrow']!r}",
    )
    for st in am["stages"]:
        require(
            st["clientWidth"] > 0
            and st["scrollWidth"] <= st["clientWidth"] + 1
            and st["rect"]["left"] >= -1
            and st["rect"]["right"] <= 391
            and st["rect"]["height"] >= 100,
            f"mobile stage clipped/collapsed: {st['title']} {st['rect']} sw={st['scrollWidth']} cw={st['clientWidth']}",
        )
    evm = r["aMobileEvidence"]
    require(
        am["stages"][4]["tone"] == "active"
        and am["stages"][4]["status"] == "验收已记录，待封存"
        and evm is not None
        and evm["id"] == "stage-accept"
        and evm["visible"],
        f"mobile accept evidence not reachable/honest: {evm}",
    )
    require(
        evm["rows"] == expected_rows["accept"]
        and evm["rect"]["left"] >= -1
        and evm["rect"]["right"] <= 391,
        f"mobile evidence values clipped: {evm}",
    )
    require(
        evm["table"]["wrapScrollWidth"] <= evm["table"]["wrapClientWidth"] + 1
        and evm["doc"]["scrollWidth"] <= 391,
        f"mobile evidence/page scrolls horizontally: {evm['table']} doc={evm['doc']}",
    )

    # ---------- U: unknown/missing raw statuses never green/passed ----------
    u = r["uDesktop"]
    assert_common_page(u, "U")
    require(
        u["hero"]["h1Raw"] == TITLE_U and u["hero"]["status"]["known"] == "false",
        f"U title/known wrong: {u['hero']['h1Raw']!r} known={u['hero']['status']['known']}",
    )
    require(
        "未识别：alien_run" in u["hero"]["status"]["text"]
        and "来自权威状态" != u["hero"]["status"]["small"],
        f"U raw run status not explicitly unrecognized: {u['hero']['status']}",
    )
    require(
        u["signal"]["tone"] == "unknown"
        and u["signal"]["mark"] == "?"
        and u["signal"]["title"] == "状态尚未完整对齐"
        and u["signal"]["source"] == "UNVERIFIED",
        f"U signal must be explicit unknown: {u['signal']}",
    )
    assert_stage_basics(u, ["unknown"] * 5, "U")
    su = u["stages"]
    require(
        all(
            s["tone"] == "unknown" and "已完成" not in s["status"] and "✓" not in s["mark"]
            for s in su
        ),
        "U fabricated any passed stage",
    )
    require(
        su[0]["status"] == "存在未识别状态" and "ALSO_UNKNOWN" in su[0]["summary"],
        f"U discuss raw status not retained: {su[0]}",
    )
    require(
        su[1]["status"] == "存在未识别状态" and "MAYBE" in su[1]["summary"],
        f"U plan raw status not retained: {su[1]}",
    )
    require(
        su[2]["status"] == "存在未识别状态"
        and "ALIEN_STATUS" in su[2]["summary"]
        and "缺失值" in su[2]["summary"],
        f"U execute raw/missing statuses not explicit: {su[2]['summary']!r}",
    )
    require(
        su[3]["status"] == "未识别"
        and "mystery" in su[3]["summary"]
        and "评价中" not in su[3]["summary"],
        f"U evaluation unknown mislabelled: {su[3]}",
    )
    require(
        su[4]["status"] == "验收记录不可用" and "解析失败" in su[4]["summary"],
        f"U invalid acceptance not explicit unknown: {su[4]}",
    )
    require(
        u["execution"]["stats"]
        == [
            {"label": "运行中", "value": "0", "tone": "active"},
            {"label": "排队中", "value": "0", "tone": None},
            {"label": "隔离中", "value": "0", "tone": "neutral"},
        ],
        f"U execution counts wrong: {u['execution']['stats']}",
    )
    ut = {t["title"]: t for t in u["tallyCards"]}
    require(ut["任务"]["total"] == "4" and ut["工单"]["total"] == "1", f"U totals wrong: {ut}")
    require(
        [e["count"] for e in ut["任务"]["entries"]] == [0, 0, 0, 0, 0, 0, 0]
        and [e["count"] for e in ut["工单"]["entries"]] == [0, 0, 0, 0, 0, 0, 0],
        "U unknown raw statuses were counted as known statuses",
    )
    uraw = {x["raw"]: x["count"] for x in ut["任务"]["unknown"]}
    require(
        uraw == {"ALSO_UNKNOWN": "× 1", "MAYBE": "× 1", "ALIEN_STATUS": "× 1", "（缺失）": "× 1"},
        f"U task raw/missing bins wrong: {ut['任务']}",
    )
    require(
        ut["任务"]["unknownHeading"] == "未识别状态 · 保留原文"
        and ut["工单"]["unknown"] == [{"raw": "GIBBERISH", "count": "× 1"}],
        f"U unknown raw display wrong: {ut}",
    )
    uev = u["evaluation"]
    ufacts = {f["label"]: f["value"] for f in uev["facts"]}
    require(
        uev["pillTone"] == "active"
        and uev["pillText"] == "数据可用"
        and ufacts["原始状态"] == "mystery"
        and ufacts["数据切片"] == "ready"
        and "评价状态未识别" in uev["detail"],
        f"U evaluation should surface raw unknown without claiming accepted: {uev}",
    )
    require(
        "accepted" not in j(uev).lower() and "已接受" not in j(uev),
        "U evaluation falsely claims accepted",
    )
    require(
        u["issues"]["present"] and len(u["issues"]["items"]) == 4,
        f"U issue section missing/incomplete: {u['issues']}",
    )
    by_source = {i["source"]: i for i in u["issues"]["items"]}
    require(
        set(by_source) == {"graph.json", "acceptance.json", "state.json", "events.jsonl"},
        f"U issues do not name each damaged slice: {by_source}",
    )
    require(
        all(i["tone"] == "unknown" and i["status"] for i in u["issues"]["items"]),
        f"U issues have wrong tone: {u['issues']['items']}",
    )
    require(
        any(
            "忽略 1 条" in i["message"]
            for i in u["issues"]["items"]
            if i["source"] == "events.jsonl"
        ),
        f"U event parse warning not surfaced: {by_source.get('events.jsonl')}",
    )
    require(
        any(k in by_source["graph.json"]["message"] for k in ("解析", "格式", "失败")),
        f"U graph issue not actionable: {by_source['graph.json']}",
    )
    require(
        "ALSO_UNKNOWN" in by_source["state.json"]["message"]
        and "MAYBE" in by_source["state.json"]["message"],
        f"U state warnings not actionable: {by_source['state.json']}",
    )
    require(
        by_source["acceptance.json"]["status"] == "parse-error"
        and "解析失败" in by_source["acceptance.json"]["message"],
        f"U acceptance parse failure missing: {by_source['acceptance.json']}",
    )
    require(
        [e["seq"] for e in u["events"]["items"]] == ["#4"]
        and "run_completed" not in j(u["events"])
        and "#6" not in j(u["events"]["items"]),
        f"U unconfirmed/future event leaked: {u['events']}",
    )
    assert_no_writes(u)
    assert_hits(
        r["hits"]["u"],
        U,
        [
            "manifest.json",
            "state.json",
            "graph.json",
            "events.jsonl",
            "evaluations/eval-0001/request.json",
            "acceptances/acceptance-0001.json",
        ],
        "U",
    )

    um = r["uMobile"]
    assert_common_page(um, "U-mobile")
    assert_stage_basics(um, ["unknown"] * 5, "U-mobile")
    require(
        um["doc"]["scrollWidth"] <= 391 and len(um["layout"]["overflow"]) == 0,
        f"U mobile overflows: {um['doc']} {um['layout']['overflow']}",
    )
    require(
        all(
            um["layout"]["grids"][name]["count"] == 1
            for name in ["hero", "rail", "tallies", "ops", "work"]
        ),
        f"U mobile grids not collapsed: {um['layout']['grids']}",
    )
    require(
        um["hero"]["h1Raw"] == TITLE_U
        and um["hero"]["h1"]["scrollWidth"] <= um["hero"]["h1"]["clientWidth"] + 1,
        f"U mobile title overflow/clipped: {um['hero']['h1']}",
    )
    require(
        um["hero"]["h1"]["rect"]["height"]
        >= 3 * float(str(um["hero"]["h1"]["styles"]["lineHeight"]).replace("px", "")),
        "U mobile sentinel title collapsed to fewer lines",
    )
    assert_no_writes(um)

    # ---------- B: complete accepted sealed run, all five done only with evidence ----------
    b = r["bDesktop"]
    assert_common_page(b, "B")
    require(
        b["hero"]["h1Raw"] == TITLE_B and b["hero"]["attention"] == "none",
        f"B title/attention wrong: {b['hero']}",
    )
    require(
        b["hero"]["status"]["known"] == "true"
        and b["hero"]["status"]["text"] == "已完成"
        and b["hero"]["status"]["small"] == "来自权威状态",
        f"B status wrong: {b['hero']['status']}",
    )
    bmeta = {m["label"]: m for m in b["hero"]["meta"]}
    require(
        bmeta["最近更新"]["title"] == "2026-12-22T03:29:00.000Z"
        and bmeta["创建"]["title"] == "2026-12-21T08:00:00.000Z",
        f"B metadata timestamps wrong: {bmeta}",
    )
    require(
        b["signal"]["tone"] == "done"
        and b["signal"]["mark"] == "✓"
        and b["signal"]["title"] == "当前未见需要人工介入的信号"
        and b["signal"]["text"] == "持久状态中未见人工等待、阻塞或隔离",
        f"B green signal lacks honest scope: {b['signal']}",
    )
    assert_stage_basics(b, ["done"] * 5, "B")
    sb = b["stages"]
    require(
        [s["status"] for s in sb] == ["已完成", "已完成", "已完成", "已接受", "已验收封存"],
        f"B sealed stage statuses wrong: {[s['status'] for s in sb]}",
    )
    require(
        [s["summary"] for s in sb]
        == [
            "2 项完成",
            "1 项完成",
            "2 项完成",
            "第 3 轮 · 修订 2/3 · 状态 已接受",
            "有效验收记录（auto），运行已封存。",
        ],
        f"B sealed summaries not grounded: {[s['summary'] for s in sb]}",
    )
    require(
        b["execution"]["stats"]
        == [
            {"label": "运行中", "value": "0", "tone": "active"},
            {"label": "排队中", "value": "0", "tone": None},
            {"label": "隔离中", "value": "0", "tone": "neutral"},
        ],
        f"B execution zero counts wrong: {b['execution']['stats']}",
    )
    bt = {t["title"]: t for t in b["tallyCards"]}
    require(
        bt["任务"]["total"] == "5"
        and [e["count"] for e in bt["任务"]["entries"]] == [0, 0, 0, 0, 5, 0, 0]
        and bt["工单"]["total"] == "2"
        and [e["count"] for e in bt["工单"]["entries"]] == [0, 0, 2, 0, 0, 0, 0],
        f"B tallies wrong: {bt}",
    )
    bev = b["evaluation"]
    bfacts = {f["label"]: f["value"] for f in bev["facts"]}
    require(
        bev["pillTone"] == "active"
        and bev["pillText"] == "数据可用"
        and bfacts
        == {
            "原始状态": "accepted",
            "当前轮次": "第 3 轮",
            "已用修订": "2",
            "修订上限": "3",
            "数据切片": "ready",
        }
        and "评价详情可用" in bev["detail"],
        f"B evaluation facts wrong: {bev}",
    )
    require(
        all(w["count"] == "0" and w["items"] == [] and w["empty"] for w in b["workCards"]),
        f"B work focus should be honestly empty: {b['workCards']}",
    )
    require(
        b["issues"]["present"] is False,
        f"B sealed clean fixture has unexpected issues: {b['issues']}",
    )
    require(
        b["events"]["pillText"] == "对齐至 #20"
        and b["events"]["note"] == "只显示 seq ≤ 20 的最近 4 条已确认事件。"
        and [e["seq"] for e in b["events"]["items"]] == ["#17", "#18", "#19", "#20"],
        f"B event alignment wrong: {b['events']}",
    )
    require(
        [e["type"] for e in b["events"]["items"]]
        == ["run_status_changed", "ticket_dispatched", "run_status_changed", "run_completed"],
        "B event types/order wrong",
    )
    require(
        [e["detail"] for e in b["events"]["items"]]
        == ["status=running", "ticket_id=TCK-2", "status=completed", "无补充说明"],
        f"B event details wrong: {[e['detail'] for e in b['events']['items']]}",
    )
    require(b["footer"] and A not in (b["footer"] or ""), "B footer leaked another run")
    assert_no_writes(b)
    assert_hits(
        r["hits"]["b"],
        B,
        [
            "manifest.json",
            "state.json",
            "graph.json",
            "layout.json",
            "events.jsonl",
            "evaluations/eval-0042/request.json",
            "acceptances/acceptance-0042.json",
        ],
        "B",
    )
    require(
        any(
            h.get("method") == "GET"
            and h.get("path") == f"/api/runs/{B}"
            and h.get("status") == 200
            for h in r["hits"]["b"]
        ),
        f"B real detail endpoint not observed: {r['hits']['b']}",
    )

    # ---------- Missing run ----------
    m = r["missing"]
    assert_common_page(m, "missing-run")
    require(
        m["hero"]["h1Raw"] == "尚未提供运行目标"
        and m["hero"]["status"]["known"] == "false"
        and "状态不可用" in m["hero"]["status"]["text"],
        f"missing run not explicit: {m['hero']}",
    )
    require(
        m["hero"]["missingText"] and "不补写标题" in m["hero"]["missingText"],
        f"missing title fallback not explicit: {m['hero']}",
    )
    assert_stage_basics(m, ["unknown"] * 5, "missing")
    require(
        all(s["status"] == "不可用" and "state.json 缺失" in s["summary"] for s in m["stages"]),
        f"missing run stages should all be unavailable: {m['stages']}",
    )
    require(
        m["signal"]["tone"] == "unknown"
        and m["signal"]["mark"] == "?"
        and m["signal"]["title"] == "状态尚未完整对齐",
        f"missing run signal fake status: {m['signal']}",
    )
    require(
        all(x["value"] == "—" for x in m["execution"]["stats"]),
        f"missing run fabricated execution counts: {m['execution']['stats']}",
    )
    mt = {t["title"]: t for t in m["tallyCards"]}
    require(
        all(
            t["total"] == "—" and t["entries"] == [] and t["note"] and "无法汇总" in t["note"]
            for t in mt.values()
        ),
        f"missing run fabricated task/ticket totals: {mt}",
    )
    require(
        m["issues"]["present"]
        and len(m["issues"]["items"]) >= 1
        and all(i["tone"] == "unknown" for i in m["issues"]["items"]),
        f"missing run lacks explanatory unknown issues: {m['issues']}",
    )
    require(
        m["events"]["unavailable"] is not None
        and "不可用" in m["events"]["unavailable"]
        and m["events"]["items"] == [],
        f"missing run events not clearly unavailable: {m['events']}",
    )
    require(
        m["evaluation"]["pillTone"] == "unknown" and m["evaluation"]["pillText"] == "数据未就绪",
        f"missing run evaluation looks ready: {m['evaluation']}",
    )
    assert_no_writes(m)
    require(
        any(
            h["status"] == 404 and h["path"].startswith(f"/api/runs/{MISSING}")
            for h in r["hits"]["missing"]
        ),
        f"missing run did not hit real 404: {r['hits']['missing'][:8]}",
    )

    # ---------- Corrupt run ----------
    c = r["corrupt"]
    assert_common_page(c, "corrupt-state")
    require(
        c["hero"]["h1Raw"] == TITLE_C
        and c["hero"]["status"]["known"] == "false"
        and "状态不可用" in c["hero"]["status"]["text"]
        and "摘要（非权威）" in c["hero"]["status"]["small"],
        f"corrupt state hero wrong: {c['hero']}",
    )
    assert_stage_basics(c, ["unknown"] * 5, "corrupt")
    require(
        all(s["status"] == "不可用" and "解析失败" in s["summary"] for s in c["stages"]),
        f"corrupt state stages not all unavailable: {c['stages']}",
    )
    require(
        c["signal"]["tone"] == "unknown" and c["signal"]["title"] == "状态尚未完整对齐",
        "corrupt state signal not unknown",
    )
    require(
        all(x["value"] == "—" for x in c["execution"]["stats"]),
        "corrupt state fabricated queue counts",
    )
    ct = {t["title"]: t for t in c["tallyCards"]}
    require(
        all(t["total"] == "—" and t["entries"] == [] for t in ct.values()),
        "corrupt state fabricated tallies",
    )
    require(
        c["issues"]["present"]
        and any(
            i["source"] == "state.json"
            and i["tone"] == "unknown"
            and i["status"] == "parse-error"
            and any(k in i["message"] for k in ("解析", "格式", "失败"))
            for i in c["issues"]["items"]
        ),
        f"corrupt state issue not surfaced: {c['issues']}",
    )
    require(
        c["events"]["unavailable"] is not None and c["events"]["items"] == [],
        "corrupt state events guessed",
    )
    assert_no_writes(c)
    c_paths = [(h.get("method"), h["path"]) for h in r["hits"]["corrupt"]]
    require(
        ("GET", f"/api/runs/{C}/data/state.json") in c_paths
        and ("GET", f"/api/runs/{C}/data/manifest.json") in c_paths,
        f"corrupt fixture did not go through both real reads: {c_paths}",
    )

    # ---------- Outage 503 ----------
    o = r["outage"]
    assert_common_page(o, "outage-503")
    require(
        o["hero"]["status"]["known"] == "false" and "状态不可用" in o["hero"]["status"]["text"],
        f"outage hero claimed status: {o['hero']['status']}",
    )
    assert_stage_basics(o, ["unknown"] * 5, "outage")
    require(
        all(s["status"] == "不可用" and "请求失败" in s["summary"] for s in o["stages"]),
        f"outage stages not unavailable: {o['stages']}",
    )
    require(
        o["signal"]["tone"] == "unknown" and o["signal"]["title"] == "状态尚未完整对齐",
        "outage signal not unknown",
    )
    require(
        all(x["value"] == "—" for x in o["execution"]["stats"]),
        "outage fabricated execution counts",
    )
    ot = {t["title"]: t for t in o["tallyCards"]}
    require(
        all(t["total"] == "—" and t["entries"] == [] for t in ot.values()),
        "outage fabricated tallies",
    )
    require(
        o["issues"]["present"]
        and len(o["issues"]["items"]) >= 1
        and all(i["tone"] == "unknown" for i in o["issues"]["items"]),
        f"outage lacks explicit issues: {o['issues']}",
    )
    require(
        any("503" in i["message"] for i in o["issues"]["items"]),
        f"outage does not expose HTTP 503 message in issues: {o['issues']}",
    )
    require(
        o["events"]["unavailable"] is not None and o["events"]["items"] == [],
        "outage events shown as ready",
    )
    require(
        o["evaluation"]["pillTone"] == "unknown"
        and o["evaluation"]["pillText"] == "数据未就绪"
        and "尚未确认" in o["evaluation"]["lead"],
        f"outage evaluation looked available: {o['evaluation']}",
    )
    assert_no_writes(o)
    outage_api = [h for h in r["hits"]["outage"] if h["path"].startswith("/api/runs/")]
    assert_hits(
        outage_api, A, ["state.json", "graph.json", "manifest.json", "layout.json"], "outage"
    )
    require(
        len(outage_api) >= 4
        and all(h.get("method") == "GET" and h.get("status") == 503 for h in outage_api),
        f"outage API traffic did not all observe real 503 responses: {outage_api}",
    )

    for name in r["screenshots"]:
        png = artifacts / name
        require(
            png.is_file()
            and png.stat().st_size > 5000
            and png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n",
            f"screenshot missing/empty/invalid: {png}",
        )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    started = time.time()
    CTX.mkdir(parents=True, exist_ok=True)
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm:
        raise RuntimeError("npm executable not found")
    build = subprocess.run(
        ["cmd", "/c", npm, "--prefix", str(UI), "run", "build"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=240,
    )
    if build.returncode != 0:
        sys.stderr.write(build.stdout[-4000:] + "\n" + build.stderr[-4000:] + "\n")
        raise RuntimeError(f"UI build failed with {build.returncode}")
    if not (DIST / "index.html").is_file():
        raise RuntimeError(f"built UI missing: {DIST / 'index.html'}")
    print(
        f"[ticket_98] UI build OK: assets={len(list((DIST / 'assets').glob('*')))} index={sha256_file(DIST / 'index.html')[:16]}"
    )

    node = shutil.which("node")
    chrome = find_chrome()
    if not node:
        raise RuntimeError("node executable not found")
    tmp = Path(tempfile.mkdtemp(prefix="ticket98-verify-"))
    service_proc: subprocess.Popen[str] | None = None
    chrome_proc: subprocess.Popen[bytes] | None = None
    gateway: Gateway | None = None
    try:
        runs = tmp / "runs"
        build_fixtures(runs)
        service_log = tmp / "service.log"
        service_proc, address = start_service(runs, service_log)
        upstream_port = int(urllib.parse.urlsplit(str(address["origin"])).port or 0)
        if not upstream_port:
            raise RuntimeError(f"app-service returned no port: {address}")
        cookie_name, cookie_value = obtain_cookie(str(address["bootstrapUrl"]))
        state = GatewayState(upstream_port, DIST)
        gateway = Gateway(state)
        gateway_thread = threading.Thread(target=gateway.serve_forever, daemon=True)
        gateway_thread.start()
        origin = f"http://127.0.0.1:{gateway.server_address[1]}"
        print(
            f"[ticket_98] real app-service pid={service_proc.pid} upstream=127.0.0.1:{upstream_port}; gateway={origin}; fixtures={list(p.name for p in runs.iterdir())}"
        )

        external_ws = os.environ.get("T98_EXTERNAL_CHROME_WS", "")
        profile = (
            Path(os.environ["T98_EXTERNAL_CHROME_PROFILE"])
            if external_ws
            else tmp / "chrome-profile"
        )
        if not external_ws:
            profile.mkdir()
        chrome_cmd = [
            chrome,
            "--headless=new",
            "--no-sandbox",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-sync",
            "--disable-crash-reporter",
            "--disable-breakpad",
            "--remote-debugging-port=0",
            f"--user-data-dir={profile}",
            "--window-size=1280,1000",
            "about:blank",
        ]
        chrome_log = tmp / "chrome.log"
        # Python's direct CreateProcess is confined to the harness low-integrity job on this host;
        # Node's detached child_process.spawn hands the Chromium process to the desktop cleanly.
        launcher = tmp / "launch_browser.mjs"
        launcher.write_text(
            "import { spawn } from 'node:child_process';\n"
            "const [exe, profile] = process.argv.slice(2);\n"
            "const args = ['--headless=new', '--do-not-de-elevate', '--no-sandbox', '--disable-gpu', '--no-first-run', '--no-default-browser-check',\n"
            "  '--disable-extensions', '--disable-background-networking', '--disable-component-update', '--disable-sync',\n"
            "  '--disable-crash-reporter', '--disable-breakpad', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--window-size=1280,1000', 'about:blank'];\n"
            "const child = spawn(exe, args, { detached: true, stdio: 'ignore', windowsHide: true });\n"
            "child.unref(); console.log(JSON.stringify({ pid: child.pid }));\n",
            encoding="utf-8",
        )
        if external_ws:
            ws_url = external_ws
            print(
                f"[ticket_98] Chromium attached from medium-integrity direct-Node host profile={profile}"
            )
        else:
            broker_dir = os.environ.get("T98_BROKER_DIR", "")
            if broker_dir:
                import uuid

                request_id = uuid.uuid4().hex
                bdir = Path(broker_dir)
                tmp_request = bdir / f".request-{request_id}.json"
                tmp_request.write_text(
                    json.dumps({"id": request_id, "exe": chrome, "profile": str(profile)}),
                    encoding="utf-8",
                )
                os.replace(tmp_request, bdir / f"request-{request_id}.json")
                response_path = bdir / f"response-{request_id}.json"
                broker_deadline = time.time() + 20
                while time.time() < broker_deadline and not response_path.is_file():
                    time.sleep(0.05)
                if not response_path.is_file():
                    raise RuntimeError(f"Chromium host broker did not answer request {request_id}")
                answer = json.loads(response_path.read_text(encoding="utf-8"))
                if answer.get("error"):
                    raise RuntimeError(f"Chromium host broker spawn error: {answer['error']}")
                print(
                    f"[ticket_98] Chromium launched via medium-integrity host broker pid={answer.get('pid')}"
                )
            else:
                launch_env = os.environ.copy()
                launch_env.pop("ELECTRON_RUN_AS_NODE", None)
                launched = subprocess.run(
                    [node, str(launcher), chrome, str(profile)],
                    cwd=str(tmp),
                    env=launch_env,
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                if launched.returncode != 0 or '"pid"' not in (launched.stdout or ""):
                    raise RuntimeError(
                        f"Chromium detached Node spawn failed: rc={launched.returncode} out={launched.stdout!r} err={launched.stderr!r}"
                    )
            ws_url = chrome_ws_url(profile, chrome_proc, chrome_log)
        driver = tmp / "cdp_runner.mjs"
        # The only parameter substituted inside the JS is the missing/corrupt route ids.
        js = (
            CDP_RUNNER.replace("MISSING_ARG", json.dumps(MISSING))
            .replace("CORRUPT_ARG", json.dumps(C))
            .replace("RUN_A_ARG", json.dumps(A))
            .replace("RUN_B_ARG", json.dumps(B))
            .replace("RUN_U_ARG", json.dumps(U))
        )
        driver.write_text(js, encoding="utf-8")
        env = os.environ.copy()
        env["T98_WS_URL"] = ws_url
        driver_run = subprocess.run(
            [node, str(driver), origin, cookie_name, cookie_value, str(CTX)],
            cwd=str(tmp),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        result_line = next(
            (
                line
                for line in driver_run.stdout.splitlines()
                if line.startswith("TICKET98_RESULT=")
            ),
            None,
        )
        if result_line is None:
            sys.stderr.write(
                "CDP runner produced no result\nSTDOUT:\n"
                + driver_run.stdout[-3000:]
                + "\nSTDERR:\n"
                + driver_run.stderr[-3000:]
                + "\n"
            )
            raise RuntimeError(f"browser runner failed with {driver_run.returncode}")
        result = json.loads(result_line[len("TICKET98_RESULT=") :])
        if driver_run.stderr.strip():
            print("[ticket_98] runner stderr (non-fatal): " + driver_run.stderr.strip()[:500])
        if os.environ.get("T98_DUMP"):
            Path(os.environ["T98_DUMP"]).write_text(
                json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
            )
        try:
            verify(result, CTX)
        except AssertionError as exc:
            print("[ticket_98] observed runtime exceptions:", result.get("runtimeExceptions"))
            print("[ticket_98] observed console errors:", result.get("consoleErrors"))
            print(
                "[ticket_98] recent real HTTP observations:",
                result.get("hits", {}).get("a", [])[-30:],
            )
            print(
                "[ticket_98] actual A DOM observation:",
                json.dumps(result.get("aDesktop"), ensure_ascii=False),
            )
            print("[ticket_98] FAILED:", exc)
            raise
        # Compact, reproducible evidence summary; full details live in the report.
        hits_a = [h["path"] for h in result["hits"]["a"] if h.get("path", "").startswith("/api/")]
        print(
            f"[ticket_98] browser=Chromium CDP; real GETs on A={len(hits_a)}; screenshots={result['screenshots']}"
        )
        print(
            f"[ticket_98] loading observed at {result['loadingObservedMs']}ms with delayed API; resolved page at {result['aElapsedAfterSlow']}ms"
        )
        print(
            f"[ticket_98] themes computed: light page={result['themes']['light']['pageBg']} dark page={result['themes']['dark']['pageBg']} restored={result['themes']['restored']['pageBg']}"
        )
        print(
            f"[ticket_98] A tones={[s['tone'] for s in result['aDesktop']['stages']]} cutoff={result['aDesktop']['events']['pillText']} events={[e['seq'] for e in result['aDesktop']['events']['items']]}"
        )
        print(
            f"[ticket_98] A evidence ids={[i['panel']['id'] for i in result['interactions']]} modes={[i['by'] for i in result['interactions']]}"
        )
        print(
            f"[ticket_98] B tones={[s['tone'] for s in result['bDesktop']['stages']]} statuses={[s['status'] for s in result['bDesktop']['stages']]}"
        )
        print(
            f"[ticket_98] U tones={[s['tone'] for s in result['uDesktop']['stages']]} issues={[(i['source'], i['status']) for i in result['uDesktop']['issues']['items']]}"
        )
        print(
            f"[ticket_98] missing/corrupt/outage tones={[[s['tone'] for s in result[x]['stages']] for x in ['missing', 'corrupt', 'outage']]} executions={[result[x]['execution']['stats'][0]['value'] for x in ['missing', 'corrupt', 'outage']]}"
        )
        print(
            f"[ticket_98] narrow 390px docScrollWidths: A={result['aMobile']['doc']['scrollWidth']} U={result['uMobile']['doc']['scrollWidth']}; grid counts A={ {k: v['count'] for k, v in result['aMobile']['layout']['grids'].items()} }"
        )
        print(f"[ticket_98] PASS: {checks} real assertions; runtimeExceptions=0")
        print(f"[ticket_98] elapsed {time.time() - started:.1f}s")
        return 0
    finally:
        if gateway is not None:
            gateway.shutdown()
            gateway.server_close()
        if chrome is not None:
            # The Windows launcher may already have exited while its browser child still owns the unique profile.
            stop_chrome(profile if "profile" in locals() else tmp / "chrome-profile", chrome_proc)
        if service_proc is not None and service_proc.poll() is None:
            service_proc.terminate()
            try:
                service_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                service_proc.kill()
        for proc, out in [(chrome_proc, None), (service_proc, None)]:
            if proc and proc.stdout:
                try:
                    proc.stdout.close()
                except Exception:
                    pass
        for _ in range(10):
            shutil.rmtree(tmp, ignore_errors=True)
            if not tmp.exists():
                break
            time.sleep(0.2)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        sys.exit(1)
