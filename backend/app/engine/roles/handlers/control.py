"""控制族角色处理器：入口出口 + 分支/并行/汇合/循环/子流程。

这一族角色的共同点：**它们不做业务判定，只决定"下一步去哪、并发几路、何时放行"**。
因此它们的输出以 ``RoleResult.route`` 为主，不靠抛异常表达分支——抛异常是"失败"，
而"走另一条边"不是失败。

分工边界（本文件最容易画错的三处）：

- ``route`` vs ``decision_mode``：``route`` 读数据做比较，产出一条出边；``decision_mode``
  读等级产出一张策略表，**不改图结构**，也不产出出边。
- ``join`` vs ``merger``：``join`` 只判闸（到齐没有），不改数据；``merger`` 一定产出
  一份合并后的工件（去重/并集/投票），它是会改数据的。
- ``loop``：三个出口——条件满足、达到 ``max_iterations``、以及"没给 body_to 又没退出"
  视为配置错误。循环自己不做进度判断，进度交给上游 gate/supervisor。

所有配置缺失一律返回 ``verdict="fail"`` 的 ``RoleResult``（让编排器走重试→升级），
``RoleError`` 只留给真正的编程错误。
"""

from __future__ import annotations

import json
from typing import Any, Awaitable, Callable

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleError, RoleResult

Handler = Callable[[RoleContext], Awaitable[RoleResult]]

# 字段缺省的哨兵：与“值为 None”区分开，exists 判定要用。
_MISSING = object()

# 真值判定的假值集合，语义与 dispatch 的 ``_truthy`` 对齐（"false"/"0"/"no"/""/None 为假）。
_FALSE_WORDS = frozenset({"", "0", "false", "no", "off", "none", "null"})

# 终态：只有这两个状态的节点才算"收口了"。
_TERMINAL = ("done", "skipped")

# merger 的合并上限，超过就截断并置 truncated，避免把整份工件塞进事件流。
_MERGE_LIMIT = 4000

# decision_mode 的策略表：等级只改"哪些门需要人等"，不改图。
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


# ---------------- 通用小工具 ----------------
class _SafeDict(dict):
    """format_map 的容错字典：模板里出现未知占位符时原样保留，不让格式化炸掉。"""

    def __missing__(self, key: str) -> str:  # type: ignore[override]
        return "{" + str(key) + "}"


def _truthy(value: Any) -> bool:
    """布尔化：与 dispatch 的 ``_truthy`` 保持同一套假值。"""
    if value is None or value is False:
        return False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value != 0
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) > 0
    if isinstance(value, str):
        return value.strip().lower() not in _FALSE_WORDS
    return bool(value)


def _as_int(value: Any, default: int = 0) -> int:
    """宽松取整：容忍 "3" / 3.0 / True；取不到就用默认值。"""
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return default
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return None
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str:
    """把任意值渲染成可读文本（dict/list 用 JSON，避免 repr 里出现单引号）。"""
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list, tuple, set)):
        try:
            return json.dumps(support.json_safe(value), ensure_ascii=False)
        except (TypeError, ValueError):
            return str(value)
    if value is None or value is _MISSING:
        return ""
    return str(value)


def _safe_json(value: Any) -> Any:
    """证据里只放可序列化的东西；缺失哨兵转 None。"""
    if value is _MISSING:
        return None
    try:
        return support.json_safe(value)
    except (TypeError, ValueError):
        return str(value)


def _dig(data: Any, path: str) -> Any:
    """按点号路径取值：``a.b.0.c``。取不到返回 ``_MISSING``。"""
    current = data
    for part in str(path or "").split("."):
        if not part:
            continue
        if isinstance(current, dict):
            if part not in current:
                return _MISSING
            current = current[part]
            continue
        if isinstance(current, (list, tuple)):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return _MISSING
            continue
        if current is None:
            return _MISSING
        current = getattr(current, part, _MISSING)
        if current is _MISSING:
            return _MISSING
    return current


