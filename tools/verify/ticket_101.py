#!/usr/bin/env python3
"""工单 #101 独立验收：评价档案的真实 app-service/HTTP + 真实构建产物 + Chrome CDP。

本脚本不导入、不调用实现方的单元测试，也不读取实现方的自报结果。它自行生成临时 run
目录，启动仓库真实的 app-service，在同一源上经轻量观测网关进入真实 UI。浏览器里用鼠标、
键盘与 history/popstate 操作，断言 DOM、计算样式、真实文件读取和零写入。

默认运行 UI/desktop/Python 全量门禁；--quick 只跳过这些慢门禁，仍必须重新构建 UI 并跑完
所有真实浏览器场景。证据（截图、浏览器观察 JSON、网关 HTTP 记录、服务日志、各命令日志）
保存在本工单私有的 .se/ctx/13/verify-<时间> 目录。脚本绝不修改生产代码或测试。
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
WORKTREE = ROOT
CTX = ROOT.parents[1] / "ctx" / "13"
UI = ROOT / "src" / "ui"
DIST = UI / "dist"
CHROME_CANDIDATES = [
    os.environ.get("TICKET_101_CHROME"),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

A = "run-101-dossier"
B = "run-101-waiting"
C = "run-101-human"
D = "run-101-accepted"
E = "run-101-broken"
F = "run-101-no-evaluation"
ALL_RUNS = [A, B, C, D, E, F]
RID = "本次独立验收由 ticket_101.py 自行写入"

checks = 0
evidence: dict[str, Any] = {}


def check(condition: object, message: str) -> None:
    global checks
    checks += 1
    if not condition:
        raise AssertionError(message)


def sha_text(text: str) -> str:
    return (
        "sha256:"
        + hashlib.sha256(text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")).hexdigest()
    )


def sha_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump_json(path: Path, value: object, bom: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + body.encode("utf-8"))


def put_text(path: Path, value: str, bom: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + value.encode("utf-8"))


def j(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def new_run(
    runs: Path, run_id: str, title: str, status: str, evaluation: dict[str, Any] | None
) -> Path:
    run = runs / run_id
    manifest: dict[str, Any] = {
        "idea": title,
        "created_at": "2026-12-22T01:00:00.000Z",
        "project_path": r"C:\synthetic\ticket-101",
    }
    if evaluation is not None:
        manifest["evaluation"] = {
            "enabled": True,
            "cycle_id": "ecycle-0101",
            "template_version": "se.evaluation.report.v1",
            "policy_version": "policy-v1",
            "max_revisions": 2,
            **evaluation,
        }
    state: dict[str, Any] = {
        "run_id": run_id,
        "seq": 12,
        "status": status,
        "project_path": r"C:\synthetic\ticket-101",
        "created_at": "2026-12-22T01:00:00.000Z",
        "updated_at": "2026-12-22T04:00:00.000Z",
        "tasks": [
            {"id": "T-1", "status": "DONE"},
            {"id": "T-2", "status": "NEEDS_HUMAN" if status == "needs_human" else "DONE"},
        ],
        "tickets": [{"id": "TCK-001", "task_id": "T-1", "status": "DONE"}],
        "running": [],
        "queue": [],
        "quarantine": [],
    }
    if evaluation is not None:
        state["evaluation"] = evaluation
    dump_json(run / "manifest.json", manifest)
    dump_json(run / "state.json", state)
    dump_json(
        run / "graph.json",
        {"workflow": {"version": 1, "nodes": [], "edges": [], "playbooks": {}}, "tasks": []},
    )
    dump_json(run / "layout.json", {"viewport": {"x": 0, "y": 0, "zoom": 1}, "nodes": {}})
    put_text(
        run / "events.jsonl",
        j({"seq": 1, "event": "run_started", "run_id": run_id, "ts": "2026-12-22T01:00:01.000Z"})
        + "\n",
    )
    return run


def finding(
    fid: str,
    seat: str,
    *,
    severity: str,
    status: str,
    claim: str,
    kind: str = "fixable",
    required_change: str | None = None,
    missing_material: object = None,
    evidence_items: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": fid,
        "seat": seat,
        "severity": severity,
        "kind": kind,
        "status": status,
        "claim": claim,
        "rationale": f"依据冻结材料对「{claim}」作出的独立判断。",
    }
    if required_change is not None:
        out["required_change"] = required_change
    if missing_material is not None:
        out["missing_material"] = missing_material
    if evidence_items is not None:
        out["evidence"] = evidence_items
    return out


def write_eval(
    run: Path,
    eid: str,
    round_no: int,
    rev: str,
    target_text: str,
    *,
    cycle: str = "ecycle-0101",
    rule_version: str = "se-evaluation-rules.v1",
    template_version: str = "se.evaluation.report.v1",
    max_revisions: int = 1,
    decision: dict[str, Any],
    reviews: dict[str, dict[str, Any]],
    report: str | None,
    target_override: str | None = None,
    prior_blocking: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    base = run / "evaluations" / eid
    h = sha_text(target_text)
    target_rel = f"targets/{rev}.md"
    actual_target = target_override if target_override is not None else target_text
    put_text(run / target_rel, actual_target)
    request = {
        "schema_version": "se.evaluation.request.v1",
        "evaluation_id": eid,
        "cycle_id": cycle,
        "round_no": round_no,
        "proposal": {
            "revision_id": rev,
            "revision_no": int(rev.rsplit("-r", 1)[1]),
            "content_hash": h,
            "full_text": target_text,
        },
        "prior_blocking_findings": prior_blocking or [],
        "template_version": template_version,
    }
    plan = {
        "schema_version": "se.evaluation.plan.v1",
        "plan_id": f"evalplan-{eid[-4:]}",
        "max_revisions": max_revisions,
        "template_version": template_version,
        "rule_version": rule_version,
        "checklist_version": "checklist-core-v1",
    }
    snapshot = {
        "round_no": round_no,
        "proposal_hash": h,
        "request_hash": sha_text(eid + "/request"),
        "goal_hash": sha_text("ticket-101/goal"),
        "checklist_hash": sha_text("core-v1"),
    }
    dump_json(base / "request.json", request)
    dump_json(base / "plan.json", plan)
    dump_json(base / "input-snapshot.json", snapshot)
    dump_json(base / "decision.json", decision)
    dump_json(
        base / "revision-request.json",
        {"round_no": round_no, "required_changes": ["补齐回滚演练证据"]},
    )
    dump_json(
        base / "author-response.json", {"round_no": round_no, "summary": "作者逐项回应修改要求。"}
    )
    for seat in ("requirement", "feasibility", "delivery"):
        if seat in reviews:
            dump_json(base / "reviews" / f"{seat}.json", reviews[seat])
    if report is not None:
        put_text(base / "evaluation.md", report)
    return {
        "evaluation_id": eid,
        "round_no": round_no,
        "rev": rev,
        "hash": h,
        "target_path": target_rel,
    }


def acceptance(
    aid: str,
    eid: str,
    rev: str,
    proposal_hash: str,
    *,
    cycle: str = "ecycle-0101",
    kind: str = "auto",
    human: str | None = None,
    waived: list[dict[str, Any]] | None = None,
    conditions: list[str] | None = None,
    advisory: list[dict[str, Any]] | None = None,
    proposal_path: str | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": "se.evaluation.acceptance_record.v1",
        "acceptance_id": aid,
        "cycle_id": cycle,
        "evaluation_id": eid,
        "decision_id": f"evaldec-{eid[-4:]}",
        "acceptance_kind": kind,
        "proposal_revision_id": rev,
        "proposal_hash": proposal_hash,
        "proposal_path": proposal_path if proposal_path is not None else f"targets/{rev}.md",
        "accepted_at": "2026-12-22T12:00:00Z",
        "human_decision_id": human,
        "goal_ref": {
            "goal_id": "goal-0101",
            "version": "v1",
            "content_hash": sha_text("ticket-101/goal"),
            "path": "targets/goal.json",
        },
        "waived_blocking_findings": waived or [],
        "conditions": conditions or [],
        "advisory_findings": advisory or [],
    }


def human_record(
    hid: str,
    eid: str,
    decision: str,
    reason: str,
    *,
    extra: int = 0,
    required: list[str] | None = None,
    conditions: list[str] | None = None,
    waivers: list[dict[str, Any]] | None = None,
    rev: str | None = None,
) -> dict[str, Any]:
    return {
        "human_decision_id": hid,
        "evaluation_id": eid,
        "automation_decision_id": f"evaldec-{eid[-4:]}",
        "decision": decision,
        "reason": reason,
        "extra_revisions": extra,
        "round_no": 1,
        "created_at": "2026-12-22T09:00:00Z",
        "proposal_revision_id": rev,
        "required_changes": required or [],
        "conditions": conditions or [],
        "waivers": waivers or [],
    }


HD_REPORT = (
    "# 人工决定报告\n\n## 决定\n\n{decision}\n\n## 理由\n\n{reason}\n\n"
    "## 豁免的问题与接受的风险\n\n{risk}\n\n## 下游约束\n\n{conditions}\n\n"
    "## 对应自动评价\n\n自动化记录保持原样，不被人工留痕覆盖。\n"
)


def build_fixtures(runs: Path) -> dict[str, Any]:
    runs.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {}
    template = "se.evaluation.report.v1"

    # ── A：真实当前轮 + 历史轮，自动接受有效，预算、三席、报告、复盘齐全 ────────────
    t1 = "# 冻结方案 r1\n\n第一轮原文，仅历史可见。\n历史原文标记 HIST-ORIGINAL-101。\n"
    t2 = "# 冻结方案 r2\n\n当前方案原文：新增回滚演练步骤。\n当前原文标记 CURRENT-ORIGINAL-101。\n"
    h1, h2 = sha_text(t1), sha_text(t2)
    r1, r2 = "proposal-0001-r1", "proposal-0001-r2"
    state_a = {
        "cycle_id": "ecycle-0101",
        "status": "accepted",
        "current_round": 2,
        "current_evaluation_id": "eval-0002",
        "current_acceptance_id": "acceptance-0002",
        "current_proposal_revision_id": r2,
        "current_proposal_hash": h2,
        "revisions_used": 2,
        "max_revisions": 2,
        "max_revisions_source": "state",
    }
    run_a = new_run(runs, A, "发布闸门：评价档案的真实当前轮与历史轮", "completed", state_a)
    dump_json(
        run_a / "targets" / "goal.json",
        {"goal_id": "goal-0101", "version": "v1", "text": "可追溯的发布闸门"},
    )
    report1 = (
        "report_type: evaluation\nreport_version: se.evaluation.report.v0-legacy\nevaluation_id: eval-0001\n\n"
        "# 多智能体评价报告\n\n## 历史结论\n\n历史轮次报告 UNIQUE-HIST-REPORT-101：回滚步骤尚未写全。\n"
    )
    dec1 = {
        "decision_id": "evaldec-0001",
        "outcome": "revise",
        "rule_id": "rule-historical-101",
        "policy_version": "policy-v1",
        "next_action": {"type": "revise"},
        "reason_codes": ["historical_blocking_open"],
        "open_blocking_finding_ids": ["eval-0001/requirement/F01", "eval-0001/delivery/F01"],
        "budget": {"max_revisions": 1, "revisions_used": 1, "revisions_remaining": 0},
        "target": {"proposal_revision_id": r1, "content_hash": h1},
        "prior_finding_results": [],
    }
    write_eval(
        run_a,
        "eval-0001",
        1,
        r1,
        t1,
        report=report1,
        decision=dec1,
        reviews={
            "requirement": {
                "review_id": "eval-0001/requirement/R1",
                "evaluation_id": "eval-0001",
                "seat": "requirement",
                "status": "complete",
                "findings": [
                    finding(
                        "eval-0001/requirement/F01",
                        "requirement",
                        severity="blocking",
                        status="open",
                        claim="历史需求意见：回滚步骤尚未写全",
                        required_change="写明回滚步骤",
                        evidence_items=[
                            {"source": "goal", "ref": "G-HIST-01", "quote": "历史冻结原文"}
                        ],
                    )
                ],
                "prior_finding_reviews": [
                    {
                        "finding_id": "eval-0000/requirement/F01",
                        "resolution": "resolved",
                        "reason": "更早的历史问题已关闭。",
                    }
                ],
            },
            "feasibility": {
                "review_id": "eval-0001/feasibility/R1",
                "evaluation_id": "eval-0001",
                "seat": "feasibility",
                "status": "complete",
                "findings": [
                    finding(
                        "eval-0001/feasibility/F01",
                        "feasibility",
                        severity="advisory",
                        status="open",
                        claim="历史技术建议：补充故障注入说明",
                    )
                ],
                "prior_finding_reviews": [],
            },
            "delivery": {
                "review_id": "eval-0001/delivery/R1",
                "evaluation_id": "eval-0001",
                "seat": "delivery",
                "status": "complete",
                "findings": [
                    finding(
                        "eval-0001/delivery/F01",
                        "delivery",
                        severity="blocking",
                        status="open",
                        claim="历史交付意见：演练记录缺失",
                        required_change="补充演练记录",
                    )
                ],
                "prior_finding_reviews": [],
            },
        },
    )
    report2 = (
        f"report_type: evaluation\nreport_version: {template}\nevaluation_id: eval-0002\ncycle_id: ecycle-0101\n\n"
        "# 多智能体评价报告\n\n"
        "## 规则结论\n\n"
        "本轮通过，仍保留一条技术建议。请核对 **回滚演练** 与 `rollback-check`。\n\n"
        "- 三席独立留痕\n- 规则未被人为覆盖\n\n"
        "| 项目 | 结果 |\n| --- | --- |\n| 回滚 | 已验证 |\n\n"
        "> 受控原文只读展示。\n\n"
        "<script>window.__ev101Xss = (window.__ev101Xss || 0) + 1</script>\n"
        '<img src=x onerror="window.__ev101Xss = 99">\n'
        '<a href="javascript:alert(1)">伪造链接</a>\n'
        '<iframe srcdoc="<script>parent.__ev101Xss=777</script>"></iframe>\n'
    )
    dec2 = {
        "decision_id": "evaldec-0002",
        "outcome": "pass",
        "rule_id": "rule-all-blocking-closed-101",
        "policy_version": "policy-v2",
        "next_action": {"type": "accept"},
        "reason_codes": ["all_blocking_resolved", "advisory_recorded"],
        "open_blocking_finding_ids": [],
        "budget": {"max_revisions": 2, "revisions_used": 2, "revisions_remaining": 0},
        "target": {"proposal_revision_id": r2, "content_hash": h2},
        "prior_finding_results": [
            {
                "finding_id": "eval-0001/requirement/F01",
                "resolution": "resolved",
                "reason": "规则汇总：需求旧阻断已关闭。",
                "seat": "requirement",
            },
            {
                "finding_id": "eval-0001/delivery/F03",
                "resolution": "withdrawn",
                "reason": "规则汇总：交付旧建议已撤回。",
                "seat": "delivery",
            },
            {
                "finding_id": "eval-0001/delivery/F01",
                "resolution": "unresolved",
                "reason": "规则汇总：交付旧项仍未关闭。",
                "seat": "delivery",
            },
        ],
    }
    write_eval(
        run_a,
        "eval-0002",
        2,
        r2,
        t2,
        report=report2,
        decision=dec2,
        max_revisions=2,
        prior_blocking=[
            {"id": "eval-0001/requirement/F01", "seat": "requirement"},
            {"id": "eval-0001/delivery/F01", "seat": "delivery"},
        ],
        reviews={
            "requirement": {
                "review_id": "eval-0002/requirement/R2",
                "evaluation_id": "eval-0002",
                "seat": "requirement",
                "status": "complete",
                "findings": [
                    finding(
                        "eval-0002/requirement/F01",
                        "requirement",
                        severity="blocking",
                        status="resolved",
                        claim="历史需求阻断已关闭：回滚步骤已补齐",
                        required_change="补齐可执行回滚步骤",
                        missing_material="生产演练原始日志",
                        evidence_items=[
                            {"source": "goal", "ref": "G-ROLLBACK-01", "quote": "回滚可复现"}
                        ],
                        kind="fixable",
                    ),
                    finding(
                        "eval-0002/requirement/F09",
                        "requirement",
                        severity="advisory",
                        status="open",
                        claim="建议：保留更详细的回滚时序日志",
                        required_change="记录每步时间戳",
                    ),
                ],
                "prior_finding_reviews": [
                    {
                        "finding_id": "eval-0001/requirement/F01",
                        "resolution": "resolved",
                        "reason": "需求席确认回滚证据已补齐。",
                        "seat": "requirement",
                    },
                    {
                        "finding_id": "eval-0001/delivery/F03",
                        "resolution": "withdrawn",
                        "reason": "需求席来源称旧项已撤回。",
                        "seat": "delivery",
                    },
                ],
            },
            "feasibility": {
                "review_id": "eval-0002/feasibility/R2",
                "evaluation_id": "eval-0002",
                "seat": "feasibility",
                "status": "complete",
                "findings": [
                    finding(
                        "eval-0002/feasibility/F01",
                        "feasibility",
                        severity="advisory",
                        status="open",
                        claim="技术建议：在发布前跑一次故障注入",
                        required_change="附故障注入记录",
                        missing_material="故障注入环境快照",
                    )
                ],
                "prior_finding_reviews": [],
            },
            "delivery": {
                "review_id": "eval-0002/delivery/R2",
                "evaluation_id": "eval-0002",
                "seat": "delivery",
                "status": "partial",
                "findings": [
                    finding(
                        "eval-0002/delivery/F01",
                        "delivery",
                        severity="advisory",
                        status="open",
                        claim="交付建议：补充可追溯的演练结论",
                        required_change="链接验收记录",
                    )
                ],
                "prior_finding_reviews": [
                    {
                        "finding_id": "eval-0001/delivery/F03",
                        "resolution": "unresolved",
                        "reason": "交付席仍认为旧项未关闭。",
                        "seat": "delivery",
                    },
                    {
                        "finding_id": "eval-0001/delivery/F01",
                        "resolution": "unresolved",
                        "reason": "交付席确认旧阻断仍未关闭。",
                        "seat": "delivery",
                    },
                ],
            },
        },
    )
    acc2 = acceptance("acceptance-0002", "eval-0002", r2, h2)
    dump_json(run_a / "acceptances" / "acceptance-0002.json", acc2)
    meta["A"] = {"h1": h1, "h2": h2, "rev1": r1, "rev2": r2, "target2": t2}

    # ── B：等待人工的质量型裁决；规则结论 needs_human 与开放阻断项并存 ─────────────
    t5 = "# 冻结方案 r2\n\n待负责人裁决的发布方案 WAITING-ORIGINAL-101。\n"
    h5, r5 = sha_text(t5), "proposal-0005-r2"
    state_b = {
        "cycle_id": "ecycle-0105",
        "status": "waiting_human",
        "waiting_human": {"reason": "needs_human"},
        "current_round": 2,
        "current_evaluation_id": "eval-0005",
        "current_acceptance_id": None,
        "current_proposal_revision_id": r5,
        "current_proposal_hash": h5,
        "revisions_used": 1,
        "max_revisions": 2,
    }
    run_b = new_run(runs, B, "等待人工：规则把阻断项交还负责人", "needs_human", state_b)
    dump_json(run_b / "targets" / "goal.json", {"goal_id": "goal-0105", "version": "v1"})
    dec5 = {
        "decision_id": "evaldec-0005",
        "outcome": "needs_human",
        "rule_id": "rule-owner-decision-101",
        "policy_version": "policy-v1",
        "next_action": {"type": "needs_human"},
        "reason_codes": ["owner_decision_required", "blocking_findings_open"],
        "open_blocking_finding_ids": ["eval-0005/requirement/F01", "eval-0005/feasibility/F01"],
        "budget": {"max_revisions": 2, "revisions_used": 1, "revisions_remaining": 1},
        "target": {"proposal_revision_id": r5, "content_hash": h5},
        "prior_finding_results": [
            {
                "finding_id": "eval-0004/requirement/F01",
                "resolution": "resolved",
                "reason": "上一轮问题已关闭。",
                "seat": "requirement",
            }
        ],
    }
    report5 = f"report_type: evaluation\nreport_version: {template}\n\n# 多智能体评价报告\n\n## 等待裁决\n\n仍有开放阻断项，不能自动通过。\n"
    write_eval(
        run_b,
        "eval-0005",
        2,
        r5,
        t5,
        cycle="ecycle-0105",
        report=report5,
        decision=dec5,
        max_revisions=2,
        reviews={
            "requirement": {
                "review_id": "eval-0005/requirement/R2",
                "evaluation_id": "eval-0005",
                "seat": "requirement",
                "status": "complete",
                "findings": [
                    finding(
                        "eval-0005/requirement/F01",
                        "requirement",
                        severity="blocking",
                        status="open",
                        claim="需求阻断：验收边界仍需负责人裁决",
                        kind="owner_decision",
                        required_change="明确接受的剩余风险",
                        evidence_items=[{"source": "proposal", "ref": r5, "quote": "待负责人裁决"}],
                    ),
                    finding(
                        "eval-0005/requirement/F02",
                        "requirement",
                        severity="advisory",
                        status="open",
                        claim="建议：补充术语表",
                    ),
                ],
                "prior_finding_reviews": [],
            },
            "feasibility": {
                "review_id": "eval-0005/feasibility/R2",
                "evaluation_id": "eval-0005",
                "seat": "feasibility",
                "status": "partial",
                "findings": [
                    finding(
                        "eval-0005/feasibility/F01",
                        "feasibility",
                        severity="blocking",
                        status="open",
                        claim="技术阻断：灰度回滚窗口尚未验证",
                        kind="owner_decision",
                        required_change="提供验证或接受风险",
                        missing_material="灰度发布环境记录",
                    )
                ],
                "prior_finding_reviews": [],
            },
            "delivery": {
                "review_id": "eval-0005/delivery/R2",
                "evaluation_id": "eval-0005",
                "seat": "delivery",
                "status": "complete",
                "findings": [],
                "prior_finding_reviews": [],
            },
        },
    )
    meta["B"] = {"h": h5, "rev": r5}

    # ── C：人工豁免接受；四类人工决定；报告在独立人工档案中保留 ───────────────────
    t7 = "# 冻结方案 r3\n\n人工带条件接受的范围 HUMAN-ORIGINAL-101。\n"
    h7, r7 = sha_text(t7), "proposal-0007-r3"
    state_c = {
        "cycle_id": "ecycle-0107",
        "status": "accepted",
        "current_round": 1,
        "current_evaluation_id": "eval-0007",
        "current_acceptance_id": "acceptance-0007",
        "current_proposal_revision_id": r7,
        "current_proposal_hash": h7,
        "revisions_used": 2,
        "max_revisions": 1,
        "budget_adjustments": [{"human_decision_id": "hd-0006", "extra_revisions": 1}],
    }
    run_c = new_run(runs, C, "人工决定：带风险豁免的接受依据", "completed", state_c)
    dump_json(run_c / "targets" / "goal.json", {"goal_id": "goal-0107", "version": "v1"})
    waiver_item = {
        "finding_id": "eval-0007/requirement/F01",
        "seat": "requirement",
        "claim": "上线范围需负责人裁决",
        "risk": "限定灰度范围",
        "reason": "回滚开关可立即止损",
        "conditions": ["仅限内部灰度"],
    }
    advisory_item = {
        "finding_id": "eval-0007/feasibility/F01",
        "seat": "feasibility",
        "claim": "建议：保留回滚开关",
        "required_change": "记录开关位置",
    }
    dec7 = {
        "decision_id": "evaldec-0007",
        "outcome": "needs_human",
        "rule_id": "rule-owner-waiver-101",
        "policy_version": "policy-v2",
        "next_action": {"type": "needs_human"},
        "reason_codes": ["owner_decision_required", "risk_acceptance_required"],
        "open_blocking_finding_ids": ["eval-0007/requirement/F01", "eval-0007/delivery/F01"],
        "budget": {"max_revisions": 1, "revisions_used": 2, "revisions_remaining": 0},
        "target": {"proposal_revision_id": r7, "content_hash": h7},
        "prior_finding_results": [],
    }
    report7 = f"report_type: evaluation\nreport_version: {template}\n\n# 多智能体评价报告\n\n## 自动结论\n\n规则要求负责人决定；自动结论保持 needs_human，不被下面的接受记录改写。\n"
    write_eval(
        run_c,
        "eval-0007",
        1,
        r7,
        t7,
        cycle="ecycle-0107",
        report=report7,
        decision=dec7,
        max_revisions=1,
        reviews={
            "requirement": {
                "review_id": "eval-0007/requirement/R1",
                "evaluation_id": "eval-0007",
                "seat": "requirement",
                "status": "complete",
                "findings": [
                    finding(
                        "eval-0007/requirement/F01",
                        "requirement",
                        severity="blocking",
                        status="open",
                        claim="上线范围需负责人裁决",
                        kind="owner_decision",
                        required_change="由负责人书面接受风险",
                        evidence_items=[
                            {"source": "goal", "ref": "G-HUMAN-01", "quote": "上线范围"}
                        ],
                    )
                ],
                "prior_finding_reviews": [],
            },
            "feasibility": {
                "review_id": "eval-0007/feasibility/R1",
                "evaluation_id": "eval-0007",
                "seat": "feasibility",
                "status": "complete",
                "findings": [
                    finding(
                        "eval-0007/feasibility/F01",
                        "feasibility",
                        severity="advisory",
                        status="open",
                        claim="建议：保留回滚开关",
                        required_change="记录开关位置",
                    )
                ],
                "prior_finding_reviews": [],
            },
            "delivery": {
                "review_id": "eval-0007/delivery/R1",
                "evaluation_id": "eval-0007",
                "seat": "delivery",
                "status": "complete",
                "findings": [
                    finding(
                        "eval-0007/delivery/F01",
                        "delivery",
                        severity="blocking",
                        status="open",
                        claim="灰度观测窗口不足",
                        kind="owner_decision",
                        required_change="延长时间或豁免",
                    )
                ],
                "prior_finding_reviews": [],
            },
        },
    )
    hd_dir = run_c / "evaluations" / "eval-0007" / "human-decisions"
    humans_c = [
        human_record(
            "hd-0005",
            "eval-0007",
            "accept",
            "风险有边界，带条件接受。",
            waivers=[waiver_item],
            conditions=["上线后 24 小时内提交观测报告"],
            rev=r7,
        ),
        human_record(
            "hd-0006",
            "eval-0007",
            "request_revision",
            "先补一次修订：补齐观测窗口，再送评。",
            extra=1,
            required=["补齐观测窗口", "增加回滚开关证据"],
            conditions=["下一轮携带更新后的演练记录"],
            rev=r7,
        ),
        human_record("hd-0007", "eval-0007", "terminate", "曾考虑终止：风险窗口无法收敛。", rev=r7),
        human_record(
            "hd-0008", "eval-0007", "retry_evaluation", "评审进程异常，重试评价。", rev=r7
        ),
    ]
    for index, rec in enumerate(humans_c):
        dump_json(hd_dir / f"{rec['human_decision_id']}.json", rec)
        put_text(
            hd_dir / f"{rec['human_decision_id']}.md",
            HD_REPORT.format(
                decision=f"人工记录 {rec['human_decision_id']}：{rec['decision']}。",
                reason=rec["reason"],
                risk="接受的风险：限定灰度范围；回滚开关可立即止损。"
                if index == 0
                else "本记录未豁免阻断项。",
                conditions="；".join(rec["conditions"]) or "依照记录的下游条件执行。",
            ),
        )
    acc7 = acceptance(
        "acceptance-0007",
        "eval-0007",
        r7,
        h7,
        cycle="ecycle-0107",
        kind="human_waiver",
        human="hd-0005",
        waived=[waiver_item],
        conditions=["上线后 24 小时内提交观测报告"],
        advisory=[advisory_item],
    )
    dump_json(run_c / "acceptances" / "acceptance-0007.json", acc7)
    meta["C"] = {"h": h7, "rev": r7}

    # ── D：有效的人工接受（不带豁免），补全第三类接受记录 ───────────────────────
    t8 = "# 冻结方案 r1\n\n人工接受，无豁免项。\n"
    h8, r8 = sha_text(t8), "proposal-0008-r1"
    state_d = {
        "cycle_id": "ecycle-0108",
        "status": "accepted",
        "current_round": 1,
        "current_evaluation_id": "eval-0008",
        "current_acceptance_id": "acceptance-0008",
        "current_proposal_revision_id": r8,
        "current_proposal_hash": h8,
        "revisions_used": 1,
        "max_revisions": 2,
    }
    run_d = new_run(runs, D, "人工接受：有效的接受记录", "completed", state_d)
    dump_json(run_d / "targets" / "goal.json", {"goal_id": "goal-0108", "version": "v1"})
    dec8 = {
        "decision_id": "evaldec-0008",
        "outcome": "pass",
        "rule_id": "rule-auto-pass-101",
        "policy_version": "policy-v2",
        "next_action": {"type": "accept"},
        "reason_codes": ["all_blocking_cleared"],
        "open_blocking_finding_ids": [],
        "budget": {"max_revisions": 2, "revisions_used": 1, "revisions_remaining": 1},
        "target": {"proposal_revision_id": r8, "content_hash": h8},
        "prior_finding_results": [],
    }
    write_eval(
        run_d,
        "eval-0008",
        1,
        r8,
        t8,
        cycle="ecycle-0108",
        report=f"report_type: evaluation\nreport_version: {template}\n\n# 多智能体评价报告\n\n无阻断项。\n",
        decision=dec8,
        max_revisions=2,
        reviews={
            "requirement": {
                "review_id": "eval-0008/requirement/R1",
                "evaluation_id": "eval-0008",
                "seat": "requirement",
                "status": "complete",
                "findings": [],
                "prior_finding_reviews": [],
            },
            "feasibility": {
                "review_id": "eval-0008/feasibility/R1",
                "evaluation_id": "eval-0008",
                "seat": "feasibility",
                "status": "complete",
                "findings": [],
                "prior_finding_reviews": [],
            },
            "delivery": {
                "review_id": "eval-0008/delivery/R1",
                "evaluation_id": "eval-0008",
                "seat": "delivery",
                "status": "complete",
                "findings": [],
                "prior_finding_reviews": [],
            },
        },
    )
    rec8 = human_record(
        "hd-0008",
        "eval-0008",
        "accept",
        "规则已通过，经负责人复核后接受。",
        conditions=["上线后观察 48 小时"],
        rev=r8,
    )
    rec8["automation_decision_id"] = "evaldec-0008"
    put_text(run_d / "evaluations" / "eval-0008" / "human-decisions" / "hd-0008.json", j(rec8))
    put_text(
        run_d / "evaluations" / "eval-0008" / "human-decisions" / "hd-0008.md",
        HD_REPORT.format(
            decision="人工接受。",
            reason=rec8["reason"],
            risk="无豁免阻断项。",
            conditions="上线后观察 48 小时。",
        ),
    )
    acc8 = acceptance(
        "acceptance-0008",
        "eval-0008",
        r8,
        h8,
        cycle="ecycle-0108",
        kind="human",
        human="hd-0008",
        conditions=["上线后观察 48 小时"],
    )
    dump_json(run_d / "acceptances" / "acceptance-0008.json", acc8)
    meta["D"] = {"h": h8, "rev": r8}

    # ── E：恶意/未知/缺失/坏 JSON/哈希不符/模板错配的诚实降级 ────────────────────
    original_e = "# 冻结方案\n\n原始哈希使用的文本。\n"
    tampered = "# 冻结方案\n\n实际文件被篡改，不应被视为已核验。\n"
    he = sha_text(original_e)
    re = "proposal-0011-r1"
    state_e = {
        "cycle_id": "ecycle-0111",
        "status": "waiting_human",
        "waiting_human": {"reason": "alien_reason"},
        "current_round": 1,
        "current_evaluation_id": "eval-0011",
        "current_acceptance_id": "acceptance-0011",
        "current_proposal_revision_id": re,
        "current_proposal_hash": sha_text("pointer-drift"),
        "revisions_used": 1,
        "max_revisions": 1,
    }
    run_e = new_run(runs, E, "畸形与缺失：只陈列仍可读的原文", "needs_human", state_e)
    dump_json(run_e / "targets" / "goal.json", {"goal_id": "goal-0111", "version": "v1"})
    dege = {
        "decision_id": "evaldec-0011",
        "outcome": "quarantined_unknown",
        "rule_id": "rule-degrade-101",
        "policy_version": "policy-v0",
        "next_action": {"type": "mystery_action"},
        "reason_codes": ["unknown_owner_rule"],
        "open_blocking_finding_ids": ["eval-0011/requirement/F01"],
        "budget": {"max_revisions": 1, "revisions_used": 1, "revisions_remaining": 0},
        "target": {"proposal_revision_id": re, "content_hash": he},
        "prior_finding_results": [],
    }
    report_e = "report_type: evaluation\nreport_version: se.evaluation.report.v9-future\n\n# 多智能体评价报告\n\n模板版本未对齐的原文仍然只读展示。\n\n<script>window.__ev101Xss=555</script>\n"
    write_eval(
        run_e,
        "eval-0011",
        1,
        re,
        original_e,
        cycle="ecycle-0111",
        report=report_e,
        decision=dege,
        max_revisions=1,
        target_override=tampered,
        reviews={
            "requirement": {
                "review_id": "eval-0011/requirement/R1",
                "evaluation_id": "eval-0011",
                "seat": "requirement",
                "status": "experimental_status",
                "findings": [
                    finding(
                        "eval-0011/requirement/F01",
                        "requirement",
                        severity="blocking",
                        status="limbo",
                        claim="未知状态必须保留原值",
                        kind="custom_kind",
                        required_change="补充缺失证据",
                        missing_material={"kind": "missing trace"},
                    )
                ],
                "prior_finding_reviews": [],
            },
        },
    )
    put_text(
        run_e / "evaluations" / "eval-0011" / "reviews" / "feasibility.json",
        '{"seat":"feasibility","status":"complete","findings":[',
    )
    put_text(
        run_e / "evaluations" / "eval-0011" / "human-decisions" / "hd-0011.json",
        '{"human_decision_id":"hd-0011",',
    )
    put_text(
        run_e / "evaluations" / "eval-0011" / "human-decisions" / "hd-0011.md",
        "# 人工决定报告\n\n损坏记录的配套原文。\n",
    )
    put_text(run_e / "evaluations" / "eval-0011" / "human-decisions" / "scratch.txt", "ignored")
    put_text(run_e / "acceptances" / "acceptance-0011.json", '{"acceptance_id":"acceptance-0011",')
    put_text(run_e / "acceptances" / "notes.txt", "ignored")
    put_text(run_e / "evaluations" / "eval-scratch" / "keep.txt", "ignored")
    meta["E"] = {"hash": he, "rev": re}

    # ── F：state.evaluation 整个切片缺失；默认概览和切回概览仍可用 ───────────────
    new_run(runs, F, "缺评价状态：评价模块单独降级，不拖垮运行概览", "completed", None)
    meta["F"] = {}
    return meta


# ─────────────────────────── 真实 app-service 与观测网关 ───────────────────────

SERVICE_JS = r"""
import { createAppService } from "./src/ui/server/app-service.ts";
const service = createAppService({
  appInfo: { name: "SE ticket101 independent verifier", version: "0.0.0", platform: process.platform },
  runsDir: process.env.T101_RUNS_DIR,
  assetsDir: process.env.T101_ASSETS_DIR,
  secureCookies: false,
});
const address = await service.start();
process.stdout.write("TICKET101_SERVICE=" + JSON.stringify(address) + "\n");
const stop = async () => { try { await service.close(); } finally { process.exit(0); } };
process.on("SIGTERM", stop); process.on("SIGINT", stop);
setInterval(() => {}, 1 << 30);
"""


class GatewayState:
    def __init__(self, port: int, log_path: Path) -> None:
        self.port = port
        self.log_path = log_path
        self.lock = threading.Lock()
        self.hits: list[dict[str, Any]] = []
        self.delay_ms = 0
        self.force_status = 0
        self.log_file = log_path.open("a", encoding="utf-8")

    def record(self, item: dict[str, Any]) -> None:
        with self.lock:
            self.hits.append(item)
            self.log_file.write(json.dumps(item, ensure_ascii=False) + "\n")
            self.log_file.flush()


class GatewayHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    state: GatewayState

    def log_message(self, _format: str, *_args: object) -> None:
        return

    def _handle(self, method: str) -> None:
        state = self.state
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/__control":
            query = urllib.parse.parse_qs(parsed.query)
            with state.lock:
                if query.get("reset_hits") == ["1"]:
                    state.hits.clear()
                if "delay_ms" in query:
                    state.delay_ms = int(query["delay_ms"][0])
                if "force_status" in query:
                    state.force_status = int(query["force_status"][0])
                payload = {
                    "hits": list(state.hits),
                    "delay_ms": state.delay_ms,
                    "force_status": state.force_status,
                }
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)
            return

        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length) if length else None
        is_api = parsed.path.startswith("/api/")
        delay = state.delay_ms if is_api else 0
        if delay:
            time.sleep(delay / 1000.0)
        upstream = http.client.HTTPConnection("127.0.0.1", state.port, timeout=35)
        status = 502
        headers: list[tuple[str, str]] = []
        response_body = (
            b'{"ok":false,"error":{"code":"INTERNAL_ERROR","message":"ticket101 gateway outage"}}'
        )
        try:
            if is_api and state.force_status:
                status = state.force_status
                headers = [("Content-Type", "application/json; charset=utf-8")]
            else:
                forwarded = {
                    key: value
                    for key, value in self.headers.items()
                    if key.lower()
                    not in {"host", "connection", "proxy-connection", "accept-encoding"}
                }
                forwarded["Host"] = f"127.0.0.1:{state.port}"
                forwarded["Accept-Encoding"] = "identity"
                upstream.request(method, self.path, body=body, headers=forwarded)
                response = upstream.getresponse()
                status = response.status
                response_body = response.read()
                headers = [
                    (key, value)
                    for key, value in response.getheaders()
                    if key.lower()
                    not in {"transfer-encoding", "connection", "content-length", "keep-alive"}
                ]
        finally:
            upstream.close()
        state.record({"method": method, "path": self.path, "status": status, "api": is_api})
        try:
            self.send_response(status)
            has_length = False
            for key, value in headers:
                if key.lower() == "content-length":
                    has_length = True
                self.send_header(key, value)
            if not has_length:
                self.send_header("Content-Length", str(len(response_body)))
            self.send_header("Connection", "close")
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(response_body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        self.close_connection = True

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

    def __init__(self, state: GatewayState) -> None:
        self.state = state
        GatewayHandler.state = state
        super().__init__(("127.0.0.1", 0), GatewayHandler)


def find_chrome() -> str:
    for candidate in CHROME_CANDIDATES:
        if candidate and Path(candidate).is_file():
            return candidate
    raise RuntimeError("未找到 Chromium；可设置 TICKET_101_CHROME")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def start_app_service(
    runs: Path, dist: Path, log_path: Path
) -> tuple[subprocess.Popen[str], dict[str, Any]]:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("node 不在 PATH")
    env = os.environ.copy()
    env["T101_RUNS_DIR"] = str(runs)
    env["T101_ASSETS_DIR"] = str(dist)
    with log_path.open("wb") as log:
        proc = subprocess.Popen(
            [node, "--input-type=module", "-e", SERVICE_JS],
            cwd=str(WORKTREE),
            env=env,
            stdout=subprocess.PIPE,
            stderr=log,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert proc.stdout is not None
        line = proc.stdout.readline()
    if not line.startswith("TICKET101_SERVICE="):
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-1800:]
        raise RuntimeError(f"app-service 启动失败: {line!r}\n{tail}")
    return proc, json.loads(line[len("TICKET101_SERVICE=") :])


def gateway_request(port: int, path: str) -> dict[str, Any]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        raw = response.read()
        return {"status": response.status, "headers": response.getheaders(), "body": raw}
    finally:
        conn.close()


def start_gateway(
    upstream_port: int, log_path: Path
) -> tuple[Gateway, GatewayState, threading.Thread]:
    state = GatewayState(upstream_port, log_path)
    gateway = Gateway(state)
    thread = threading.Thread(
        target=gateway.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    return gateway, state, thread


def obtain_cookie(gateway_port: int, bootstrap_url: str) -> tuple[str, str]:
    parsed = urllib.parse.urlsplit(bootstrap_url)
    path = parsed.path + ("?" + parsed.query if parsed.query else "")
    result = gateway_request(int(parsed.port or 80), path)
    cookies = [value for key, value in result["headers"] if key.lower() == "set-cookie"]
    check(result["status"] == 303 and bool(cookies), f"bootstrap 经网关失败: {result['status']}")
    first = cookies[0].split(";", 1)[0]
    name, sep, value = first.partition("=")
    check(bool(sep and value), "bootstrap 未返回有效会话 Cookie")
    return name, value


def stop_process(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=4)


def ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def chrome_ws_url(profile: Path, proc: subprocess.Popen[bytes] | None) -> str:
    port_file = profile / "DevToolsActivePort"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + 20
    last: object = None
    while time.time() < deadline:
        if port_file.is_file():
            try:
                lines = port_file.read_text(encoding="utf-8", errors="replace").splitlines()
                port = int(lines[0].strip())
                with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=2) as response:
                    targets = json.loads(response.read().decode("utf-8"))
                pages = [
                    item
                    for item in targets
                    if item.get("type") == "page" and item.get("webSocketDebuggerUrl")
                ]
                if pages:
                    return str(pages[0]["webSocketDebuggerUrl"])
                last = targets
            except Exception as error:
                last = repr(error)
        time.sleep(0.12)
    state = f"{proc.pid}/{proc.poll()}" if proc is not None else "not-started"
    raise RuntimeError(f"Chrome DevTools 未就绪 last={last!r} proc={state}")


def stop_chrome(profile: Path, proc: subprocess.Popen[bytes] | None) -> None:
    if proc is not None and proc.poll() is None:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
    marker = ps_quote(str(profile))
    script = (
        f"$p={marker}; Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
        "Where-Object { $_.CommandLine -like ('*' + $p + '*') } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=15,
    )
    for _ in range(30):
        if not profile.exists():
            return
        try:
            shutil.rmtree(profile)
            return
        except OSError:
            time.sleep(0.15)


CDP_DRIVER = r"""
import fs from 'node:fs';
import path from 'node:path';
const [origin, cookieName, cookieValue, artifactsDir, runsJson] = process.argv.slice(2);
const R = JSON.parse(runsJson);
const [A,B,C,D,E,F]=["run-101-dossier","run-101-waiting","run-101-human","run-101-accepted","run-101-broken","run-101-no-evaluation"];
const ws = new WebSocket(process.env.T101_WS_URL);
await new Promise((resolve, reject) => { ws.onopen=resolve; ws.onerror=()=>reject(new Error('CDP websocket failed')); });
let seq=0; const pending=new Map(); const runtimeExceptions=[]; const consoleErrors=[];
ws.onmessage=(ev)=>{
  const m=JSON.parse(typeof ev.data==='string'?ev.data:Buffer.from(ev.data).toString('utf8'));
  if(m.id!==undefined){const p=pending.get(m.id);if(!p)return;pending.delete(m.id);m.error?p.reject(new Error(`${p.method}: ${m.error.message}`)):p.resolve(m.result);return;}
  if(m.method==='Runtime.exceptionThrown'){const d=m.params?.exceptionDetails;runtimeExceptions.push(d?.exception?.description??d?.text??JSON.stringify(d));}
  if(m.method==='Runtime.consoleAPICalled'&&m.params?.type==='error'){consoleErrors.push((m.params.args??[]).map(a=>a.value??a.description??'').join(' ').slice(0,500));}
};
const send=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject,method});ws.send(JSON.stringify({id,method,params}));});
const sleep=(ms)=>new Promise(r=>setTimeout(r,ms));
const PRE=`
const clean=s=>typeof s==='string'?s.replace(/\\s+/g,' ').trim():null;
const q=(s,r)=> (r??document).querySelector(s);
const qa=(s,r)=>Array.from((r??document).querySelectorAll(s));
const txt=(el)=>clean(el?.textContent);
const rect=(el)=>{if(!el)return null;const r=el.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height,left:r.left,right:r.right,top:r.top,bottom:r.bottom};};
`;
async function evaluate(body){
  const r=await send('Runtime.evaluate',{expression:`(()=>{${PRE}\n${body}\n})()`,returnByValue:true,awaitPromise:true,userGesture:true});
  if(r.exceptionDetails)throw new Error('evaluate failed: '+(r.exceptionDetails.exception?.description??r.exceptionDetails.text));
  return r.result.value;
}
async function waitFor(expr,timeout=15000,interval=50){
  const end=Date.now()+timeout;let last=null;
  while(Date.now()<end){try{if(await evaluate(`return !!(${expr})`))return true;}catch(e){last=e;}await sleep(interval);}
  throw new Error('waitFor timeout: '+expr+(last?' / '+last.message:''));
}
async function control(query){
  const r=await fetch(origin+'/__control?'+query);if(!r.ok)throw new Error('control failed '+r.status);return r.json();
}
let nav=0;
async function navigate(pathName,selector,timeout=15000){
  nav+=1;const sep=pathName.includes('?')?'&':'?';
  const url=origin+pathName+sep+'ticket101nav='+nav;
  await send('Page.navigate',{url});
  await waitFor(`!!document.querySelector(${JSON.stringify(selector)})`,timeout);
}
async function shot(name){
  const res=await send('Page.captureScreenshot',{format:'png',fromSurface:true,captureBeyondViewport:false});
  fs.writeFileSync(path.join(artifactsDir,name),Buffer.from(res.data,'base64'));return name;
}
async function point(selector,contains){
  const result=await evaluate(`const list=Array.from(document.querySelectorAll(${JSON.stringify(selector)})).filter(e=>!${JSON.stringify(contains??null)}||e.textContent.includes(${JSON.stringify(contains??'')}));const el=list[0];if(!el)return null;el.scrollIntoView({block:'center',inline:'center',behavior:'instant'});const r=el.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2};`);
  if(!result)throw new Error('click target not found: '+selector+' / '+contains);
  return result;
}
async function mouseClick(selector,contains){
  const pt=await point(selector,contains);await sleep(180);
  await send('Input.dispatchMouseEvent',{type:'mouseMoved',x:pt.x,y:pt.y});
  await send('Input.dispatchMouseEvent',{type:'mousePressed',x:pt.x,y:pt.y,button:'left',buttons:1,clickCount:1});
  await send('Input.dispatchMouseEvent',{type:'mouseReleased',x:pt.x,y:pt.y,button:'left',buttons:0,clickCount:1});
  await sleep(220);
}
async function clickTheme(label){
  await mouseClick('.run-theme__option',label);await sleep(350);
  const wanted=label==='深色'?'dark':'light';
  await waitFor(`document.documentElement.dataset.theme===${JSON.stringify(wanted)}&&document.querySelector('.run-theme__option[aria-pressed="true"]')?.textContent?.includes(${JSON.stringify(label)})`,3000);
  await evaluate(`window.scrollTo({top:0,behavior:'instant'});return true;`);await sleep(100);
}
async function metrics(width,height,mobile=false){
  await send('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile,screenWidth:width,screenHeight:height});
  await sleep(180);
}
const SNAP=`
const root=document.documentElement;
const page=q('.ev-page');
const status=q('.ev-status');
const decision=q('.ev-decision');
const retro=q('.ev-retro');
const mainPaper=q('.ev-record .ev-paper:not(.ev-paper--nested)');
const target=q('.ev-record[data-ok]');
const safeInfo=(el)=>({text:txt(el),rect:rect(el),overflowX:el?getComputedStyle(el).overflowX:null,clientWidth:el?.clientWidth??null,scrollWidth:el?.scrollWidth??null});
const facts=(scope)=>Object.fromEntries(qa('dl.ev-facts > div',scope).map(d=>[txt(q('dt',d)),txt(q('dd',d))]));
const reviews=qa('.ev-review').map(el=>({
  aria:el.getAttribute('aria-label'),index:txt(q('.ev-review__index',el)),code:txt(q('.ev-review__code',el)),counts:txt(q('.ev-review__counts',el)),
  findings:qa('.ev-finding',el).map(f=>({claim:txt(q('.ev-finding__claim',f)),severity:txt(q('.ev-finding__severity',f)),tags:txt(q('.ev-finding__tags',f)),missing:txt(q('.ev-missing-material',f)),body:txt(q('.ev-finding__body',f))})),
  problems:qa('.ev-problem',el).map(p=>({kind:p.dataset.kind??null,role:p.getAttribute('role'),text:txt(p)})),text:txt(el),rect:rect(el),
}));
const humanCards=qa('.ev-human').map(el=>({aria:el.getAttribute('aria-label'),badge:txt(q(':scope > header .ev-badge',el)),text:txt(el),facts:facts(el),waivers:qa('.ev-waiver',el).map(txt)}));
const acceptances=qa('.ev-acceptance').map(el=>({aria:el.getAttribute('aria-label'),valid:el.dataset.valid,text:txt(el),badge:txt(q(':scope > header .ev-badge',el)),kind:txt(q('.ev-acceptance__kind strong',el)),blockers:qa('.ev-blockers li',el).map(txt),facts:facts(el),waivers:qa('.ev-waiver',el).map(txt)}));
const links=page?qa('a',page).map(a=>({text:txt(a),href:a.getAttribute('href'),cls:a.className})):[];
return {
  path:location.pathname,search:location.search,historyLength:history.length,title:document.title,
  theme:{resolved:root.dataset.theme??null,preference:root.dataset.themePreference??null,htmlBg:getComputedStyle(root).backgroundColor,bodyBg:getComputedStyle(document.body).backgroundColor,
    pageColor:page?getComputedStyle(page).color:null,pageBg:page?getComputedStyle(page).backgroundColor:null,statusBg:status?getComputedStyle(status).backgroundColor:null,cardBg:q('.ev-review')?getComputedStyle(q('.ev-review')).backgroundColor:null,paperBg:mainPaper?getComputedStyle(mainPaper).backgroundColor:null},
  tabs:qa('.run-subnav__tab').map(b=>({id:b.dataset.moduleId,text:txt(b),active:b.dataset.active,current:b.getAttribute('aria-current')})),
  themeOptions:qa('.run-theme__option').map(b=>({text:txt(b),pressed:b.getAttribute('aria-pressed')})),
  hasPage:!!page,hasFatal:!!q('.ev-fatal'),fatalText:txt(q('.ev-fatal')),hasLoading:!!q('.ev-loading'),loadingText:txt(q('.ev-loading')),
  status:status?{tone:status.dataset.tone,label:txt(q('.ev-status__label',status)),headline:txt(q('h2',status)),lead:txt(q('p',status)),raw:txt(q('.ev-status__raw code',status)),rect:rect(status)}:null,
  rounds:{present:!!q('.ev-rounds'),links:qa('.ev-round').map(a=>({id:txt(q('strong',a)),href:a.getAttribute('href'),current:a.getAttribute('aria-current'),selected:a.parentElement?.dataset.selected??null,text:txt(a)})),problem:txt(q('.ev-rounds__problem'))},
  archive:{present:!!q('.ev-archive-note'),current:q('.ev-archive-note')?.dataset.current??null,text:txt(q('.ev-archive-note'))},
  attention:q('.ev-attention')?{tone:q('.ev-attention').dataset.tone,title:txt(q('.ev-attention h2')),text:txt(q('.ev-attention'))}:null,
  budget:q('.ev-budget')?{numbers:qa('.ev-budget__numbers > div').map(d=>({label:txt(q('span',d)),value:txt(q('strong',d)),small:txt(q('small',d))})),adjust:txt(q('.ev-budget__adjust')),note:txt(q('.ev-budget p'))}:null,
  chapterIds:qa('.ev-chapter').map(s=>s.id),rail:txt(q('.ev-rail')),footer:txt(q('.ev-footer')),
  reviews,
  decision:decision?{tone:decision.dataset.tone,text:txt(decision),verdict:txt(q('.ev-decision__verdict strong',decision)),rule:txt(q('.ev-decision__rule',decision)),reasons:txt(q('.ev-reasons',decision)),facts:facts(decision)}:null,
  retro:retro?{text:txt(retro),facts:facts(retro),rows:qa('.ev-retro__list > li',retro).map(li=>({conflict:li.dataset.conflict??null,text:txt(li),sources:qa('.ev-source-tags code',li).map(txt),warning:txt(q('.ev-warning',li))})),fresh:qa('.ev-new-list li',retro).map(txt)}:null,
  humanCards,acceptances,humanEmpty:txt(q('.ev-card.ev-empty-card')),emptyCards:qa('.ev-card.ev-empty-card').map(txt),
  reportBadges:qa('.ev-record .ev-badge').map(txt),warnings:qa('.ev-page .ev-warning').map(txt),
  target:target?{dataOk:target.dataset.ok,badge:txt(q('.ev-record__head .ev-badge',target)),path:txt(q('.ev-record__path',target)),text:txt(q('.ev-target__text',target)),body:txt(target)}:null,
  paper:mainPaper?{text:mainPaper.textContent,htmlTags:qa('script,img,iframe,a',mainPaper).map(e=>e.tagName),strongs:qa('strong',mainPaper).map(txt),tables:qa('table',mainPaper).length,blockquote:qa('blockquote',mainPaper).length,rect:rect(mainPaper)}:null,
  notice:q('.ev-notices')?txt(q('.ev-notices')):null,
  noRound:txt(q('.ev-no-round')),missingAlert:q('.ev-no-round[role=alert]')?txt(q('.ev-no-round[role=alert]')):null,missingLinks:qa('.ev-no-round a').map(a=>({text:txt(a),href:a.getAttribute('href')})),
  gaps:qa('.ev-gap').map(txt),
  writeControls:page?qa('button,input,select,textarea,form,[contenteditable="true"],[role="button"]',page).map(e=>e.tagName):[],
  scriptLinks:links.filter(l=>typeof l.href==='string'&&/^(javascript|data|vbscript):/i.test(l.href.trim())),externalLinks:links.filter(l=>typeof l.href==='string'&&!l.href.startsWith('#')&&!l.href.startsWith('/')&&!l.href.startsWith('?')),
  links,
  doc:{innerWidth,innerHeight,clientWidth:root.clientWidth,scrollWidth:root.scrollWidth,bodyScrollWidth:document.body.scrollWidth,scrollHeight:root.scrollHeight,scrollX,scrollY},
  overflow:page?qa('*',page).filter(el=>{const r=el.getBoundingClientRect(),cs=getComputedStyle(el);return cs.display!=='none'&&cs.visibility!=='hidden'&&r.width>0&&(r.right>innerWidth+1||r.left<-1);}).slice(0,20).map(el=>({tag:el.tagName,cls:typeof el.className==='string'?el.className:null,rect:rect(el)})):[],
  grids:{status:rect(q('.ev-status')),hero:rect(q('.ev-hero')),reviews:rect(q('.ev-reviews')),reviewScroll:safeInfo(q('.ev-reviews')),heroDisplay:q('.ev-hero')?getComputedStyle(q('.ev-hero')).gridTemplateColumns:null,roundsDisplay:q('.ev-rounds')?getComputedStyle(q('.ev-rounds')).gridTemplateColumns:null,workspaceDisplay:q('.ev-workspace')?getComputedStyle(q('.ev-workspace')).gridTemplateColumns:null,railDisplay:q('.ev-rail')?getComputedStyle(q('.ev-rail')).display:null},
  xss:(window.__ev101Xss===undefined?null:window.__ev101Xss),
  activeElement:document.activeElement?.tagName??null,
};
`;
async function snap(){return evaluate(SNAP);}
const result={screenshots:[],runtimeExceptions,consoleErrors,scenarios:{}};
try{
  await send('Page.enable');await send('Runtime.enable');await send('Network.enable');await send('Network.setCacheDisabled',{cacheDisabled:true});
  await metrics(1280,1000,false);
  const ck=await send('Network.setCookie',{name:cookieName,value:cookieValue,url:origin,path:'/'});
  if(!ck.success)throw new Error('Network.setCookie failed');

  // 既有运行概览 → 真实鼠标进入评价模块；延迟来自网关，后方服务仍是真实的。
  await control('reset_hits=1&delay_ms=1800&force_status=0');
  await navigate('/runs/'+A,'.ov-page .ov-hero');
  result.scenarios.overviewInitial=await evaluate(`return {hasOverview:!!q('.ov-page'),hero:txt(q('.ov-hero')),evalCard:txt(q('.ov-evaluation')),tabs:qa('.run-subnav__tab').map(b=>({id:b.dataset.moduleId,text:txt(b),active:b.dataset.active}))};`);
  await mouseClick('.run-subnav__tab','评价档案');
  await waitFor(`!!document.querySelector('.ev-loading')`,6000);
  result.scenarios.loading=await snap();
  const tObserved=Date.now();
  await control('delay_ms=0&force_status=0');
  await waitFor(`!!document.querySelector('.ev-page[aria-label="评价档案"] .ev-status')`,12000,80);
  result.loadingResolvedMs=Date.now()-tObserved;
  await sleep(350);
  await clickTheme('浅色');
  result.scenarios.aCurrentLight=await snap();
  result.screenshots.push(await shot('101-current-light-1280.png'));

  // 真实鼠标切换历史轮次；URL pushState、当前状态不变、历史原文不同。
  const beforeHist=await evaluate(`return history.length;`);
  await mouseClick('.ev-round','eval-0001');
  await waitFor(`location.search.includes('evaluationId=eval-0001')&&!!document.querySelector('.ev-archive-note:not([data-current])')`);
  await sleep(200);
  result.scenarios.aHistorical=await snap();
  result.histBeforeLength=beforeHist;
  result.histAfterLength=await evaluate(`return history.length;`);
  result.screenshots.push(await shot('101-history-light-1280.png'));
  // 浏览器后退必须恢复当前轮次，不重新读取或改写状态。
  await evaluate(`history.back();return true;`);
  await waitFor(`!!document.querySelector('.ev-archive-note[data-current="true"]')`);
  await sleep(250);
  result.scenarios.afterBack=await snap();

  // 找不到指定评价时明确报错且给出返回已有轮次的链接。
  await navigate('/runs/'+A+'?tab=evaluation&evaluationId=eval-9999','.ev-no-round[role=alert]');
  result.scenarios.missingRound=await snap();
  await mouseClick('.ev-no-round a','eval-0002');
  await waitFor(`location.search.includes('evaluationId=eval-0002')&&!!document.querySelector('.ev-status')&&!document.querySelector('.ev-no-round')`);
  await sleep(200);
  result.scenarios.returnedFromMissing=await snap();
  await navigate('/runs/'+A+'?tab=evaluation&evaluationId=eval-0002&round=2.5','.ev-rounds__problem');
  result.scenarios.invalidRound=await snap();

  // 深浅主题由真实按钮切换，记录计算样式。
  await navigate('/runs/'+A+'?tab=evaluation','.ev-status');
  await clickTheme('浅色');
  result.scenarios.aLight=await snap();
  await clickTheme('深色');
  await waitFor(`document.documentElement.dataset.theme==='dark'`);
  result.scenarios.aDark=await snap();
  result.screenshots.push(await shot('101-current-dark-1280.png'));
  await clickTheme('浅色');

  // 关键窄屏：真实移动 viewport，查文档不产生横向溢出、三席可横向滚动查看。
  await metrics(390,844,true);
  await control('delay_ms=0&force_status=0');
  await navigate('/runs/'+A+'?tab=evaluation','.ev-status');
  await clickTheme('浅色');
  result.scenarios.aNarrow=await snap();
  result.screenshots.push(await shot('101-current-light-390.png'));
  await metrics(1280,1000,false);
  await navigate('/runs/'+A+'?tab=evaluation','.ev-status');

  // B：等待人工，质量型原因。
  await navigate('/runs/'+B+'?tab=evaluation','.ev-status');
  await sleep(250);
  await clickTheme('浅色');
  result.scenarios.bWaiting=await snap();
  result.screenshots.push(await shot('101-waiting-light-1280.png'));
  await clickTheme('深色');
  result.scenarios.bWaitingDark=await snap();
  await clickTheme('浅色');

  // C：人工豁免接受、四类人工决定、自动结论不被覆盖。
  await navigate('/runs/'+C+'?tab=evaluation','.ev-status');
  await sleep(250);
  await clickTheme('浅色');
  result.scenarios.cHuman=await snap();
  result.screenshots.push(await shot('101-human-light-1280.png'));

  // D：人工接受（无豁免）。
  await navigate('/runs/'+D+'?tab=evaluation','.ev-status');
  await sleep(200);
  result.scenarios.dHumanAccept=await snap();

  // E：坏/缺文件、未知枚举、哈希不符、模板版本错配、不可读记录。
  await navigate('/runs/'+E+'?tab=evaluation','.ev-status');
  await sleep(250);
  await clickTheme('浅色');
  result.scenarios.eDegraded=await snap();
  result.screenshots.push(await shot('101-degraded-light-1280.png'));
  result.scenarios.xssAfterDegraded=await evaluate(`return window.__ev101Xss===undefined?null:window.__ev101Xss;`);

  // F：缺整个 state.evaluation；概览仍可用，评价只自己降级，切回概览正常。
  await navigate('/runs/'+F,'.ov-page .ov-hero');
  result.scenarios.fOverview=await evaluate(`return {hasOverview:!!q('.ov-page'),hero:txt(q('.ov-hero')),tabs:qa('.run-subnav__tab').map(b=>({id:b.dataset.moduleId,text:txt(b),active:b.dataset.active}))};`);
  await mouseClick('.run-subnav__tab','评价档案');
  await waitFor(`!!document.querySelector('.ev-page[aria-label="评价档案"] .ev-status')`);
  await sleep(250);
  result.scenarios.fEvaluation=await snap();
  result.screenshots.push(await shot('101-no-state.png'));
  await mouseClick('.run-subnav__tab','运行概览');
  await waitFor(`!!document.querySelector('.ov-page .ov-hero')`);
  result.scenarios.fOverviewAgain=await evaluate(`return {hasOverview:!!q('.ov-page'),hero:txt(q('.ov-hero')),tabs:qa('.run-subnav__tab').map(b=>({id:b.dataset.moduleId,text:txt(b),active:b.dataset.active}))};`);

  // 真实 API 503：评价页不能伪装有依据，也不允许未捕获异常拖垮页面。
  await control('force_status=503&delay_ms=0');
  await navigate('/runs/'+A+'?tab=evaluation','.ev-page');
  await waitFor(`!!document.querySelector('.ev-status')||!!document.querySelector('.ev-fatal')`);
  await sleep(350);
  result.scenarios.outage=await snap();
  result.screenshots.push(await shot('101-outage-503.png'));
  await control('force_status=0&delay_ms=0');
  result.runtimeExceptions=runtimeExceptions;result.consoleErrors=consoleErrors.slice(0,30);
  process.stdout.write('TICKET101_RESULT='+JSON.stringify(result)+'\n');
}catch(error){
  process.stdout.write('TICKET101_RESULT='+JSON.stringify({...result,runtimeExceptions,consoleErrors,harnessError:String(error?.stack??error)})+'\n');
  process.exitCode=1;
}finally{
  try{ws.close();}catch{}
  setTimeout(()=>process.exit(process.exitCode??0),100);
}
"""


def run_gate(
    command: list[str],
    cwd: Path,
    log_path: Path,
    timeout: int = 300,
    extra_env: dict[str, str] | None = None,
) -> None:
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    started = time.time()
    resolved = list(command)
    if not os.path.isabs(resolved[0]):
        found = (
            shutil.which(resolved[0])
            or shutil.which(resolved[0] + ".cmd")
            or shutil.which(resolved[0] + ".exe")
        )
        if found:
            resolved[0] = found
    proc = subprocess.run(
        resolved,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    log_path.write_text(
        f"$ {' '.join(command)}\ncwd={cwd}\n\n{proc.stdout}\n[exit code: {proc.returncode}] ({time.time() - started:.1f}s)\n",
        encoding="utf-8",
    )
    tail = "\n".join(proc.stdout.splitlines()[-8:])
    print(f"[gate] {' '.join(command)} -> exit {proc.returncode} ({time.time() - started:.1f}s)")
    if proc.returncode != 0:
        print(tail)
    check(
        proc.returncode == 0,
        f"门禁失败 exit={proc.returncode}: {' '.join(command)}；详见 {log_path}",
    )


def run_gates(evidence_dir: Path, quick: bool) -> None:
    logs = evidence_dir / "gates"
    logs.mkdir(exist_ok=True)
    # UI build is always real: browser checks must never run against a stale bundle.
    run_gate(
        ["npm", "--prefix", "src/ui", "run", "build"], ROOT, logs / "ui-build.log", timeout=180
    )
    if quick:
        print("[gates] --quick：跳过 UI/desktop/Python 全量回归门禁；真实浏览器验收保留")
        return
    run_gate(["npm", "--prefix", "src/ui", "run", "test"], ROOT, logs / "ui-test.log", timeout=300)
    run_gate(["npx", "tsc", "--noEmit"], UI, logs / "ui-typecheck.log", timeout=180)
    run_gate(
        ["npm", "--prefix", "src/desktop", "run", "build"],
        ROOT,
        logs / "desktop-build.log",
        timeout=240,
    )
    run_gate(
        ["npm", "--prefix", "src/desktop", "run", "test"],
        ROOT,
        logs / "desktop-test.log",
        timeout=300,
    )
    run_gate(
        ["npm", "--prefix", "src/desktop", "run", "typecheck"],
        ROOT,
        logs / "desktop-typecheck.log",
        timeout=180,
    )
    uv = shutil.which("uv")
    if uv:
        prefix = [uv, "run"]
    else:
        prefix = [sys.executable, "-m"]
    run_gate(prefix + ["ruff", "check", "."], ROOT, logs / "py-ruff.log", timeout=180)
    run_gate(prefix + ["mypy", "src/se"], ROOT, logs / "py-mypy.log", timeout=240)
    run_gate(prefix + ["pytest", "-q"], ROOT, logs / "py-pytest.log", timeout=600)


def launch_browser(chrome: str, node: str, profile: Path, evidence_dir: Path) -> str:
    launcher = evidence_dir / "launch_browser.mjs"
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
    env = os.environ.copy()
    env.pop("ELECTRON_RUN_AS_NODE", None)
    launched = subprocess.run(
        [node, str(launcher), chrome, str(profile)],
        cwd=str(evidence_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    if launched.returncode != 0 or '"pid"' not in (launched.stdout or ""):
        raise RuntimeError(
            f"Chromium 启动失败 rc={launched.returncode} out={launched.stdout!r} err={launched.stderr!r}"
        )
    return chrome_ws_url(profile, None)


def run_browser(
    origin: str, cookie_name: str, cookie_value: str, evidence_dir: Path, runs: dict[str, Any]
) -> dict[str, Any]:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("node 不在 PATH")
    chrome = find_chrome()
    profile = Path(tempfile.mkdtemp(prefix="t101-chrome-profile-"))
    driver = evidence_dir / "cdp_driver.mjs"
    driver.write_text(CDP_DRIVER, encoding="utf-8")
    ws_url = ""
    result: dict[str, Any] | None = None
    try:
        ws_url = launch_browser(chrome, node, profile, evidence_dir)
        env = os.environ.copy()
        env["T101_WS_URL"] = ws_url
        proc = subprocess.run(
            [
                node,
                str(driver),
                origin,
                cookie_name,
                cookie_value,
                str(evidence_dir),
                json.dumps(runs, ensure_ascii=False),
            ],
            cwd=str(evidence_dir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        (evidence_dir / "browser-stdout.log").write_text(proc.stdout, encoding="utf-8")
        (evidence_dir / "browser-stderr.log").write_text(proc.stderr, encoding="utf-8")
        line = next(
            (item for item in proc.stdout.splitlines() if item.startswith("TICKET101_RESULT=")),
            None,
        )
        if line is None:
            raise RuntimeError(f"CDP 驱动无结果 rc={proc.returncode}; stderr={proc.stderr[-1500:]}")
        result = json.loads(line[len("TICKET101_RESULT=") :])
        (evidence_dir / "browser-observations.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if proc.returncode != 0 or result.get("harnessError"):
            raise RuntimeError(f"CDP 驱动失败 rc={proc.returncode}: {result.get('harnessError')}")
        return result
    finally:
        stop_chrome(profile, None)


def scenario(result: dict[str, Any], name: str) -> dict[str, Any]:
    value = result.get("scenarios", {}).get(name)
    check(isinstance(value, dict), f"浏览器缺少场景 {name}")
    return value  # type: ignore[return-value]


def has_text(value: object, needle: str) -> bool:
    return isinstance(value, str) and needle in value


def verify_observations(
    result: dict[str, Any],
    gateway_hits: list[dict[str, Any]],
    runs: dict[str, Any],
    runs_dir: Path,
    before: dict[str, str],
) -> None:
    print("[verify] 独立断言浏览器观察、真实 HTTP 与文件不变性")
    check(
        not result.get("runtimeExceptions"),
        f"页面出现未捕获异常: {result.get('runtimeExceptions')}",
    )
    # Expected console.error may legitimately record 503 while testing outage; record but do not fail on it.
    print(
        f"[verify] console error entries observed={len(result.get('consoleErrors', []))} (仅记录)"
    )

    ov = scenario(result, "overviewInitial")
    check(ov["hasOverview"], "运行默认入口不再是既有概览")
    tabs = {t["id"]: t for t in ov["tabs"]}
    check(
        "run-overview" in tabs and "evaluation" in tabs, f"运行内导航缺少旧概览或新评价档案: {tabs}"
    )
    check(tabs["run-overview"]["active"] == "true", "初始默认页应仍是运行概览")
    check(
        has_text(ov["evalCard"], "是否启用评价") or has_text(ov["evalCard"], "已启用评价"),
        "既有概览的评价卡未保留",
    )

    loading = scenario(result, "loading")
    check(
        loading["hasLoading"] and has_text(loading["loadingText"], "正在翻阅评价档案"),
        "经真实导航进入评价时未观察到诚实的加载态",
    )
    check(loading["status"] is None and not loading["hasFatal"], "加载中不应预渲染状态结论或崩溃")
    check(result.get("loadingResolvedMs", 99999) < 10000, "延迟解除后真实台账未在合理时间打开")

    a = scenario(result, "aCurrentLight")
    check(a["hasPage"] and not a["hasFatal"], "当前轮评价页未打开")
    check(
        {t["id"]: t for t in a["tabs"]}.get("evaluation", {}).get("active") == "true",
        "评价档案导航未标记为当前",
    )
    check(
        a["theme"]["resolved"] == "light" and a["theme"]["preference"] == "light",
        "浅色主题按钮未应用 light",
    )
    check(
        a["status"]["tone"] == "ok"
        and a["status"]["label"] == "已接受"
        and a["status"]["headline"] == "已接受 · 接受依据有效",
        f"当前接受状态错误: {a['status']}",
    )
    check(
        a["archive"]["current"] == "true" and has_text(a["archive"]["text"], "当前指针指向本轮"),
        "当前轮未明确标为当前",
    )
    check(
        a["budget"]["numbers"]
        == [
            {"label": "已用", "value": "2", "small": "used"},
            {"label": "有效上限", "value": "2", "small": "base 2 + extra 0"},
            {"label": "记录余量", "value": "0", "small": "remaining"},
        ],
        f"预算读数不是冻结计划 2/2/0: {a['budget']}",
    )
    check(
        [x["id"] for x in a["rounds"]["links"]] == ["eval-0001", "eval-0002"],
        f"轮次轨道未列出历史与当前两轮: {a['rounds']}",
    )
    check(
        a["rounds"]["links"][1]["current"] == "true"
        and a["rounds"]["links"][1]["selected"] == "true",
        "当前轮轨道未标记 aria-current/selected",
    )
    check(
        a["chapterIds"] == ["ev-glance", "ev-review", "ev-decision", "ev-human", "ev-records"],
        f"档案五章缺失或顺序错误: {a['chapterIds']}",
    )
    check(
        [r["aria"] for r in a["reviews"]]
        == ["评审席位：需求与范围", "评审席位：技术可行性与风险", "评审席位：交付与验证"],
        "三席未按需求/可行性/交付固定排序",
    )
    req = a["reviews"][0]
    check(
        req["index"] == "01"
        and req["code"] == "requirement / REVIEW"
        and has_text(req["counts"], "1 条阻断项")
        and has_text(req["counts"], "1 条建议项"),
        f"需求席投影错误: {req}",
    )
    req_text = req["text"] or ""
    for needle in [
        "历史需求阻断已关闭：回滚步骤已补齐",
        "已解决",
        "补齐可执行回滚步骤",
        "G-ROLLBACK-01",
        "回滚可复现",
        "生产演练原始日志",
        "建议：保留更详细的回滚时序日志",
        "未提供问题陈述" if False else "记录每步时间戳",
    ]:
        check(needle in req_text, f"需求席缺少冻结评审证据「{needle}」")
    check(
        a["reviews"][1]["code"] == "feasibility / REVIEW"
        and has_text(a["reviews"][1]["text"], "技术建议：在发布前跑一次故障注入")
        and has_text(a["reviews"][1]["text"], "故障注入环境快照"),
        "可行性席的评审/缺失材料未展示",
    )
    check(
        a["reviews"][2]["code"] == "delivery / REVIEW"
        and has_text(a["reviews"][2]["text"], "部分完成")
        and has_text(a["reviews"][2]["text"], "交付建议：补充可追溯的演练结论"),
        "交付席的部分完成状态或建议缺失",
    )
    dec = a["decision"]
    check(
        dec["tone"] == "ok"
        and dec["verdict"] == "通过"
        and dec["facts"].get("下一动作") == "可进入接受",
        f"自动规则结论投影错误: {dec}",
    )
    for needle in [
        "规则 rule-all-blocking-closed-101",
        "来自：无打开阻断项",
        "evaldec-0002",
        "policy-v2",
        "all_blocking_resolved",
        "advisory_recorded",
    ]:
        # rule id is in heading; actual text contains both rule id and reasons
        check(needle in dec["text"], f"自动决定卡缺少「{needle}」: {dec['text']}")
    retro = a["retro"]
    check(retro is not None and len(retro["rows"]) >= 3, f"复盘行缺失: {retro}")
    conflict_rows = [row for row in retro["rows"] if row["conflict"] is not None]
    check(
        len(conflict_rows) == 1 and has_text(conflict_rows[0]["warning"], "不一致"),
        f"复盘未保留不同来源冲突: {retro['rows']}",
    )
    check(
        any(
            "eval-0001/delivery/F03" in row["text"]
            and len(row["sources"]) == 3
            and all(
                s in row["sources"]
                for s in [
                    "decision.prior_finding_results",
                    "reviews.requirement.prior_finding_reviews",
                    "reviews.delivery.prior_finding_reviews",
                ]
            )
            for row in conflict_rows
        ),
        "冲突行未同时保留规则、需求席与交付席三处原始来源",
    )
    retro_text = retro["text"]
    for needle in [
        "已解决",
        "仍未解决",
        "撤回",
        "规则汇总：需求旧阻断已关闭。",
        "规则汇总：交付旧建议已撤回。",
        "规则汇总：交付旧项仍未关闭。",
    ]:
        check(needle in retro_text, f"复盘缺少状态/来源证据「{needle}」: {retro_text[:500]}")
    check(
        any("eval-0002/feasibility/F01" in x for x in retro["fresh"])
        and any("eval-0002/requirement/F09" in x for x in retro["fresh"]),
        "本轮新增问题列表未区分旧问题编号",
    )
    check(has_text(a["humanEmpty"], "尚无人工决定记录"), "没有人工记录时未保留空卡片说明")
    check(
        len(a["acceptances"]) == 1
        and a["acceptances"][0]["valid"] == "true"
        and a["acceptances"][0]["kind"] == "自动接受",
        f"自动接受卡不正确: {a['acceptances']}",
    )
    acc_text = a["acceptances"][0]["text"]
    for needle in [
        "有效 · 当前可消费",
        "acceptance-0002",
        "evaldec-0002",
        "eval-0002",
        runs["A"]["rev2"],
        runs["A"]["h2"],
        "结构、冻结方案哈希、最新修订与当前状态指针全部一致。",
    ]:
        check(needle in acc_text, f"有效接受依据缺少「{needle}」")
    check(
        a["notice"]
        and "eval-0002" in a["notice"]
        and "human-decisions" in a["notice"]
        and "文件不存在" in a["notice"],
        f"A 的缺省人工目录应在读取边界中诚实记录，不能伪造成空文件: {a['notice']}",
    )
    tgt = a["target"]
    check(
        tgt
        and tgt["dataOk"] == "true"
        and tgt["badge"] == "哈希吻合"
        and tgt["path"] == "targets/proposal-0001-r2.md",
        f"当前冻结原文未核对: {tgt}",
    )
    check(
        " ".join(runs["A"]["target2"].split()) in " ".join((tgt["text"] or "").split()),
        "当前冻结原文未原样展示（忽略纯文本渲染折叠的空白）",
    )
    check(
        a["reportBadges"].count("模板版本待核对") == 0
        and a["reportBadges"].count("模板版本一致") == 1,
        f"当前报告模板徽章错误: {a['reportBadges']}",
    )
    paper = a["paper"]
    check(
        paper is not None and paper["htmlTags"] == [] and a["xss"] is None,
        f"恶意 HTML 被解释或执行: tags={paper and paper['htmlTags']} flag={a['xss']}",
    )
    for needle in [
        "<script>window.__ev101Xss",
        "<img src=x onerror=",
        '<a href="javascript:alert(1)">伪造链接</a>',
        "<iframe srcdoc=",
    ]:
        check(needle in paper["text"], f"恶意原文未作为文字保留「{needle}」")
    check(
        "回滚演练" in paper["strongs"]
        and "rollback-check" in paper["text"]
        and paper["tables"] == 1
        and paper["blockquote"] == 1,
        "受控 Markdown（粗体/行内代码/表格/引用）未安全渲染",
    )
    check(
        a["writeControls"] == [] and a["scriptLinks"] == [] and a["externalLinks"] == [],
        f"评价页存在写入控件或危险链接: controls={a['writeControls']} scripts={a['scriptLinks']} ext={a['externalLinks']}",
    )
    check(
        all(
            link["href"].startswith("#")
            or link["href"].startswith("/runs/")
            or link["href"].startswith("?")
            for link in a["links"]
            if isinstance(link["href"], str)
        ),
        "评价页存在越界链接",
    )
    check(
        has_text(a["footer"], "只读投影") and has_text(a["footer"], "没有写入入口"),
        "只读边界未明示",
    )
    for forbidden in ["共识百分比", "支持率", "综合评分", "chain-of-thought", "思维链"]:
        check(
            forbidden not in json.dumps(a, ensure_ascii=False),
            f"页面出现了禁止的评分/共识/隐藏推理展示「{forbidden}」",
        )

    hist = scenario(result, "aHistorical")
    check(
        hist["hasPage"]
        and hist["status"]["tone"] == "ok"
        and hist["status"]["label"] == "已接受"
        and has_text(hist["status"]["headline"], "接受依据有效"),
        "查看历史轮次时当前状态被改写",
    )
    check(
        hist["archive"]["current"] is None
        and has_text(hist["archive"]["text"], "正在阅读历史轮次")
        and has_text(hist["archive"]["text"], "当前为 eval-0002")
        and has_text(hist["archive"]["text"], "历史档案不覆盖正在生效的状态"),
        f"历史轮次缺明确隔离说明: {hist['archive']}",
    )
    check(
        "evaluationId=eval-0001" in hist["search"]
        and hist["rounds"]["links"][0]["current"] == "true",
        "历史轮次未写入可复现 URL 或未选中 eval-0001",
    )
    check(
        result.get("histAfterLength", 0) > result.get("histBeforeLength", 0),
        "点击旧轮次未产生 history pushState",
    )
    check(
        hist["target"]["dataOk"] == "true"
        and hist["target"]["path"] == "targets/proposal-0001-r1.md"
        and "HIST-ORIGINAL-101" in hist["target"]["text"]
        and "CURRENT-ORIGINAL-101" not in hist["target"]["text"],
        "历史冻结方案被当前文件覆盖",
    )
    hist_all = json.dumps(hist, ensure_ascii=False)
    for needle in [
        "历史需求意见：回滚步骤尚未写全",
        "历史交付意见：演练记录缺失",
        "历史技术建议：补充故障注入说明",
        "rule-historical-101",
        "历史轮次报告 UNIQUE-HIST-REPORT-101",
        "evaldec-0001",
        "尚未写全",
    ]:
        check(needle in hist_all, f"历史轮次记录未独立加载「{needle}」")
    for current_only in [
        "policy-v2",
        "rule-all-blocking-closed-101",
        "eval-0002/requirement/F09",
        "CURRENT-ORIGINAL-101",
    ]:
        check(current_only not in hist_all, f"历史轮次混入了当前轮内容「{current_only}」")
    check(
        "模板版本待核对" in hist["reportBadges"]
        and any("报告头版本与运行冻结版本不一致" in warning for warning in hist["warnings"]),
        "历史报告模板版本不一致未如实标示",
    )
    check(
        hist["budget"]["numbers"][0]["value"] == "2"
        and hist["budget"]["numbers"][1]["value"] == "1"
        and hist["budget"]["numbers"][1]["small"] == "base 1 + extra 0"
        and hist["budget"]["numbers"][2]["value"] == "0",
        "历史轮次未同时投影当前记录用量与历史冻结计划上限",
    )
    check(
        len(hist["acceptances"]) == 1
        and hist["acceptances"][0]["aria"] == "接受记录 acceptance-0002"
        and hist["acceptances"][0]["valid"] == "true"
        and hist["acceptances"][0]["badge"] == "有效 · 当前可消费",
        "历史阅读改写了独立的当前全局接受记录",
    )
    check(
        "acceptance-0002" in hist["acceptances"][0]["text"]
        and "eval-0002" in hist["acceptances"][0]["text"]
        and hist["acceptances"][0]["kind"] == "自动接受",
        "历史页接受了不属于它的当前接受依据",
    )
    for forbidden in ["综合评价分", "支持率", "共识百分比"]:
        check(forbidden not in hist_all, "历史轮次出现禁止评分内容")

    back = scenario(result, "afterBack")
    check(
        "evaluationId=eval-0002" not in back["search"]
        and back["search"].endswith("tab=evaluation")
        and back["archive"]["current"] == "true"
        and back["target"]["path"] == "targets/proposal-0001-r2.md"
        and "CURRENT-ORIGINAL-101" in back["target"]["text"],
        "浏览器后退未通过 popstate 恢复当前轮次",
    )
    check(
        back["acceptances"][0]["valid"] == "true"
        and back["acceptances"][0]["aria"] == "接受记录 acceptance-0002",
        "后退回当前轮次后有效接受依据未恢复",
    )
    miss = scenario(result, "missingRound")
    check(
        miss["missingAlert"] is not None
        and "这份档案不在这轮里" in miss["missingAlert"]
        and "eval-9999" in miss["missingAlert"],
        f"找不到评价时未明确解释: {miss['noRound']}",
    )
    check(
        miss["status"]["label"] == "已接受"
        and miss["decision"] is None
        and miss["acceptances"] == []
        and miss["target"] is None
        and miss["paper"] is None,
        "找不到指定轮次仍陈列了另一轮的决定、目标或报告，或篡改状态",
    )
    check(
        len(miss["missingLinks"]) == 2
        and all(a["href"].startswith("/runs/" + A + "?") for a in miss["missingLinks"]),
        f"找不到轮次时未给返回已有轮次的链接: {miss['missingLinks']}",
    )
    returned = scenario(result, "returnedFromMissing")
    check(
        "evaluationId=eval-0002" in returned["search"]
        and returned["archive"]["current"] == "true"
        and " ".join(returned["target"]["text"].split()) == " ".join(runs["A"]["target2"].split()),
        "从缺失提示点回已有轮次失败",
    )
    invalid = scenario(result, "invalidRound")
    check(
        has_text(invalid["rounds"]["problem"], "round=2.5")
        and has_text(invalid["rounds"]["problem"], "不是有效轮次，已忽略该筛选")
        and invalid["archive"]["current"] == "true",
        "非法 round 参数未保留原值并降级",
    )

    light, dark = scenario(result, "aLight"), scenario(result, "aDark")
    check(
        light["theme"]["resolved"] == "light"
        and dark["theme"]["resolved"] == "dark"
        and dark["theme"]["preference"] == "dark",
        "深浅主题 data 属性不正确",
    )
    check(
        light["theme"]["pageColor"] != dark["theme"]["pageColor"]
        and light["theme"]["statusBg"] != dark["theme"]["statusBg"]
        and light["theme"]["cardBg"] != dark["theme"]["cardBg"],
        f"切深色后文字/表面计算样式未变化: {light['theme']} vs {dark['theme']}",
    )
    check(
        any(o["text"] == "深色" and o["pressed"] == "true" for o in dark["themeOptions"]),
        "深色按钮未标记 aria-pressed",
    )

    narrow = scenario(result, "aNarrow")
    check(
        narrow["doc"]["innerWidth"] == 390 and narrow["status"]["rect"]["width"] <= 390,
        "390px 窄屏未生效或状态卡越界",
    )
    check(
        narrow["doc"]["scrollWidth"] <= narrow["doc"]["innerWidth"] + 1,
        f"390px 页面产生横向溢出: {narrow['doc']} overflow={narrow['overflow']}",
    )
    wide = scenario(result, "aCurrentLight")
    check(
        wide["doc"]["scrollWidth"] <= wide["doc"]["innerWidth"] + 1,
        f"1280px 页面产生横向溢出: {wide['doc']}",
    )
    check(narrow["writeControls"] == [], "窄屏出现写入控件")
    check(
        narrow["grids"]["railDisplay"] == "none"
        and narrow["grids"]["reviewScroll"]["scrollWidth"]
        >= narrow["grids"]["reviewScroll"]["clientWidth"],
        f"窄屏未收起索引/三席未保留横向可滚动区域: {narrow['grids']}",
    )
    # At wide width the review strip must fit all three seats without internal scroll.
    check(
        wide["grids"]["reviewScroll"]["scrollWidth"]
        <= wide["grids"]["reviewScroll"]["clientWidth"] + 1,
        f"1280px 三席网格自身溢出: {wide['grids']['reviewScroll']}",
    )

    b = scenario(result, "bWaiting")
    check(
        b["status"]["tone"] == "human"
        and b["status"]["label"] == "等待人工决定"
        and b["status"]["headline"] == "规则把问题交给了你",
        f"等待人工状态投影错误: {b['status']}",
    )
    check(
        b["attention"]
        and b["attention"]["tone"] == "human"
        and "规则把取舍交还给人" in b["attention"]["title"]
        and "needs_human" in b["attention"]["text"],
        f"等待人工提示缺失: {b['attention']}",
    )
    check(
        b["decision"]["tone"] == "human"
        and b["decision"]["verdict"] == "等待人工决定"
        and b["decision"]["facts"].get("下一动作") == "交由人工决定",
        f"规则结论未保留 needs_human: {b['decision']}",
    )
    check(
        "来自：1 条需求意见、1 条技术意见" in b["decision"]["rule"],
        f"开放阻断项计数/席位错误: {b['decision']['rule']}",
    )
    bt = b["decision"]["text"]
    check(
        "eval-0005/requirement/F01" in bt
        and "eval-0005/feasibility/F01" in bt
        and "owner_decision_required" in bt
        and "rule-owner-decision-101" in bt,
        "等待人工规则证据不完整",
    )
    check(
        has_text(b["humanEmpty"], "尚无人工决定记录")
        and any("本轮尚无接受记录" in x for x in b["emptyCards"]),
        "等待人工时不应显示已有正式人工决定或接受记录",
    )
    check(
        b["acceptances"] == [] and b["humanCards"] == [], "等待人工没有正式记录却渲染了人工/接受卡"
    )
    check(
        "已接受" not in json.dumps(b["status"], ensure_ascii=False)
        and "可进入接受" not in b["decision"]["text"],
        "等待人工被错误显示成通过或已接受",
    )
    check(
        scenario(result, "bWaitingDark")["theme"]["resolved"] == "dark"
        and scenario(result, "bWaitingDark")["status"]["tone"] == "human",
        "等待人工深色视图异常",
    )
    b_req = b["reviews"][0]
    check(
        all(
            has_text(b_req["text"], x)
            for x in ["需负责人裁决", "明确接受的剩余风险", "证据", "proposal-0005-r2"]
        ),
        "等待人工的阻断项内容缺失",
    )
    check(
        all(
            has_text(b["reviews"][1]["text"], x)
            for x in ["灰度发布环境记录", "提供验证或接受风险", "部分完成"]
        ),
        "等待人工的可行性意见或缺失材料未展示",
    )

    c = scenario(result, "cHuman")
    check(
        c["status"]["label"] == "已接受" and c["status"]["headline"] == "已接受 · 接受依据有效",
        f"人工豁免接受状态无效: {c['status']}",
    )
    check(
        c["decision"]["tone"] == "human"
        and c["decision"]["verdict"] == "等待人工决定"
        and "rule-owner-waiver-101" in c["decision"]["text"],
        "人工接受覆盖了自动 needs_human 结论",
    )
    check(
        c["budget"]["numbers"][1]["value"] == "2"
        and c["budget"]["numbers"][1]["small"] == "base 1 + extra 1"
        and c["budget"]["numbers"][0]["value"] == "2"
        and "hd-0006 +1" in c["budget"]["adjust"],
        f"人工追加预算投影错误: {c['budget']}",
    )
    kinds = {x["aria"]: x["badge"] for x in c["humanCards"]}
    check(
        kinds
        == {
            "人工决定 hd-0005": "接受",
            "人工决定 hd-0006": "要求修改",
            "人工决定 hd-0007": "终止评价",
            "人工决定 hd-0008": "重试评价",
        },
        f"四类人工决定未完整展示: {kinds}",
    )
    h5 = next(x for x in c["humanCards"] if x["aria"] == "人工决定 hd-0005")
    for needle in [
        "风险有边界，带条件接受。",
        "限定灰度范围",
        "回滚开关可立即止损",
        "人工决定报告原文",
        "eval-0007/requirement/F01",
    ]:
        check(needle in h5["text"], f"人工接受记录缺「{needle}」")
    h6 = next(x for x in c["humanCards"] if x["aria"] == "人工决定 hd-0006")
    for needle in [
        "先补一次修订：补齐观测窗口，再送评。",
        "补齐观测窗口",
        "增加回滚开关证据",
        "下一轮携带更新后的演练记录",
        "+1",
    ]:
        check(needle in h6["text"], f"要求修改的人工决定缺「{needle}」")
    check(
        len(c["acceptances"]) == 1
        and c["acceptances"][0]["valid"] == "true"
        and c["acceptances"][0]["kind"] == "人工豁免接受"
        and c["acceptances"][0]["badge"] == "有效 · 当前可消费",
        f"人工豁免接受记录无效: {c['acceptances']}",
    )
    ca = c["acceptances"][0]
    for needle in [
        "acceptance-0007",
        "hd-0005",
        runs["C"]["rev"],
        runs["C"]["h"],
        "上线后 24 小时内提交观测报告",
        "eval-0007/requirement/F01",
        "限定灰度范围",
        "回滚开关可立即止损",
        "建议：保留回滚开关",
        "记录开关位置",
    ]:
        check(needle in ca["text"], f"人工豁免接受卡缺「{needle}」")
    check(ca["blockers"] == [], f"有效接受记录不应有不可消费原因: {ca['blockers']}")
    check(
        h5["badge"] == "接受"
        and h5["waivers"]
        and "豁免理由" in h5["waivers"][0]
        and h6["badge"] == "要求修改"
        and h6["waivers"] == [],
        "人工卡未区分接受豁免与要求修改",
    )

    d = scenario(result, "dHumanAccept")
    check(
        d["status"]["tone"] == "ok"
        and d["decision"]["verdict"] == "通过"
        and d["acceptances"][0]["valid"] == "true"
        and d["acceptances"][0]["kind"] == "人工接受",
        f"人工接受类型未有效展示: {d['acceptances']}",
    )
    check(
        "hd-0008" in d["acceptances"][0]["text"]
        and "上线后观察 48 小时" in d["acceptances"][0]["text"]
        and d["acceptances"][0]["waivers"] == [],
        "人工接受记录的来源/条件/无豁免细节错误",
    )
    check(
        d["decision"]["facts"].get("目标修订")
        == d["acceptances"][0]["facts"].get("方案修订")
        == "proposal-0008-r1",
        "人工接受记录与自动决定指向不一致",
    )

    e = scenario(result, "eDegraded")
    check(e["hasPage"] and not e["hasFatal"], "部分坏文件不应拖垮整个评价页")
    check(
        e["status"]["tone"] == "unknown"
        and e["status"]["label"] == "等待人工"
        and "原因未记录或无法识别" in e["status"]["headline"]
        and "alien_reason" in e["status"]["lead"],
        f"未知等待原因未诚实降级: {e['status']}",
    )
    check(e["attention"] is None, "原因未知时错误渲染成需人工取舍或执行失败")
    check(
        e["decision"]["tone"] == "unknown"
        and "quarantined_unknown" in e["decision"]["text"]
        and "outcome 未识别或缺失" in e["decision"]["text"]
        and "mystery_action" in e["decision"]["text"],
        f"未知自动 outcome/next action 未保留原文并警告: {e['decision']}",
    )
    req_e, feas_e, del_e = e["reviews"]
    check(
        has_text(req_e["text"], "未知状态")
        and has_text(req_e["text"], "experimental_status")
        and has_text(req_e["text"], "limbo")
        and has_text(req_e["text"], "custom_kind"),
        f"评审未知枚举未原样保留并警告: {req_e}",
    )
    check(
        "missing_material 类型无法识别" in req_e["text"]
        and '{"kind":"missing trace"}' in req_e["text"],
        "非字符串缺失材料未诚实告警",
    )
    check(
        feas_e["problems"]
        and feas_e["problems"][0]["kind"] == "unreadable"
        and "无法读取" in feas_e["problems"][0]["text"],
        f"坏 JSON 评审未降级为不可读: {feas_e}",
    )
    check(
        del_e["problems"]
        and del_e["problems"][0]["kind"] == "missing"
        and "不存在" in del_e["problems"][0]["text"],
        f"缺失评审未降级为不存在: {del_e}",
    )
    check(
        e["target"]["dataOk"] == "false"
        and e["target"]["badge"] == "未通过核对"
        and "冻结方案原文与 request.json 记录的哈希不一致" in e["target"]["body"]
        and "实际文件被篡改" in e["target"]["text"],
        "哈希不符的冻结原文未被标记",
    )
    check(
        e["reportBadges"].count("模板版本待核对") == 1
        and any("报告头版本与运行冻结版本不一致" in x for x in e["warnings"]),
        "报告模板版本不符未显著提示",
    )
    check(
        e["paper"]
        and e["paper"]["htmlTags"] == []
        and "模板版本未对齐的原文仍然只读展示" in e["paper"]["text"]
        and "<script>window.__ev101Xss=555</script>" in e["paper"]["text"]
        and e["xss"] is None,
        "模板错配报告未安全只读呈现恶意原文",
    )
    check(
        len(e["humanCards"]) == 1
        and e["humanCards"][0]["aria"] == "人工决定 hd-0011"
        and "无法读取" in e["humanCards"][0]["text"],
        f"坏人工决定 JSON 被当成正常记录: {e['humanCards']}",
    )
    check(
        len(e["acceptances"]) == 1
        and e["acceptances"][0]["aria"] == "接受记录 acceptance-0011"
        and e["acceptances"][0]["valid"] == "false"
        and "失效 · 不可消费" in e["acceptances"][0]["text"]
        and "无法读取" in e["acceptances"][0]["text"],
        f"坏接受 JSON 未被判失效: {e['acceptances']}",
    )
    check(
        "已接受 · 接受依据有效" not in json.dumps(e, ensure_ascii=False), "损坏数据仍显示为有效接受"
    )
    check(
        e["notice"]
        and "eval-scratch" in e["notice"]
        and "忽略了不符合命名规则的文件" in e["notice"],
        f"不合规评价目录未在读取边界中原样记录: {e['notice']}",
    )
    check(e["writeControls"] == [], "降级态仍无写入控件")

    fo, fe, fa = (
        scenario(result, "fOverview"),
        scenario(result, "fEvaluation"),
        scenario(result, "fOverviewAgain"),
    )
    check(
        fo["hasOverview"]
        and "已启用评价" not in fo.get("hero", "")
        and {t["id"] for t in fo["tabs"]} >= {"run-overview", "evaluation"},
        "无评价切片时运行概览入口不可用",
    )
    check(
        fe["status"]["tone"] == "unknown"
        and fe["status"]["label"] == "当前状态不可用"
        and fe["status"]["headline"] == "当前评价状态未能读取",
        f"缺 state.evaluation 未诚实降级: {fe['status']}",
    )
    check(
        any("state.json 缺少 evaluation 状态对象" in gap for gap in fe["gaps"]),
        f"未指出缺失的评价切片: {fe['gaps']}",
    )
    check(
        fe["noRound"]
        and "这里还没有评价轮次" in fe["noRound"]
        and "尚未出现符合命名规则的" in fe["noRound"]
        and "不等于评价已通过" in fe["noRound"],
        "缺数据时空轮次未明确说明",
    )
    check(
        fe["decision"] is None
        and fe["acceptances"] == []
        and "通过" not in (fe["status"]["headline"] or ""),
        "缺数据却显示决定/接受或通过",
    )
    check(fa["hasOverview"] and fa["hero"], "评价降级后切回概览失败")
    check(
        {t["id"]: t for t in fa["tabs"]}.get("run-overview", {}).get("active") == "true",
        "切回概览后导航未恢复",
    )

    outage = scenario(result, "outage")
    check(outage["hasPage"] and not outage["hasFatal"], "真实 503 后页面崩溃")
    if outage["status"]:
        check(
            outage["status"]["tone"] in {"unknown", "danger", "neutral"},
            f"503 后仍呈现成功状态: {outage['status']}",
        )
        check(
            "接受依据有效" not in (outage["status"]["headline"] or ""), "503 后仍声称接受依据有效"
        )
    check(
        outage["acceptances"] == [] and outage["decision"] is None,
        "503 时渲染了未读取到的接受或自动决定",
    )
    check(
        (outage["status"] or {}).get("headline") == "当前评价状态未能读取",
        f"503 降级文案不诚实: {outage.get('status') or outage.get('fatalText')}",
    )
    check(outage["writeControls"] == [], "503 态存在写入口")

    # ── 真实 HTTP 证据：由网关逐请求记录，不依赖脚本自报 ─────────────────────────
    api = [h for h in gateway_hits if h["api"] and h["status"] == 200]
    paths = {(h["method"], urllib.parse.urlsplit(h["path"]).path): h for h in api}
    for suffix in [
        f"/api/runs/{A}/data/evaluations",
        f"/api/runs/{A}/data/acceptances",
        f"/api/runs/{A}/data/state.json",
        f"/api/runs/{A}/data/manifest.json",
        f"/api/runs/{A}/data/evaluations/eval-0001/request.json",
        f"/api/runs/{A}/data/evaluations/eval-0001/evaluation.md",
        f"/api/runs/{A}/data/evaluations/eval-0001/reviews/requirement.json",
        f"/api/runs/{A}/data/targets/proposal-0001-r1.md",
        f"/api/runs/{A}/data/evaluations/eval-0002/request.json",
        f"/api/runs/{A}/data/evaluations/eval-0002/plan.json",
        f"/api/runs/{A}/data/evaluations/eval-0002/input-snapshot.json",
        f"/api/runs/{A}/data/evaluations/eval-0002/decision.json",
        f"/api/runs/{A}/data/evaluations/eval-0002/evaluation.md",
        f"/api/runs/{A}/data/evaluations/eval-0002/reviews/delivery.json",
        f"/api/runs/{A}/data/acceptances/acceptance-0002.json",
        f"/api/runs/{A}/data/targets/proposal-0001-r2.md",
        f"/api/runs/{C}/data/evaluations/eval-0007/human-decisions",
        f"/api/runs/{C}/data/evaluations/eval-0007/human-decisions/hd-0005.json",
        f"/api/runs/{C}/data/evaluations/eval-0007/human-decisions/hd-0005.md",
        f"/api/runs/{E}/data/evaluations/eval-0011/reviews/feasibility.json",
        f"/api/runs/{F}/data/state.json",
    ]:
        check(("GET", suffix) in paths, f"真实网关未观察到必需读取 GET {suffix}")
    check(
        any(
            h["method"] == "GET" and h["path"].startswith("/api/") and h["status"] == 503
            for h in gateway_hits
        ),
        "故障测试未实际命中 503 API 路径",
    )
    check(
        any(
            h["method"] == "GET" and h["status"] == 200 and h["path"].startswith("/assets/")
            for h in gateway_hits
        ),
        "真实构建静态资源未加载",
    )
    check(
        any(
            h["method"] == "GET"
            and h["status"] == 200
            and urllib.parse.urlsplit(h["path"]).path == f"/runs/{A}"
            for h in gateway_hits
        ),
        "真实 SPA 文档未通过 app-service 返回",
    )
    writes = [h for h in gateway_hits if h["method"] not in {"GET", "HEAD"}]
    check(not writes, f"只读验收出现任何非 GET/HEAD 请求: {writes}")
    check(all(h["method"] in {"GET", "HEAD"} for h in gateway_hits), "出现写入 HTTP 动词")
    # 所有 fixtures 文件与初始字节一致；评价验收过程没有落盘修改。
    after = {
        str(p.relative_to(runs_dir)).replace("\\", "/"): sha_file(p)
        for p in runs_dir.rglob("*")
        if p.is_file()
    }
    check(
        after == before,
        f"只读浏览器过程改动了临时 run 文件: {set(before.items()) ^ set(after.items())}",
    )
    for name, shot_name in [
        ("101-current-light-1280.png", "当前轮浅色"),
        ("101-current-dark-1280.png", "当前轮深色"),
        ("101-history-light-1280.png", "历史轮浅色"),
        ("101-waiting-light-1280.png", "等待人工浅色"),
        ("101-human-light-1280.png", "人工豁免接受浅色"),
        ("101-degraded-light-1280.png", "降级浅色"),
        ("101-current-light-390.png", "390px 浅色"),
        ("101-no-state.png", "缺评价切片"),
    ]:
        Path(result.get("evidenceDir", "")) / shot_name
        # evidenceDir is filled by main after browser return; existence checked there.
    evidence["checksAfterBrowser"] = checks


def tree_hashes(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)).replace("\\", "/"): sha_file(p)
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description="工单 #101 独立验收")
    parser.add_argument(
        "--quick", action="store_true", help="只跳过慢速全仓门禁；真实 UI 构建和所有浏览器断言保留"
    )
    args = parser.parse_args()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    evidence_dir = (CTX / f"verify-{stamp}").resolve()
    evidence_dir.mkdir(parents=True, exist_ok=False)
    evidence["evidence_dir"] = str(evidence_dir)
    print(
        f"[ticket_101] 工作树={WORKTREE}；证据目录={evidence_dir}；模式={'quick' if args.quick else 'full'}"
    )
    runs_dir = evidence_dir / "runs"
    service_proc: subprocess.Popen[str] | None = None
    gateway: Gateway | None = None
    state: GatewayState | None = None
    thread: threading.Thread | None = None
    try:
        meta = build_fixtures(runs_dir)
        before = tree_hashes(runs_dir)
        evidence["fixtureFiles"] = len(before)
        run_gates(evidence_dir, args.quick)
        dist = DIST
        check((dist / "index.html").is_file(), "UI 构建产物缺少 dist/index.html")
        service_proc, address = start_app_service(
            runs_dir, dist, evidence_dir / "app-service.stderr.log"
        )
        upstream_origin = str(address["origin"])
        upstream_port = int(urllib.parse.urlsplit(upstream_origin).port or 0)
        gateway, state, thread = start_gateway(upstream_port, evidence_dir / "gateway-http.jsonl")
        origin = f"http://127.0.0.1:{gateway.server_address[1]}"
        cookie_name, cookie_value = obtain_cookie(
            gateway.server_address[1], str(address["bootstrapUrl"])
        )
        evidence.update(
            {"origin": origin, "upstreamOrigin": upstream_origin, "servicePid": service_proc.pid}
        )
        print(
            f"[ticket_101] app-service pid={service_proc.pid} upstream={upstream_origin} gateway={origin} fixtures={len(meta)} runs"
        )
        result = run_browser(
            origin,
            cookie_name,
            cookie_value,
            evidence_dir,
            {name: meta[name] for name in ["A", "B", "C", "D", "E", "F"]},
        )
        result["evidenceDir"] = str(evidence_dir)
        # Re-save with evidenceDir included; driver output remains the exact raw browser result.
        # (Raw file was written before adding evidenceDir; keep raw browser-observations.json untouched.)
        expected_shots = [
            "101-current-light-1280.png",
            "101-history-light-1280.png",
            "101-current-dark-1280.png",
            "101-current-light-390.png",
            "101-waiting-light-1280.png",
            "101-human-light-1280.png",
            "101-degraded-light-1280.png",
            "101-no-state.png",
            "101-outage-503.png",
        ]
        for name in expected_shots:
            path = evidence_dir / name
            check(path.is_file() and path.stat().st_size > 3000, f"截图缺失或过小: {name}")
        check(
            result.get("screenshots") == expected_shots,
            f"截图清单不符合预期: {result.get('screenshots')}",
        )
        print(
            f"[ticket_101] 真实浏览器检查完成：{len(result['screenshots'])} 张截图，{len(state.hits)} 条 HTTP 请求记录"
        )
        verify_observations(result, list(state.hits), meta, runs_dir, before)
        sha_script = sha_file(Path(__file__).resolve())
        lines_script = len(Path(__file__).resolve().read_text(encoding="utf-8").splitlines())
        evidence.update({"checks": checks, "scriptLines": lines_script, "scriptSha256": sha_script})
        (evidence_dir / "summary.json").write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(
            f"PASS #101 evaluation-center verify: {checks} independent assertions; "
            f"{len(expected_shots)} screenshots; {len(state.hits)} observed HTTP requests; "
            f"script={lines_script} lines sha256={sha_script}; evidence={evidence_dir}"
        )
        print(
            "PASS scenarios: overview→evaluation navigation/loading; current+history isolation/hash/template/retro/budget; "
            "waiting_human; four human decision types + auto/human/human_waiver acceptance; malformed/missing degradation; "
            "light/dark + 1280/390 layout; read-only zero writes; real HTTP 200/503."
        )
        return 0
    except Exception as error:
        evidence.update({"checks": checks, "error": str(error)})
        try:
            (evidence_dir / "FAILURE.txt").write_text(traceback.format_exc(), encoding="utf-8")
            (evidence_dir / "summary.json").write_text(
                json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError:
            pass
        print(
            f"FAIL #101 evaluation-center verify after {checks} assertions: {type(error).__name__}: {error}",
            file=sys.stderr,
        )
        traceback.print_exc()
        print(f"[ticket_101] 保留证据目录: {evidence_dir}", file=sys.stderr)
        return 1
    finally:
        if gateway is not None:
            try:
                gateway.shutdown()
                gateway.server_close()
            except Exception:
                pass
        if thread is not None:
            thread.join(timeout=2)
        if state is not None:
            try:
                state.log_file.close()
            except Exception:
                pass
        stop_process(service_proc)


if __name__ == "__main__":
    raise SystemExit(main())
