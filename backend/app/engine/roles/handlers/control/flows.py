"""起止、直通、按输入路由、决策模式。"""

from __future__ import annotations

from typing import Any

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleError, RoleResult

from .values import (
    _MISSING,
    _TERMINAL,
    _compare,
    _dig,
    _input_view,
    _safe_json,
    _SafeDict,
    _text,
    _truthy,
)

_DECISION_POLICIES: dict[str, dict[str, Any]] = {
    "L1": {
        "label": "全自动",
        "auto_gates": ["gate", "verify", "critic"],
        "human_gates": [],
        "desc": "全部判据由程序或模型给出，人只在最后看结果。",
    },
    "L2": {
        "label": "关键门等人",
        "auto_gates": [],
        "human_gates": ["gate", "sqa_reviewer"],
        "desc": "关键门（命令门禁、SQA 复核）前等人确认，其余节点自动执行。",
    },
    "L3": {
        "label": "每步等人",
        "auto_gates": [],
        "human_gates": ["*"],
        "desc": "每个节点前都等人点头，最慢但最可控。",
    },
}

async def start_handler(rc: RoleContext) -> RoleResult:
    """入口闸：确认这一趟有输入想法，且规格没被偷偷改过。

    判定三项：
    1. ``rc.idea`` 或 ``cfg("idea")`` 非空——空想法不许开跑；
    2. 给了期望 ``spec_fingerprint`` 时，与实际需求正文指纹一致（工件缺失则跳过该项）；
    3. 记录需求正文的顶部章节，供后续断链检查对照。
    """
    idea = (rc.idea or str(rc.cfg("idea") or "")).strip()
    idea_len = len(idea)

    spec_text = str(rc.cfg("spec_text") or rc.cfg("spec") or "")
    if not spec_text.strip():
        try:
            spec_text = support.artifact_text(rc.run_id, "requirement") or ""
        except (RoleError, OSError):
            # 工件层不可读或工件不存在：本项跳过，不把“没需求工件”当成入口失败。
            spec_text = ""

    fingerprint = support.spec_fingerprint(spec_text) if spec_text.strip() else ""
    expected = str(rc.cfg("spec_fingerprint") or "").strip()
    mismatch: dict[str, Any] | None = None
    if expected and fingerprint and expected != fingerprint:
        mismatch = {"expected": expected, "actual": fingerprint}

    sections = support.headings(spec_text)[:12] if spec_text.strip() else []
    evidences = {
        "idea_len": idea_len,
        "spec_fingerprint": fingerprint,
        "declared_sections": sections,
    }
    details: dict[str, Any] = {
        "idea_preview": idea[:160],
        "expected_fingerprint": expected or None,
        "spec_present": bool(spec_text.strip()),
    }
    if mismatch:
        details["fingerprint_mismatch"] = mismatch

    if not idea:
        return RoleResult(
            verdict="fail",
            summary="没有输入想法，不能开始",
            blocking=1,
            evidences=evidences,
            details={**details, "hint": "在 run 里填写想法，或给 start 节点配置 idea"},
        )
    if mismatch:
        return RoleResult(
            verdict="fail",
            summary=(
                f"规格指纹不一致：期望 {mismatch['expected']}，"
                f"实际 {mismatch['actual']}（需求正文已被改动）"
            ),
            blocking=1,
            evidences=evidences,
            details=details,
        )
    return RoleResult(
        verdict="pass",
        summary=f"输入已受理：{idea_len} 字，规格指纹 {fingerprint or '（未提供需求工件）'}",
        evidences=evidences,
        metrics={"idea_len": float(idea_len), "sections": float(len(sections))},
        details=details,
    )

async def end_handler(rc: RoleContext) -> RoleResult:
    """出口闸：确认没有未结算的节点，且归档/追溯类证据已经落盘。

    与 orchestrator 的收口判定同源：节点状态只有 ``done`` / ``skipped`` 算终态。
    本节点此刻是 running，比对时排除自己，否则永远收不了口。
    """
    rows = support.node_rows(rc.run_id)
    settled_count = 0
    unsettled: list[str] = []
    for row in rows:
        key = str(row.get("node_key") or "")
        if key == rc.node_key:
            continue
        if str(row.get("status") or "") in _TERMINAL:
            settled_count += 1
        else:
            unsettled.append(key)

    missing: list[str] = []
    evidences_list = support.list_evidence(rc.run_id)
    names = [str(item.get("name") or "") for item in evidences_list]
    if _truthy(rc.cfg("require_artifacts", True)):
        need_keys: list[str] = []
        for row in rows:
            key = str(row.get("node_key") or "")
            raw_config = row.get("config_json")
            if isinstance(raw_config, dict):
                role_key = str(raw_config.get("role_key") or "")
            elif isinstance(raw_config, str):
                role_key = raw_config
            else:
                role_key = ""
            haystack = f"{key} {row.get('name') or ''} {role_key}".lower()
            if "archive" in haystack or "trace" in haystack:
                if key and key != rc.node_key:
                    need_keys.append(key)
        for key in need_keys:
            if not any(key in name for name in names):
                missing.append(key)
        extra_required = rc.cfg("required_evidence")
        if isinstance(extra_required, (list, tuple)):
            for token in extra_required:
                token_text = str(token).strip()
                if token_text and not any(token_text in name for name in names):
                    missing.append(token_text)

    versions = support.artifact_versions(rc.run_id)
    evidences = {
        "settled_count": settled_count,
        "unsettled": unsettled,
        "artifact_versions": versions,
        "missing_evidence": missing,
    }
    details: dict[str, Any] = {
        "total_nodes": len(rows),
        "unsettled": unsettled,
        "missing_evidence": missing,
        "evidence_count": len(evidences_list),
    }

    if unsettled or missing:
        parts: list[str] = []
        if unsettled:
            parts.append(f"{len(unsettled)} 个节点未收口（{', '.join(unsettled[:6])}）")
        if missing:
            parts.append(f"缺少 {len(missing)} 份归档/追溯证据（{', '.join(missing[:6])}）")
        return RoleResult(
            verdict="fail",
            summary="还有 " + "；".join(parts),
            blocking=len(unsettled) + len(missing),
            evidences=evidences,
            details=details,
        )
    return RoleResult(
        verdict="pass",
        summary=f"全部收口：{settled_count} 个节点已结算，工件 {len(versions)} 类",
        evidences=evidences,
        metrics={"settled_count": float(settled_count), "artifacts": float(len(versions))},
        details=details,
    )