def _input_view(rc: RoleContext) -> dict:
    """route/loop 的取值视图：``source`` 指定的那份数据优先。

    取数顺序：
    1. ``cfg("source")`` 本身是 dict → 直接用；
    2. ``rc.extra["input"]`` 是 dict → 若 source 是它的键且值是 dict，取内层；
    3. ``rc.extra[source]`` 是 dict → 用它；
    4. 退回 ``rc.extra["input"]``，再不济退回节点配置本身。
    """
    source = rc.cfg("source")
    extra = rc.extra or {}
    raw_input = extra.get("input")

    def _with_alias(view: dict, original: dict) -> dict:
        # 同时保留 ``input`` 别名：配置里写 ``field: input.status`` 与 ``field: status``
        # 都能取到同一份数据，少一类“路径前缀写错就永远不命中”的坑。
        view.setdefault("input", dict(original))
        return view

    if isinstance(source, dict):
        return _with_alias(dict(source), dict(source))
    if isinstance(source, str) and source:
        if isinstance(raw_input, dict) and isinstance(raw_input.get(source), dict):
            return _with_alias(dict(raw_input[source]), dict(raw_input))
        if isinstance(extra.get(source), dict):
            return _with_alias(dict(extra[source]), dict(extra[source]))
    if isinstance(raw_input, dict):
        return _with_alias(dict(raw_input), dict(raw_input))
    return dict(rc.config)


def _compare(observed: Any, op: str, expected: Any) -> bool:
    """一条判定规则的求值。op 取值与 dispatch 的 condition 一致。"""
    name = str(op or "truthy").strip().lower()

    if name == "exists":
        return observed is not _MISSING and observed is not None
    if name == "empty":
        if observed is _MISSING or observed is None:
            return True
        if isinstance(observed, (str, list, tuple, dict, set)):
            return len(observed) == 0
        return not _truthy(observed)
    if observed is _MISSING:
        # 缺字段时除 exists/empty 外一律算“没命中”，不静默通过。
        return False

    if name == "truthy":
        return _truthy(observed)
    if name == "eq":
        return _equal(observed, expected)
    if name == "ne":
        return not _equal(observed, expected)
    if name == "in":
        if isinstance(expected, str):
            return str(observed) in expected
        if isinstance(expected, dict):
            return _text(observed) in {str(k) for k in expected.keys()}
        if isinstance(expected, (list, tuple, set)):
            return any(_equal(observed, item) for item in expected)
        return False
    if name == "contains":
        if isinstance(observed, str):
            return _text(expected) in observed
        if isinstance(observed, dict):
            return _text(expected) in {str(k) for k in observed.keys()}
        if isinstance(observed, (list, tuple, set)):
            return any(_equal(item, expected) for item in observed)
        return False
    if name in ("gt", "lt"):
        left, right = _as_float(observed), _as_float(expected)
        if left is None or right is None:
            # 数字拿不到就退化成字符串比较，保持“可判定”而不是直接失败。
            left_s, right_s = _text(observed), _text(expected)
            return left_s > right_s if name == "gt" else left_s < right_s
        return left > right if name == "gt" else left < right
    return False


def _equal(left: Any, right: Any) -> bool:
    """等值比较：先按原类型比，再按去掉空白的文本比（"1" 与 1 视为相同）。"""
    if left is _MISSING or right is _MISSING:
        return False
    try:
        if left == right:
            return True
    except (TypeError, ValueError):
        pass
    return _text(left).strip() == _text(right).strip()


def _truncate(text: str, limit: int = _MERGE_LIMIT) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit], True


# ---------------- 入口：start ----------------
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


# ---------------- 出口：end ----------------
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


# ---------------- 过渡：pass ----------------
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


# ---------------- 分支：route ----------------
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


# ---------------- 模式：decision_mode ----------------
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


# ---------------- 并行：fanout ----------------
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


async def fanout_handler(rc: RoleContext) -> RoleResult:
    """按 ``over`` 展开成多路分支：items 列表 / 任务槽 / 固定数量。

    产出 ``details["branches"]`` 与 ``route``（分支 key 列表）；超上限截断并标记
    ``truncated``，绝不静默丢掉一半分支。
    """
    over = str(rc.cfg("over") or "").strip().lower()
    if not over:
        if rc.cfg("items") is not None:
            over = "items"
        elif rc.cfg("tasks_of"):
            over = "tasks_of"
        elif rc.cfg("count") is not None:
            over = "count"
        else:
            over = "items"

    raw_items: list[Any] = []
    if over == "items":
        raw = rc.cfg("items")
        if isinstance(raw, (list, tuple)):
            raw_items = list(raw)
        elif raw is not None:
            raw_items = [raw]
    elif over == "tasks_of":
        slot = str(rc.cfg("tasks_of") or "").strip()
        if not slot:
            return RoleResult(
                verdict="fail",
                summary="并行展开缺少任务槽名（tasks_of）",
                blocking=1,
                details={"over": over},
            )
        raw_items = [dict(row) for row in rc.tasks_of(slot)]
    elif over == "count":
        count = max(0, _as_int(rc.cfg("count"), 0))
        raw_items = [{"index": index} for index in range(count)]
    else:
        return RoleResult(
            verdict="fail",
            summary=f"未知的展开方式 {over}：只支持 items / tasks_of / count",
            blocking=1,
            details={"over": over},
        )

    require_items = _truthy(rc.cfg("require_items", True))
    if not raw_items and require_items:
        return RoleResult(
            verdict="fail",
            summary="并行展开没有可用的分支项（items 为空）",
            blocking=1,
            evidences={"instance_count": 0},
            details={"over": over},
        )

    max_branches = max(1, _as_int(rc.cfg("max_branches"), 32))
    truncated = len(raw_items) > max_branches
    kept = raw_items[:max_branches]

    template = str(rc.cfg("key_template") or "b{index}")
    seen: dict[str, int] = {}
    branches: list[dict[str, Any]] = []
    for index, item in enumerate(kept, start=1):
        payload = dict(item) if isinstance(item, dict) else {"value": item}
        key = _render_branch_key(template, index, payload, seen)
        branches.append(
            {"index": index, "key": key, "payload": _safe_json(payload)}
        )

    keys = [branch["key"] for branch in branches]
    evidences = {
        "instance_count": len(branches),
        "branch_keys": keys,
        "truncated": truncated,
        "over": over,
    }
    details: dict[str, Any] = {
        "branches": branches,
        "over": over,
        "max_branches": max_branches,
        "source_count": len(raw_items),
    }
    if truncated:
        details["truncated"] = True
    if not branches:
        details["empty"] = True

    return RoleResult(
        verdict="pass",
        summary=f"展开 {len(branches)} 路分支" + ("（已截断）" if truncated else ""),
        route=keys,  # type: ignore[arg-type]  # 并行分支允许多目标
        evidences=evidences,
        metrics={"branches": float(len(branches))},
        details=details,
    )