async def pass_handler(rc: RoleContext) -> RoleResult:
    """纯转发：让“这里没有判断”成为可见事实，语义与旧 noop 节点一致。"""
    text = rc.idea or _text(rc.cfg("note"))
    return RoleResult(
        verdict="pass",
        summary="输入已记录",
        evidences={"input_recorded": True, "input_len": len(text)},
        metrics={"input_len": float(len(text))},
        details={"input_recorded": True, "node": rc.node_key},
    )

async def route_handler(rc: RoleContext) -> RoleResult:
    """按程序可读的规则选一条出边：只决定“去哪”，不决定“好不好”。

    与 ``decision_mode`` 的区别：这里一定读一个真实字段并做比较，产出 ``route``；
    ``decision_mode`` 读的是等级，产出的是一张策略表。
    """
    field = str(rc.cfg("field") or "").strip()
    if not field:
        return RoleResult(
            verdict="fail",
            summary="没有可判定的字段",
            blocking=1,
            details={"hint": "配置 field（点号路径），例如 status 或 input.verdict"},
        )

    source = _input_view(rc)
    observed = _dig(source, field)
    op = str(rc.cfg("op") or "truthy").strip().lower()
    expected = rc.cfg("value")
    matched = _compare(observed, op, expected)

    target = rc.cfg("on_match") if matched else rc.cfg("on_miss")
    if not target:
        target = rc.cfg("then") if matched else rc.cfg("else")
    route = str(target).strip() if target else None

    observed_view = _safe_json(observed)
    evidences = {
        "field": field,
        "observed": observed_view,
        "matched": matched,
        "route": route,
        "matched_rule": {"op": op, "value": _safe_json(expected)},
    }
    details: dict[str, Any] = {
        "field_missing": observed is _MISSING,
        "op": op,
        "value": _safe_json(expected),
        "on_match": rc.cfg("on_match") or rc.cfg("then"),
        "on_miss": rc.cfg("on_miss") or rc.cfg("else"),
    }
    if route is None:
        details["terminated"] = True

    if matched:
        summary = f"字段 {field} 命中规则 {op}，路由到 {route or '（无出边，结束）'}"
    else:
        summary = f"字段 {field} 未命中规则 {op}，路由到 {route or '（无出边，结束）'}"
    return RoleResult(
        verdict="pass",
        summary=summary,
        route=route,
        evidences=evidences,
        metrics={"matched": 1.0 if matched else 0.0},
        details=details,
    )

async def decision_mode_handler(rc: RoleContext) -> RoleResult:
    """L1/L2/L3 的落点：只改“哪些门需要人等”，不改图结构、不产出出边。

    与 ``route`` 的区别：它不做字段比较、不选边；它给下游一张策略表，
    由编排器/人工门按表决定拦不拦。
    """
    raw = rc.cfg("level") or rc.cfg("default_level", "L2")
    level = str(raw or "").strip().upper()
    policy = _DECISION_POLICIES.get(level)
    if policy is None:
        return RoleResult(
            verdict="fail",
            summary=f"未知决策等级 {raw}：只支持 L1 / L2 / L3",
            blocking=1,
            evidences={"level": level, "policy": None},
            details={"valid_levels": sorted(_DECISION_POLICIES)},
        )

    evidences = {
        "level": level,
        "auto_gates": list(policy["auto_gates"]),
        "human_gates": list(policy["human_gates"]),
        "policy": {"level": level, "label": policy["label"], "desc": policy["desc"]},
    }
    gate_count = len(policy["human_gates"])
    return RoleResult(
        verdict="pass",
        summary=f"决策等级 {level}（{policy['label']}）：{gate_count} 类人工门",
        evidences=evidences,
        details={
            "level": level,
            "label": policy["label"],
            "auto_gates": list(policy["auto_gates"]),
            "human_gates": list(policy["human_gates"]),
            "graph_changed": False,
        },
    )

def _render_branch_key(template: str, index: int, payload: dict, seen: dict[str, int]) -> str:
    """渲染分支 key：支持 ``{index}`` 与 payload 里的标量字段；重复时加 ``#n`` 后缀。"""
    mapping = {
        str(key): value
        for key, value in payload.items()
        if isinstance(value, (str, int, float, bool))
    }
    mapping["index"] = index
    try:
        key = str(template).format_map(_SafeDict(mapping)).strip()
    except (KeyError, IndexError, ValueError):
        key = ""
    if not key:
        key = f"b{index}"
    if key in seen:
        seen[key] += 1
        key = f"{key}#{seen[key]}"
    else:
        seen[key] = 1
    return key