# ---------------- 汇合：join ----------------
async def join_handler(rc: RoleContext) -> RoleResult:
    """多路进来的栅栏：只判“到齐没有”，完全不改数据。

    与 ``merger`` 的区别：merger 一定产出合并结果；join 满足条件就放行，
    不满足就 ``wait``（让编排器等，而不是报错）。
    """
    branches = rc.cfg("branches")
    if branches is None:
        branches = (rc.extra or {}).get("branches")

    expected_keys: list[str] = []
    expect = 0
    if isinstance(branches, (list, tuple)):
        expected_keys = [str(item) for item in branches]
        expect = len(expected_keys)
    elif branches is not None:
        numeric = _as_int(branches, -1)
        expect = numeric if numeric >= 0 else _as_int(rc.cfg("expect"), 0)
    else:
        expect = _as_int(rc.cfg("expect"), 0)

    raw_done = (rc.extra or {}).get("completed_branches")
    if raw_done is None:
        raw_done = rc.cfg("completed")
    if raw_done is None:
        raw_done = 0

    done_keys: list[str] = []
    if isinstance(raw_done, (list, tuple, set)):
        for item in raw_done:
            if isinstance(item, dict):
                key = item.get("key") or item.get("node_key") or item.get("source")
                if key:
                    done_keys.append(str(key))
            elif item is not None:
                done_keys.append(str(item))
        done_count = len(done_keys)
    else:
        done_count = max(0, _as_int(raw_done, 0))

    if expected_keys:
        if done_keys:
            missing = [key for key in expected_keys if key not in done_keys]
        elif done_count > 0:
            # 只给了完成数量没给 key：按顺序推断前 done_count 路已回，只报真正缺口，
            # 避免 summary 写「已完成 1 / 期望 2」而 missing 却列了两路自相矛盾。
            missing = expected_keys[done_count:]
        else:
            missing = list(expected_keys)
    else:
        missing = [f"branch[{index}]" for index in range(done_count, max(expect, 0))]

    mode = str(rc.cfg("mode") or "all").strip().lower()
    quorum = max(1, _as_int(rc.cfg("quorum"), 1))
    if mode == "all":
        satisfied = done_count >= expect
    elif mode == "any":
        satisfied = done_count >= 1
    elif mode == "quorum":
        satisfied = done_count >= quorum
    else:
        return RoleResult(
            verdict="fail",
            summary=f"未知汇合模式 {mode}：只支持 all / any / quorum",
            blocking=1,
            details={"mode": mode},
        )

    evidences = {
        "expect": expect,
        "completed": done_count,
        "missing": missing,
        "mode": mode,
        "completed_keys": done_keys,
    }
    details: dict[str, Any] = {
        "expect": expect,
        "completed": done_count,
        "missing": missing,
        "mode": mode,
        "quorum": quorum if mode == "quorum" else None,
    }

    if not satisfied:
        threshold = expect if mode == "all" else (1 if mode == "any" else quorum)
        return RoleResult(
            verdict="wait",
            summary=f"已完成 {done_count} / 期望 {expect}（{mode}）",
            evidences=evidences,
            details={
                **details,
                "threshold": threshold,
                "needs": f"还缺 {max(0, threshold - done_count)} 路分支",
            },
        )
    return RoleResult(
        verdict="pass",
        summary=f"汇合完成：{done_count} / {expect}（{mode}）",
        evidences=evidences,
        metrics={"completed": float(done_count), "expect": float(expect)},
        details=details,
    )


# ---------------- 归并：merger ----------------
def _payload_text(item: Any) -> str:
    """把一路输入归一成文本：优先 text → payload → value，其余按 JSON 展开。"""
    if isinstance(item, dict):
        for key in ("text", "payload", "value", "result"):
            if key in item and item[key] is not None:
                return _text(item[key])
        return _text({key: value for key, value in item.items() if key != "source"})
    return _text(item)


def _payload_fields(item: Any) -> dict | None:
    """尽力从一路输入里取出结构化字段，用于 union_fields。"""
    if isinstance(item, dict):
        for key in ("fields", "data", "payload", "value"):
            inner = item.get(key)
            if isinstance(inner, dict):
                return dict(inner)
        rest = {key: value for key, value in item.items() if key not in ("source", "text")}
        if rest:
            return rest
        return None
    if isinstance(item, str):
        text = item.strip()
        if text.startswith("{") and text.endswith("}"):
            try:
                parsed = json.loads(text)
            except (TypeError, ValueError):
                return None
            return dict(parsed) if isinstance(parsed, dict) else None
    return None


async def merger_handler(rc: RoleContext) -> RoleResult:
    """把多路产出合成一份：concat / dedupe / union_fields / vote。

    与 ``join`` 的区别：join 只判闸，merger 一定产出 ``details["merged"]``——
    它是会改数据的（去重、取并集、投票），冲突字段必须留下清单。
    """
    raw = rc.cfg("inputs")
    if raw is None:
        raw = rc.cfg("payloads")
    if isinstance(raw, dict):
        rows: list[Any] = [raw]
    elif isinstance(raw, (list, tuple)):
        rows = list(raw)
    else:
        rows = []

    if not rows:
        return RoleResult(
            verdict="fail",
            summary="合并没有输入（inputs / payloads 为空）",
            blocking=1,
            details={"strategy": rc.cfg("strategy")},
        )

    sources: list[str] = []
    texts: list[str] = []
    for index, item in enumerate(rows, start=1):
        source = ""
        if isinstance(item, dict):
            source = str(item.get("source") or item.get("from") or "").strip()
        sources.append(source or f"#{index}")
        texts.append(_payload_text(item))

    strategy = str(rc.cfg("strategy") or "concat").strip().lower()
    conflicts: list[dict[str, Any]] = []
    degraded = ""

    if strategy == "concat":
        merged: Any = "\n---\n".join(text for text in texts if text.strip())
    elif strategy == "dedupe":
        seen_lines: set[str] = set()
        kept_lines: list[str] = []
        for text in texts:
            for line in text.splitlines():
                stripped = line.strip()
                if not stripped or stripped in seen_lines:
                    continue
                seen_lines.add(stripped)
                kept_lines.append(stripped)
        merged = "\n".join(kept_lines)
    elif strategy == "union_fields":
        union: dict[str, Any] = {}
        merged_any = False
        for item in rows:
            fields = _payload_fields(item)
            if not fields:
                continue
            merged_any = True
            for key, value in fields.items():
                name = str(key)
                if name not in union:
                    union[name] = value
                elif not _equal(union[name], value):
                    conflicts.append({"field": name, "kept": _safe_json(union[name]),
                                      "dropped": _safe_json(value)})
        if merged_any:
            merged = json.dumps(union, ensure_ascii=False, indent=2, default=str)
        else:
            merged = "\n---\n".join(text for text in texts if text.strip())
            degraded = "union_fields 的输入不是结构化字段，已退回文本拼接"
    elif strategy == "vote":
        tally: dict[str, int] = {}
        order: list[str] = []
        for text in texts:
            key = text.strip()
            if not key:
                continue
            if key not in tally:
                tally[key] = 0
                order.append(key)
            tally[key] += 1
        if not tally:
            return RoleResult(
                verdict="fail",
                summary="投票合并没有非空输入",
                blocking=1,
                details={"strategy": strategy, "sources": sources},
            )
        # 票数最高优先；平票取先出现的那个，保证结果可复现。
        winner = max(order, key=lambda item: (tally[item], -order.index(item)))
        merged = winner
        dropped = {key: tally[key] for key in order if key != winner}
        conflicts = [
            {"field": "vote", "kept": winner, "dropped": dropped}
        ] if dropped else []
    else:
        return RoleResult(
            verdict="fail",
            summary=f"未知合并策略 {strategy}：只支持 concat / dedupe / union_fields / vote",
            blocking=1,
            details={"strategy": strategy},
        )

    merged_text = _text(merged)
    merged_text, truncated = _truncate(merged_text)
    details: dict[str, Any] = {
        "merged": merged_text,
        "merged_len": len(merged_text),
        "strategy": strategy,
        "sources": sources,
        "input_count": len(rows),
    }
    if truncated:
        details["truncated"] = True
    if conflicts:
        details["conflicts"] = conflicts[:20]
    if degraded:
        details["degraded"] = degraded

    evidences = {
        "merged_from": sources,
        "strategy": strategy,
        "merged_len": len(merged_text),
        "conflicts": len(conflicts),
        "truncated": truncated,
    }
    return RoleResult(
        verdict="pass",
        summary=f"已按 {strategy} 合并 {len(rows)} 路输入（{len(merged_text)} 字）",
        evidences=evidences,
        metrics={"merged_len": float(len(merged_text)), "inputs": float(len(rows))},
        details=details,
    )


# ---------------- 循环：loop ----------------
def _loop_condition(rc: RoleContext, condition: Any) -> bool:
    """退出条件求值：支持 "always" / bool / {"field","op","value"}。"""
    if condition is None:
        return False
    if isinstance(condition, dict):
        field = str(condition.get("field") or "").strip()
        if not field:
            return False
        observed = _dig(_input_view(rc), field)
        return _compare(observed, str(condition.get("op") or "truthy"), condition.get("value"))
    if isinstance(condition, str):
        text = condition.strip().lower()
        if text == "always":
            return True
        if text in ("never", ""):
            return False
        # 字符串条件按真值处理：非空即视为成立。
        return _truthy(text)
    return _truthy(condition)


async def loop_handler(rc: RoleContext) -> RoleResult:
    """循环控制：每轮只回答“再跑一轮”还是“退出”。

    退出条件三条，优先级从高到低：
    1. ``condition`` 成立 → 退出（去 ``exit_to``，可为空=结束）；
    2. ``iteration + 1 >= max_iterations`` → 退出并置 ``exhausted``；
    3. 否则继续（必须给 ``body_to``，否则是本节点的配置错误）。

    本节点不改图，也不判断“有没有进展”—— 进度判断交给上游 gate/supervisor。
    """
    max_iterations = max(1, _as_int(rc.cfg("max_iterations"), 5))
    iteration = _as_int(rc.cfg("iteration"), _as_int((rc.extra or {}).get("iteration"), 0))
    iteration = max(0, iteration)

    body_to = str(rc.cfg("body_to") or "").strip() or None
    exit_to = str(rc.cfg("exit_to") or "").strip() or None
    condition = rc.cfg("condition")

    stop_reason = ""
    exhausted = False
    if _loop_condition(rc, condition):
        stop_reason = "condition_met"
    elif iteration + 1 >= max_iterations:
        stop_reason = "max_iterations"
        exhausted = True
    else:
        stop_reason = "continue"

    details: dict[str, Any] = {
        "iteration": iteration,
        "next_iteration": iteration + 1,
        "max_iterations": max_iterations,
        "stop_reason": stop_reason,
        # 始终落一个布尔，下游编排器不必判断键是否存在。
        "exhausted": exhausted,
        "body_to": body_to,
        "exit_to": exit_to,
        "condition": _safe_json(condition),
    }

    if stop_reason == "continue":
        if not body_to:
            return RoleResult(
                verdict="fail",
                summary="循环没有指定 body_to，无法进入下一轮",
                blocking=1,
                evidences={"iteration": iteration, "exhausted": False, "route": None},
                details={**details, "hint": "配置 body_to（循环体入口）或补一个必然成立的退出条件"},
            )
        return RoleResult(
            verdict="pass",
            summary=f"循环继续：第 {iteration + 1} / {max_iterations} 轮",
            route=body_to,
            evidences={"iteration": iteration, "exhausted": False, "route": body_to,
                        "stop_reason": stop_reason},
            metrics={"iteration": float(iteration)},
            details=details,
        )

    if exhausted:
        summary = f"循环达到上限 {max_iterations} 轮，强制退出"
    else:
        summary = f"循环在第 {iteration} 轮满足退出条件"
    return RoleResult(
        verdict="pass",
        summary=summary if exit_to else summary + "（结束）",
        route=exit_to,
        evidences={"iteration": iteration, "exhausted": exhausted, "route": exit_to,
                    "stop_reason": stop_reason},
        metrics={"iteration": float(iteration), "exhausted": 1.0 if exhausted else 0.0},
        details=details,
    )


# ---------------- 调度：supervisor ----------------
def _worker_keys(raw: Any) -> list[str]:
    """把 candidates 归一成 key 列表：字符串/逗号串/dict/对象列表都吃。"""
    if isinstance(raw, str):
        return [part.strip() for part in raw.split(",") if part.strip()]
    if isinstance(raw, dict):
        return [str(key) for key in raw.keys()]
    keys: list[str] = []
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, dict):
                key = (
                    item.get("key")
                    or item.get("node_key")
                    or item.get("role_key")
                    or item.get("name")
                )
            else:
                key = item
            if key:
                keys.append(str(key))
    return keys


async def supervisor_handler(rc: RoleContext) -> RoleResult:
    """边看边派：让评审模型判断完成度，再把返工目标映射回候选 worker。

    只派活、不判定质量（质量结论来自 ``_run_review``）。无交集时不能假装收工：
    评审仍阻塞就 ``wait`` 并说明还缺什么。
    """
    candidates = _worker_keys(rc.cfg("candidates"))
    if not candidates:
        return RoleResult(
            verdict="fail",
            summary="监督者没有可派的 worker（candidates 为空）",
            blocking=1,
            details={"hint": "配置 candidates，例如 [\"dev\", \"backend\", \"frontend\"]"},
        )
    objective = str(rc.cfg("objective") or "").strip()
    if not objective:
        return RoleResult(
            verdict="fail",
            summary="监督者缺少 objective，无法判断该派给谁",
            blocking=1,
            evidences={"candidates": candidates},
            details={"hint": "配置 objective（这一阶段要达成的目标）"},
        )

    from app.engine import runners as R

    try:
        data = await R._run_review(rc.node)
    except R.NodeFailure as exc:
        return RoleResult(
            verdict="fail",
            summary=f"监督者取不到评审结论：{exc}",
            blocking=1,
            evidences={"candidates": candidates},
            details={"objective": objective, "fatal": bool(getattr(exc, "fatal", False))},
        )

    verdict = str(data.get("verdict") or "").strip().lower()
    targets = [str(item) for item in (data.get("targets") or [])]
    chosen = [item for item in targets if item in candidates]
    remaining = [item for item in candidates if item not in chosen]

    evidences = {
        "candidates": candidates,
        "chosen": chosen,
        "remaining": remaining,
        "review_verdict": verdict,
        "review_summary": str(data.get("summary") or "")[:400],
    }
    details: dict[str, Any] = {
        "objective": objective[:400],
        "targets": targets,
        "issues": data.get("issues"),
        "blocking": data.get("blocking"),
    }

    if chosen:
        route: Any = chosen[0] if len(chosen) == 1 else chosen
        return RoleResult(
            verdict="pass",
            summary=f"派活给 {', '.join(chosen)}（评审 {verdict or '未知'}）",
            route=route,
            targets=chosen,
            evidences=evidences,
            metrics={"chosen": float(len(chosen)), "remaining": float(len(remaining))},
            details=details,
        )

    if verdict == "pass":
        details["needs"] = ""
        return RoleResult(
            verdict="pass",
            summary="评审通过，无需再派活",
            route=None,
            evidences=evidences,
            details=details,
        )

    if targets:
        needs = f"评审要求返工 {', '.join(targets[:8])}，但这些目标都不在候选 worker 里"
    else:
        needs = "评审阻塞但没有给出返工目标，需要人工指派"
    return RoleResult(
        verdict="wait",
        summary=f"暂无可派的返工目标（{needs}）",
        evidences=evidences,
        details={**details, "needs": needs},
    )


# ---------------- 子流程：subflow ----------------
async def subflow_handler(rc: RoleContext) -> RoleResult:
    """子图入口：只做交接描述与可达性校验，真正展开由外部编排工具负责。

    校验一项：给了 ``entry_node`` 就必须在本 run 里真实存在（否则交接出去也跑不起来）。
    """
    name = str(rc.cfg("subflow") or "").strip()
    if not name:
        return RoleResult(
            verdict="fail",
            summary="缺少 subflow 配置",
            blocking=1,
            details={"hint": "配置 subflow（子图名或 key）"},
        )

    raw_inputs = rc.cfg("inputs")
    inputs = dict(raw_inputs) if isinstance(raw_inputs, dict) else {}
    entry = str(rc.cfg("entry_node") or "").strip()
    entry_exists: bool | None = None

    if entry:
        row = support.node_by_key(rc.run_id, entry)
        entry_exists = row is not None
        if not entry_exists:
            return RoleResult(
                verdict="fail",
                summary=f"子流程入口节点 {entry} 不在本 run 中",
                blocking=1,
                evidences={"subflow": name, "inputs": inputs, "entry_node": entry,
                            "entry_exists": False},
                details={"subflow": name, "inputs": inputs, "entry_node": entry},
            )

    evidences = {
        "subflow": name,
        "inputs": inputs,
        "entry_node": entry or None,
        "entry_exists": entry_exists,
    }
    details: dict[str, Any] = {
        "subflow": name,
        "inputs": inputs,
        "entry_node": entry or None,
        "handoff": {
            "subflow": name,
            "inputs": inputs,
            "entry_node": entry or None,
            "expanded_by": "外部编排工具",
        },
    }
    return RoleResult(
        verdict="pass",
        summary=f"子流程 {name} 交接就绪" + (f"，入口 {entry}" if entry else "（未指定入口节点）"),
        route=entry or None,
        evidences=evidences,
        metrics={"inputs": float(len(inputs))},
        details=details,
    )


# ---------------- 注册表 ----------------
HANDLERS: dict[str, Handler] = {
    "start": start_handler,
    "end": end_handler,
    "pass": pass_handler,
    "route": route_handler,
    "decision_mode": decision_mode_handler,
    "fanout": fanout_handler,
    "join": join_handler,
    "merger": merger_handler,
    "loop": loop_handler,
    "supervisor": supervisor_handler,
    "subflow": subflow_handler,
}
