"""评审类角色处理器：critic / jqa_audit / junior_qa / senior_qa / sqa_reviewer / arbiter / debate / review_meeting。

设计原则（与 ``roles.spec`` 的分层一致）：

1. **评审必须真评审**：需要模型判定的角色一律复用 ``runners._run_review`` 这条既有回路，
   不在这里重拼提示词、不在这里开模型会话；角色专属的评审侧重只作为"这一轮看什么"的
   附加说明注入（写进 config，同时作为评审反馈传给回路），判定逻辑仍然走同一条链路。
2. **能确定性判的就不问模型**：``jqa_audit`` 的三态审计、``sqa_reviewer`` 的流程一致性、
   ``arbiter`` 的争议归并全部是纯确定性代码，跑得便宜、结论可复现。
3. **三个 QA 是三层，不是三份一样的实现**：
   - ``jqa_audit``：不看代码，只对齐"声明的完成"与"证据显示的完成"，产出审计表；
   - ``junior_qa``：看用例过没过（事实层），只给 pass/fail，不给 block；
   - ``senior_qa``：看风险排序（判断层），零风险结论视为未评审。
4. **结论、证据、走向分离**：handler 只 ``return RoleResult``，不写工件、不改节点状态；
   留痕走 ``rc.emit("node_log", ...)``。

关于 ``_run_review`` 的返回结构：它返回的 ``issues`` 是**计数**，完整问题清单落在这个节点
数据库行的 ``config_json["review"]["issues"]`` 里。因此本模块统一用 ``_issues_from``
取清单（返回里是列表就直接用，是计数就回读节点配置），避免"评审跑完了却拿不到问题"。
"""

from __future__ import annotations

import copy
import dataclasses
import json
import re
from typing import Any, Awaitable, Callable

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleError, RoleResult

Handler = Callable[[RoleContext], Awaitable[RoleResult]]

# ---------------- 常量 ----------------
# 严重度排序：数值越大越严重，用于排序与加权。
_SEVERITY_ORDER: dict[str, int] = {"blocker": 3, "major": 2, "minor": 1}
_SEVERITY_CN: dict[str, str] = {"blocker": "阻塞", "major": "重要", "minor": "次要"}
# 仲裁里"立场"的说法：把 pass/block 翻译成人话，写进裁决理由里。
_STANCE_CN: dict[str, str] = {"block": "驳回", "pass": "通过", "unknown": "未表态"}
# sqa 评分扣分权重：阻塞扣 25，重要扣 10（次要只记账，不扣分——否则分数会被噪声淹没）。
_SCORE_PENALTY: dict[str, int] = {"blocker": 25, "major": 10, "minor": 0}

# "可执行建议"的三种落点：文件名、章节号/行号、任务号或用例号。三者都不含即视为不可执行。
_FILE_RE = re.compile(
    r"[\w./\\-]+\.(?:py|pyi|ts|tsx|js|jsx|mjs|md|json|ya?ml|toml|ini|cfg|css|scss|html|"
    r"sql|sh|ps1|bat|go|rs|java|kt|swift|rb|php|c|h|cpp|hpp)\b",
    re.I,
)
_SECTION_RE = re.compile(
    r"(?:§\s*\d+(?:\.\d+)*|\b\d+\.\d+(?:\.\d+)*\b|第\s*\d+\s*[章节条]|第\s*\d+\s*行|\bL\d+\b)"
)
_UID_RE = re.compile(r"\b(?:T|TC|AC|R|D)[-._]?\d+(?:\.\d+)*\b")
_BLOCKER_KEY_MAX = 220

# 各角色的"这一轮看什么"。它不进判定逻辑，只用来把不同角色的评审侧重讲给模型听，
# 让同一份工件在三个 QA 眼里真的呈现三种层次。
_FOCUS_CRITIC = (
    "以 rubric 批判视角评审：每条结论必须指到文件、章节或任务号；"
    "给不出可执行落点的意见降级为 minor，不要用它拦流程。"
)
_FOCUS_JUNIOR = (
    "只做用例判定：主路径与边界用例过没过；失败必须给出可复现的输入/命令/期望，"
    "不要猜测实现意图，也不要给架构级建议。"
)
_FOCUS_SENIOR = (
    "只找初级 QA 找不到的风险：并发、边界、失败恢复、数据一致性、可观测性；"
    "必须给出风险排序（哪里最可能先坏），零风险的结论视为未评审。"
)
_FOCUS_SQA = (
    "软件质量视角：可维护性、可测试性、契约稳定性、文档与流程一致性；"
    "评分必须落到具体证据（文件/章节/用例），评分与阻断项分开给。"
)
_FOCUS_MEETING = (
    "评审会：每个视角给一句结论与关键意见，最后产出可执行行动项"
    "（谁、做什么、怎么算完成）；没有行动项的会等于没开。"
)

# 工作区扫描时跳过的目录：这些是依赖/产物，不是交付证据。
_SKIP_DIRS = frozenset(
    {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build",
     ".pytest_cache", ".mypy_cache", ".idea", "target", ".next", "coverage"}
)
_SCAN_LIMIT = 3000


# ---------------- 通用小工具 ----------------
def _text(value: Any, limit: int = 800) -> str:
    return str(value or "").strip()[:limit]


def _severity(raw: Any) -> str:
    """把模型可能写歪的严重度收敛到 blocker / major / minor 三档。"""
    value = str(raw or "minor").strip().lower()
    aliases = {
        "blocking": "blocker", "critical": "blocker", "fatal": "blocker", "p0": "blocker",
        "high": "major", "p1": "major", "error": "major",
        "low": "minor", "info": "minor", "trivial": "minor", "p2": "minor", "p3": "minor",
    }
    value = aliases.get(value, value)
    return value if value in _SEVERITY_ORDER else "minor"


def _normalize_issue(raw: Any) -> dict:
    """把一条问题收敛成固定结构，后续所有角色共用同一套字段。"""
    if not isinstance(raw, dict):
        return {
            "severity": "minor", "task_uid": "", "file": "",
            "message": _text(raw), "suggestion": "",
        }
    return {
        "severity": _severity(raw.get("severity")),
        "task_uid": _text(raw.get("task_uid"), 40).upper(),
        "file": _text(raw.get("file"), 240),
        "message": _text(raw.get("message")),
        "suggestion": _text(raw.get("suggestion")),
    }


def _refs(text: str) -> list[str]:
    """抽出文本里所有"可定位的落点"：文件名、章节/行号、任务/用例号。"""
    found: list[str] = []
    for regex in (_FILE_RE, _SECTION_RE, _UID_RE):
        found.extend(match.group(0) for match in regex.finditer(text or ""))
    return list(dict.fromkeys(found))


def _is_actionable(text: str) -> bool:
    """建议是否可执行：不含任何可定位落点的建议，落地时没人知道该改哪。"""
    return bool(_refs(text))


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys([value for value in values if value]))


def _as_int(value: Any, default: int) -> int:
    """配置里的数字可能是字符串：解析失败就用默认值，不让一个手滑的 config 炸掉节点。"""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


# ---------------- 任务视图 ----------------
def _task_cases(task: dict) -> list[str]:
    """任务声明的验收/测试用例条目，统一成字符串列表（兼容 dict 形态）。"""
    raw = task.get("test_cases_json") or task.get("test_cases") or []
    if isinstance(raw, str):
        raw = [raw]
    cases: list[str] = []
    for item in raw or []:
        if isinstance(item, dict):
            cases.append(_text(item.get("id") or item.get("case") or json.dumps(item, ensure_ascii=False), 400))
        else:
            cases.append(_text(item, 400))
    return [case for case in cases if case]


def _task_role(task: dict) -> str:
    """任务归属角色：优先 assignee_json.role_key，其次列上的 role_key，最后兜底 dev。"""
    assignee = task.get("assignee_json") or {}
    if isinstance(assignee, str):
        try:
            assignee = json.loads(assignee)
        except (TypeError, ValueError):
            assignee = {}
    if isinstance(assignee, dict) and assignee.get("role_key"):
        return str(assignee["role_key"])
    return str(task.get("role_key") or "dev")


def _task_index(tasks: list[dict]) -> dict[str, dict]:
    """任务号索引：统一大写，避免 ``t1`` 与 ``T1`` 在返工归属上对不上。"""
    return {str(task.get("task_uid")).upper(): task for task in tasks if task.get("task_uid")}


def _blocker_key(issue: dict) -> str:
    """去重键：同一个文件上的同一条问题，在下一轮不该算"新论据"。

    归一化会吃掉空白与标点，避免模型换了个标点就被当成新论据、把辩论拖到轮次上限。
    """
    message = re.sub(r"[\s，。；、,.;:!?！？\"'（）()【】\[\]]+", "", str(issue.get("message") or ""))
    return f"{issue.get('file') or ''}::{message}"[:_BLOCKER_KEY_MAX]


# ---------------- 评审回路复用 ----------------
def _node_copy(rc: RoleContext, config: dict, focus: str = "") -> Any:
    """造一个节点副本用于调用评审回路。

    只改副本：``rc.node`` 本身一个字段都不动。``config`` 里放角色专属的评审配置
    （轮次、rubric、侧重），``feedback`` 里追加"这一轮看什么"——``_run_review`` 会把
    feedback 拼进用户提示，因此这段说明真的会送到模型面前，而不是只躺在配置里。
    """
    base_feedback = str(getattr(rc.node, "feedback", "") or "").strip()
    if focus:
        feedback = (base_feedback + "\n\n" if base_feedback else "") + f"评审侧重：{focus}"
    else:
        feedback = getattr(rc.node, "feedback", None)
    try:
        return dataclasses.replace(rc.node, config=config, feedback=feedback)
    except (TypeError, ValueError):  # 节点不是 dataclass 时的兜底：浅拷贝后只改副本
        node = copy.copy(rc.node)
        node.config = config
        node.feedback = feedback
        return node


def _issues_from(data: dict | None, rc: RoleContext) -> list[dict]:
    """取完整问题清单。

    ``_run_review`` 的返回值里 ``issues`` 是计数；清单写在节点行的
    ``config_json["review"]["issues"]``。两种形态都兼容，避免上游改结构时这里静默丢问题。
    """
    raw = (data or {}).get("issues")
    if isinstance(raw, list):
        return [_normalize_issue(item) for item in raw if isinstance(item, dict)]
    row = support.node_by_key(rc.run_id, rc.node_key) or {}
    config = row.get("config_json") or row.get("config") or {}
    if isinstance(config, str):
        try:
            config = json.loads(config)
        except (TypeError, ValueError):
            config = {}
    report = (config or {}).get("review") or {}
    raw = report.get("issues") if isinstance(report, dict) else None
    if not isinstance(raw, list):
        return []
    return [_normalize_issue(item) for item in raw if isinstance(item, dict)]


async def _call_review(
    rc: RoleContext, *, focus: str = "", **overrides: Any
) -> tuple[dict | None, list[dict], str]:
    """调一次既有评审回路，返回（原始结论, 问题清单, 错误文本）。

    错误不在这里转 RoleResult：各角色的失败语义不同（critic 是 block，junior 是 fail），
    交给调用方决定怎么记账。只吞 ``NodeFailure``——预算超限、取消之类的控制流异常
    必须继续往上抛，否则编排器会以为节点正常结束。
    """
    from app.engine import runners as R  # 延迟导入：handlers 与 runners 互不拖累导入期

    config = dict(rc.config)
    if focus:
        config["review_focus"] = focus
    config.update({key: value for key, value in overrides.items() if value is not None})
    node = _node_copy(rc, config, focus)
    try:
        data = await R._run_review(node)
    except R.NodeFailure as exc:
        return None, [], _text(exc, 500)
    except RoleError as exc:  # 角色/挂载层面的错误同样记成"这次评审没跑成"
        return None, [], _text(exc, 500)
    issues = _issues_from(data, rc)
    return data, issues, ""


def _fail(
    summary: str,
    *,
    blocking: int = 0,
    targets: list[str] | None = None,
    evidences: dict | None = None,
    metrics: dict | None = None,
    details: dict | None = None,
) -> RoleResult:
    return RoleResult(
        verdict="fail",
        summary=summary,
        blocking=int(blocking),
        targets=list(targets or []),
        evidences=dict(evidences or {}),
        metrics=dict(metrics or {}),
        details=dict(details or {}),
    )


def _by_severity(issues: list[dict]) -> dict[str, int]:
    counts = {"blocker": 0, "major": 0, "minor": 0}
    for issue in issues:
        counts[issue["severity"]] = counts.get(issue["severity"], 0) + 1
    return counts


def _targets_of(issues: list[dict], severities: tuple[str, ...]) -> list[str]:
    return _unique([
        issue["task_uid"] for issue in issues
        if issue["severity"] in severities and issue["task_uid"]
    ])


# ==================== 1. critic：rubric 批判 ====================
async def critic_handler(rc: RoleContext) -> RoleResult:
    """批判评审（rubric）：结论 + 分级问题 + 可执行建议。

    - 调 ``_run_review`` 拿到问题清单；
    - ``blocker`` 的 ``suggestion`` 为空或不可执行（不含文件/章节/任务号）→ 降级为 minor，
      计入 ``details["downgraded"]``——"我觉得不行"不能拦流程；
    - 仍有 blocker → block 并指向对应任务；否则 pass。
    """
    data, issues, error = await _call_review(
        rc, focus=_FOCUS_CRITIC,
        rubric=rc.cfg("rubric", ""), target_artifact=rc.cfg("target_artifact", ""),
    )
    if error:
        return _fail(f"批判评审未完成：{error}", details={"error": error})

    downgraded: list[dict] = []
    kept: list[dict] = []
    for issue in issues:
        if issue["severity"] == "blocker" and not _is_actionable(issue["suggestion"]):
            downgraded.append({
                "task_uid": issue["task_uid"], "file": issue["file"],
                "message": issue["message"],
                "reason": "建议为空或没有可执行落点（文件/章节/任务号）",
            })
            kept.append({**issue, "severity": "minor", "downgraded_from": "blocker"})
        else:
            kept.append(issue)

    counts = _by_severity(kept)
    blockers = [issue for issue in kept if issue["severity"] == "blocker"]
    targets = _targets_of(kept, ("blocker",))
    verdict = "block" if blockers else "pass"
    summary = (
        f"批判评审{'阻塞' if blockers else '通过'}：{len(kept)} 条问题（阻塞 {counts['blocker']}"
        f" / 重要 {counts['major']} / 次要 {counts['minor']}），降级 {len(downgraded)} 条"
    )
    if downgraded:
        await rc.emit("node_log", {
            "level": "warn",
            "message": f"critic 把 {len(downgraded)} 条不可执行的 blocker 降级为 minor",
            "downgraded": [item["message"][:120] for item in downgraded[:5]],
        })

    return RoleResult(
        verdict=verdict,
        summary=summary,
        blocking=len(blockers),
        targets=targets,
        evidences={
            "verdict": verdict,
            "summary": _text((data or {}).get("summary"), 1500),
            "issues": kept,
            "blocking": len(blockers),
            "downgraded": downgraded,
        },
        metrics={
            "issues": float(len(kept)),
            "blocking": float(len(blockers)),
            "downgraded": float(len(downgraded)),
        },
        details={
            "downgraded": len(downgraded),
            "downgraded_items": downgraded,
            "by_severity": counts,
        },
    )


# ==================== 2. jqa_audit：三态审计（纯确定性） ====================
def _workspace_hits(run_id: str, needles: list[str], limit: int = 20) -> list[str]:
    """在工作区里按文件名找"同名/同号"的证据文件（测试文件、用例脚本等）。"""
    root = support.workspace(run_id)
    hits: list[str] = []
    if not root.exists():
        return hits
    wanted = [needle.lower() for needle in needles if needle and len(needle) >= 2]
    if not wanted:
        return hits
    # 用词边界收口：任务号 T1 不该命中 unit1.py 这种"碰巧含 t1"的文件名。
    pattern = re.compile(
        "|".join(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])" for needle in wanted),
        re.I,
    )
    scanned = 0
    try:
        for path in root.rglob("*"):
            if scanned >= _SCAN_LIMIT or len(hits) >= limit:
                break
            try:
                rel_parts = path.relative_to(root).parts
            except ValueError:
                continue
            if any(part in _SKIP_DIRS for part in rel_parts):
                continue
            try:
                if not path.is_file():
                    continue
            except OSError:
                continue
            scanned += 1
            if pattern.search(path.name):
                hits.append("/".join(rel_parts))
    except OSError:
        return hits
    return hits


def _ids_in(text: str) -> set[str]:
    """文本里出现过的编号集合（与 ``support.trace_ids`` 同一种归一化）。"""
    ids: set[str] = set()
    for found in support.trace_ids(text, prefixes=("R", "D", "T", "TC", "AC", "CASE")).values():
        ids.update(found)
    return ids


def _audit_state(task: dict, *, has_ref: bool, has_file: bool, has_design: bool) -> tuple[str, str]:
    """三态判定的唯一入口：先把"凭什么算有证据"写死，再谈嫌疑。

    - 有证据：任务已结算 + 测试工件/文件能对上号 + 设计章节可回指；
    - 无证据：已结算但三条线索全无（假完成），或压根没结算也没任何线索；
    - 证据不足：介于两者之间（比如只有设计章节、或只有零散测试文件）。
    """
    done = str(task.get("status") or "") == "done"
    strong = has_ref or has_file
    if done and strong and has_design:
        return "有证据", "任务已结算，且测试工件/文件与设计章节均可回指"
    if done and not strong and not has_design:
        return "无证据", "任务声称完成，但测试工件、测试文件与设计章节三者全无"
    if not done and not strong and not has_design:
        # 没结算又没线索是"还没干"，不是"假完成"：只记证据不足，避免把正常进度误判成造假。
        return "证据不足", f"任务未结算（status={task.get('status') or 'pending'}），也还没有测试或设计线索"
    missing: list[str] = []
    if not strong:
        missing.append("测试证据")
    if not has_design:
        missing.append("设计章节")
    if not done:
        missing.append("结算状态")
    return "证据不足", "缺少" + "、".join(missing)


async def jqa_audit_handler(rc: RoleContext) -> RoleResult:
    """JQA 审计（ac，不调模型）：把"声明的完成"与"证据显示的完成"逐条对齐。

    每条任务查三件事：①是否 ``status == "done"``；②``test_cases_json`` 的编号是否出现在
    ``test`` 工件里、或工作区有同名/同号的测试文件；③是否声明了 ``design_section``。
    三态落一张 ``audit_table``；``无证据`` 有任何一条 → fail（假完成嫌疑）。
    """
    tasks = list(rc.tasks)
    if not tasks:
        return _fail("没有可审计的任务：空任务集的审计等于没审", evidences={"audit_table": []})

    test_text = support.artifact_text(rc.run_id, "test")
    test_ids = _ids_in(test_text)
    rows: list[dict] = []
    counts = {"有证据": 0, "证据不足": 0, "无证据": 0}
    fake_done: list[str] = []
    unreferenced: list[str] = []
    missing_design: list[str] = []

    for task in tasks:
        uid = str(task.get("task_uid") or "")
        cases = _task_cases(task)
        case_ids = _unique([ident for case in cases for ident in _ids_in(case)])
        matched = [ident for ident in case_ids if ident in test_ids]
        # 编号归一化会吃掉分隔符，原文匹配再兜一层，避免 "TC-03" 对不上 "TC03"。
        for case in cases:
            if case and case in test_text and case not in matched:
                matched.append(case)
        file_hits = _workspace_hits(rc.run_id, [uid] + case_ids + [uid.replace("_", "-")])
        has_design = bool(str(task.get("design_section") or "").strip())
        state, reason = _audit_state(
            task, has_ref=bool(matched), has_file=bool(file_hits), has_design=has_design
        )
        counts[state] += 1
        if state == "无证据" and str(task.get("status") or "") == "done":
            fake_done.append(uid)
        if not has_design:
            missing_design.append(uid)
        for ident in case_ids:
            if ident not in test_ids and ident not in unreferenced:
                unreferenced.append(ident)
        rows.append({
            "task_uid": uid,
            "title": _text(task.get("title"), 120),
            "status": str(task.get("status") or ""),
            "design_section": str(task.get("design_section") or ""),
            "state": state,
            "reason": reason,
            "test_ids": case_ids,
            "matched_test_ids": matched,
            "test_files": file_hits,
        })

    blocking = counts["无证据"]
    verdict = "fail" if blocking else "pass"
    summary = (
        f"审计 {len(rows)} 条任务：有证据 {counts['有证据']} / 证据不足 {counts['证据不足']}"
        f" / 无证据 {counts['无证据']}"
        + (f"（其中假完成嫌疑 {len(fake_done)} 条）" if fake_done else "")
    )
    if blocking:
        await rc.emit("node_log", {
            "level": "warn",
            "message": f"JQA 审计发现 {blocking} 条任务无证据",
            "tasks": _unique([row["task_uid"] for row in rows if row["state"] == "无证据"])[:10],
        })

    return RoleResult(
        verdict=verdict,
        summary=summary,
        blocking=blocking,
        targets=_unique([row["task_uid"] for row in rows if row["state"] == "无证据"]),
        evidences={"audit_table": rows},
        metrics={
            "tasks": float(len(rows)),
            "with_evidence": float(counts["有证据"]),
            "insufficient": float(counts["证据不足"]),
            "no_evidence": float(counts["无证据"]),
            "evidence_rate": round(counts["有证据"] / len(rows), 4),
        },
        details={
            "fake_done": fake_done,
            "missing_design_section": _unique(missing_design),
            "unreferenced_test_ids": unreferenced,
            "sources": {"test_artifact": bool(test_text), "workspace": str(support.workspace(rc.run_id))},
        },
    )


# ==================== 3. junior_qa：用例层（事实） ====================
async def junior_qa_handler(rc: RoleContext) -> RoleResult:
    """初级 QA（ac）：只看用例过没过，只给 pass / fail。

    失败用例 = issues 里 ``blocker`` 或 ``major``。**这里不给 block**：初级 QA 没有
    判定权，它的职责是把失败用例可复现地摆出来，由上游决定返工还是升级。
    """
    data, issues, error = await _call_review(rc, focus=_FOCUS_JUNIOR, role="junior_qa")
    if error:
        return _fail(f"用例执行未完成：{error}", details={"error": error})

    failed = [
        {
            "task_uid": issue["task_uid"],
            "file": issue["file"],
            "severity": issue["severity"],
            "message": issue["message"],
            "repro": issue["suggestion"],
        }
        for issue in issues
        if issue["severity"] in ("blocker", "major")
    ]
    declared = sum(len(_task_cases(task)) for task in rc.tasks)
    # 用例总数至少要覆盖已经报出来的问题：否则会出现"执行 2 条、失败 5 条"这种自相矛盾的纪要。
    total_cases = max(declared, len(issues))
    passed = max(0, total_cases - len(failed))
    verdict = "fail" if failed else "pass"
    summary = (
        f"执行 {total_cases} 条用例，失败 {len(failed)} 条"
        f"（blocker {sum(1 for item in failed if item['severity'] == 'blocker')}"
        f" / major {sum(1 for item in failed if item['severity'] == 'major')}），"
        f"通过 {passed} 条"
    )
    return RoleResult(
        verdict=verdict,
        summary=summary,
        blocking=len(failed),
        targets=_unique([item["task_uid"] for item in failed]),
        evidences={
            "verdict": verdict,
            "failed_cases": failed,
            "cases": total_cases,
            "passed": passed,
            "model_summary": _text((data or {}).get("summary"), 1000),
        },
        metrics={
            "cases": float(total_cases),
            "failed": float(len(failed)),
            "pass_rate": round(passed / total_cases, 4) if total_cases else 0.0,
        },
        details={"by_severity": _by_severity(issues), "issues": issues},
    )


# ==================== 4. senior_qa：风险层（判断） ====================
async def senior_qa_handler(rc: RoleContext) -> RoleResult:
    """高级 QA（rubric）：找初级 QA 找不到的东西，并给出风险排序。

    排序 = ``blocker > major > minor``，同级按"能否定位到文件/任务"优先（可定位的先修，
    因为它们才落得成返工项）。若 issues 为空，这不是"零风险"，而是评审没干活：
    verdict=fail，summary 明确写"没有给出任何风险点，视为未评审"。
    """
    data, issues, error = await _call_review(
        rc, focus=_FOCUS_SENIOR, role="senior_qa", rubric=rc.cfg("rubric", ""),
    )
    if error:
        return _fail(f"高级 QA 未完成：{error}", details={"error": error})

    if not issues:
        await rc.emit("node_log", {
            "level": "warn",
            "message": "senior_qa 给出了零风险结论，按无效评审处理",
        })
        return _fail(
            "没有给出任何风险点，视为未评审：高级 QA 必须回答「哪里最可能先坏」",
            evidences={"verdict": "fail", "risk_areas": [], "blocking": 0, "invalid_review": True},
            metrics={"risk_areas": 0.0, "blocking": 0.0, "invalid_review": 1.0},
            details={"invalid_review": True, "model_summary": _text((data or {}).get("summary"), 500)},
        )

    ordered = sorted(
        issues,
        key=lambda issue: (
            -_SEVERITY_ORDER.get(issue["severity"], 0),
            0 if issue["task_uid"] or issue["file"] else 1,
            issue["task_uid"],
        ),
    )
    risk_areas = [
        {
            "rank": rank,
            "severity": issue["severity"],
            "severity_label": _SEVERITY_CN.get(issue["severity"], issue["severity"]),
            "task_uid": issue["task_uid"],
            "file": issue["file"],
            "risk": issue["message"],
            "suggestion": issue["suggestion"],
            "weight": _SEVERITY_ORDER.get(issue["severity"], 0),
        }
        for rank, issue in enumerate(ordered, start=1)
    ]
    counts = _by_severity(issues)
    blockers = counts["blocker"]
    verdict = "block" if blockers else "pass"
    top = risk_areas[0]
    summary = (
        f"风险排序 {len(risk_areas)} 项（阻塞 {blockers} / 重要 {counts['major']} / 次要 {counts['minor']}），"
        f"首位：{top['severity_label']} · {top['file'] or top['task_uid'] or '运行级'} · "
        f"{_text(top['risk'], 80)}"
    )
    return RoleResult(
        verdict=verdict,
        summary=summary,
        blocking=blockers,
        targets=_targets_of(issues, ("blocker",)),
        evidences={
            "verdict": verdict,
            "risk_areas": risk_areas,
            "blocking": blockers,
            "model_summary": _text((data or {}).get("summary"), 1200),
        },
        metrics={
            "risk_areas": float(len(risk_areas)),
            "blocking": float(blockers),
            "risk_weight": float(sum(item["weight"] for item in risk_areas)),
        },
        details={
            "by_severity": counts,
            "risk_areas": risk_areas,
            "invalid_review": False,
        },
    )


# ==================== 5. sqa_reviewer：质量 + 流程一致性 ====================
async def sqa_reviewer_handler(rc: RoleContext) -> RoleResult:
    """SQA 评审（rubric）：评分要落证据，流程一致性单独查。

    确定性检查（不花模型）：``requirement`` 与 ``design`` 两个工件都得在；需求编号必须
    被设计引用（未被引用的落 ``details["unreferenced"]``）。
    评分：``100 - 25*blocker - 10*major``；``< 60`` → fail；有 blocker → block。
    """
    req_text = support.artifact_text(rc.run_id, "requirement")
    design_text = support.artifact_text(rc.run_id, "design")
    missing = [name for name, text in (("requirement", req_text), ("design", design_text)) if not text]
    if missing:
        return _fail(
            "流程一致性检查失败：缺少工件 " + "、".join(missing) + "，契约链断在这里",
            evidences={"verdict": "fail", "missing_artifacts": missing, "quality_score": 0.0},
            metrics={"quality_score": 0.0},
            details={"missing_artifacts": missing},
        )

    requirement_ids = support.trace_ids(req_text).get("R", [])
    design_ids = _ids_in(design_text)
    unreferenced = [ident for ident in requirement_ids if ident not in design_ids]

    data, issues, error = await _call_review(
        rc, focus=_FOCUS_SQA, rubric=rc.cfg("rubric", ""),
    )
    if error:
        return _fail(f"SQA 评审未完成：{error}", details={"error": error})

    counts = _by_severity(issues)
    score = _clamp(100 - _SCORE_PENALTY["blocker"] * counts["blocker"]
                   - _SCORE_PENALTY["major"] * counts["major"])
    if counts["blocker"]:
        verdict = "block"
    elif score < 60:
        verdict = "fail"
    else:
        verdict = "pass"
    summary = (
        f"质量评分 {score:.0f}（阻塞 {counts['blocker']} / 重要 {counts['major']} / 次要 {counts['minor']}），"
        f"需求 {len(requirement_ids)} 条中未被设计引用 {len(unreferenced)} 条"
    )
    return RoleResult(
        verdict=verdict,
        summary=summary,
        blocking=counts["blocker"],
        targets=_targets_of(issues, ("blocker",)),
        evidences={
            "verdict": verdict,
            "quality_score": score,
            "issues": issues,
            "unreferenced": unreferenced,
            "blocking": counts["blocker"],
            "model_summary": _text((data or {}).get("summary"), 1200),
        },
        metrics={
            "quality_score": float(score),
            "blocking": float(counts["blocker"]),
            "major": float(counts["major"]),
            "unreferenced": float(len(unreferenced)),
        },
        details={
            "by_severity": counts,
            "unreferenced": unreferenced,
            "requirement_ids": requirement_ids,
            "artifacts": {"requirement": True, "design": True},
            "score_floor": 60,
        },
    )


# ==================== 6. arbiter：争议裁决 ====================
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


# ==================== 7. debate：多视角对抗与收敛 ====================
async def debate_handler(rc: RoleContext) -> RoleResult:
    """多视角辩论（rubric）：按轮次让每个 stance 出对抗意见，用"有没有新 blocker"判收敛。

    每轮对每个 stance 调一次 ``_run_review``（同一回路，立场标题与上一轮阻塞点通过
    config + feedback 注入）。某轮之后没有**新的** blocker 级问题 → 已收敛。
    达到轮次上限仍未收敛 → fail；已收敛但仍有 blocker 留场 → block。
    """
    rounds = max(1, min(6, _as_int(rc.cfg("rounds", 2), 2)))
    stances = rc.tasks_of("stance") or list(rc.tasks)
    if not stances:
        configured = rc.cfg("stances") or []
        stances = [
            {"task_uid": f"S{index}", "title": _text(item, 120)}
            for index, item in enumerate(configured if isinstance(configured, list) else [], start=1)
        ]
    if not stances:
        return _fail("没有立场任务，无法开始辩论：一个没有立场的辩论只会输出平均意见")

    stance_log: list[dict] = []
    round_log: list[dict] = []
    known_blockers: list[str] = []
    last_blockers: list[dict] = []
    errors: list[str] = []
    converged = False
    executed = 0

    for round_no in range(1, rounds + 1):
        executed = round_no
        round_blockers: list[dict] = []
        new_keys: list[str] = []
        ok_calls = 0
        previous = "；".join(known_blockers[:6]) or "（无）"
        for task in stances:
            uid = str(task.get("task_uid") or "")
            title = _text(task.get("title") or uid or "未命名立场", 120)
            focus = (
                f"第 {round_no}/{rounds} 轮辩论：你代表「{title}」这一方，只提可定位的反对意见"
                f"（文件/章节/任务号）；上一轮已提出的阻塞点：{previous}。"
            )
            data, issues, error = await _call_review(
                rc, focus=focus, round=round_no, max_rounds=rounds,
                stance=title, task_uid=uid,
            )
            if error:
                errors.append(f"{title}：{error}")
                stance_log.append({
                    "round": round_no, "task_uid": uid, "stance": title,
                    "error": _text(error, 200), "blockers": 0, "issues": [],
                })
                continue
            ok_calls += 1
            blockers = [issue for issue in issues if issue["severity"] == "blocker"]
            for issue in blockers:
                key = _blocker_key(issue)
                if key and key not in known_blockers and key not in new_keys:
                    new_keys.append(key)
            round_blockers.extend(blockers)
            stance_log.append({
                "round": round_no,
                "task_uid": uid,
                "stance": title,
                "verdict": str((data or {}).get("verdict") or ""),
                "summary": _text((data or {}).get("summary"), 300),
                "blockers": len(blockers),
                "issues": [
                    {"severity": issue["severity"], "task_uid": issue["task_uid"],
                     "file": issue["file"], "message": _text(issue["message"], 200)}
                    for issue in issues[:8]
                ],
            })
        if ok_calls == 0:
            return _fail(
                f"第 {round_no} 轮全部评审调用失败：{errors[-1] if errors else '未知错误'}",
                details={"errors": errors[-5:], "round": round_no},
            )
        round_log.append({
            "round": round_no, "stances": ok_calls,
            "blockers": len(round_blockers), "new_blockers": len(new_keys),
        })
        last_blockers = round_blockers
        if not new_keys:  # 本轮没有新论据 → 收敛（首轮即无 blocker 也收敛）
            converged = True
            break
        known_blockers = _unique(known_blockers + new_keys)

    outstanding_targets = _targets_of(last_blockers, ("blocker",))
    verdict = "pass" if converged and not last_blockers else ("block" if converged else "fail")
    if not converged:
        summary = (
            f"{executed} 轮辩论仍未收敛（每轮都有新的阻塞论据），"
            f"最后轮 {len(last_blockers)} 个阻塞项，需要人工定夺或缩小争议范围"
        )
    elif last_blockers:
        summary = (
            f"{executed} 轮辩论已收敛，但仍有 {len(last_blockers)} 个阻塞项留场："
            f"{_text(last_blockers[0]['message'], 100)}"
        )
    else:
        summary = f"{executed} 轮辩论已收敛，无遗留阻塞项"

    return RoleResult(
        verdict=verdict,
        summary=summary,
        blocking=len(last_blockers),
        targets=outstanding_targets,
        evidences={
            "stances": stance_log[-40:],
            "converged": converged,
            "rounds": executed,
            "outstanding_blockers": [
                {"task_uid": item["task_uid"], "file": item["file"],
                 "message": _text(item["message"], 300)}
                for item in last_blockers[:12]
            ],
        },
        metrics={
            "rounds": float(executed),
            "stance_reviews": float(len(stance_log)),
            "blockers": float(len(last_blockers)),
            "converged": 1.0 if converged else 0.0,
        },
        details={
            "round_log": round_log,
            "known_blockers": known_blockers,
            "errors": errors[-5:],
            "stance_count": len(stances),
            "round_limit": rounds,
        },
    )


# ==================== 8. review_meeting：纪要与行动项 ====================
async def review_meeting_handler(rc: RoleContext) -> RoleResult:
    """评审会（rubric）：整体结论 + 会议纪要 + 决策 + 行动项。

    纪要按 review 槽位逐个视角记录（视角 = 任务标题，结论 = 该视角名下的意见分级）；
    行动项必须带 ``owner``（任务角色）、``action``、``acceptance``。
    没有任何行动项 → fail：没有行动项的评审等于没开。
    """
    data, issues, error = await _call_review(
        rc, focus=_FOCUS_MEETING, participants=rc.cfg("participants", []),
    )
    if error:
        return _fail(f"评审会未开成：{error}", details={"error": error})

    review_tasks = rc.tasks_of("review") or list(rc.tasks)
    index = _task_index(rc.tasks)
    participants = rc.cfg("participants") or []
    minutes: list[dict] = []

    if review_tasks:
        for task in review_tasks:
            uid = str(task.get("task_uid") or "")
            own = [issue for issue in issues if issue["task_uid"] == uid]
            counts = _by_severity(own)
            if counts["blocker"]:
                view_verdict = "有阻塞意见"
            elif counts["major"] or counts["minor"]:
                view_verdict = "有改进意见"
            else:
                view_verdict = "无异议"
            minutes.append({
                "task_uid": uid,
                "perspective": _text(task.get("title") or uid, 120),
                "role": _task_role(task),
                "verdict": view_verdict,
                "key_points": [_text(issue["message"], 200) for issue in own[:5]],
            })
        # 没挂到具体视角名下的意见不能丢：单列一行"整体评审"，否则会出现
        # "每个视角都无异议、整体却阻塞"的纪要。
        claimed = {str(task.get("task_uid") or "") for task in review_tasks}
        floating = [issue for issue in issues if not issue["task_uid"] or issue["task_uid"] not in claimed]
        if floating:
            minutes.append({
                "task_uid": "",
                "perspective": "整体评审",
                "role": "review",
                "verdict": "有阻塞意见" if any(item["severity"] == "blocker" for item in floating) else "有改进意见",
                "key_points": [_text(item["message"], 200) for item in floating[:5]],
            })
    else:
        # 没挂 review 任务时也要留纪要：用配置里的参会人，或整体视角兜底。
        names = [_text(item, 120) if isinstance(item, str) else _text(item.get("name"), 120)
                 for item in participants] if isinstance(participants, list) else []
        for name in names or ["整体评审"]:
            minutes.append({
                "task_uid": "", "perspective": name or "整体评审", "role": "review",
                "verdict": "已出具意见" if issues else "无异议", "key_points": [],
            })

    ordered = sorted(
        issues,
        key=lambda issue: (-_SEVERITY_ORDER.get(issue["severity"], 0), issue["task_uid"]),
    )
    actions: list[dict] = []
    for issue in ordered[:12]:
        uid = issue["task_uid"]
        owner = _task_role(index[uid]) if uid in index else str(rc.cfg("owner") or "review")
        action = issue["suggestion"] or issue["message"]
        acceptance = (
            f"复跑 {uid} 的验收用例并通过，且 {issue['file'] or '相关文件'} 不再出现该问题"
            if uid else f"补齐 {issue['file'] or '相关位置'} 的整改证据"
        )
        actions.append({
            "owner": owner,
            "task_uid": uid,
            "file": issue["file"],
            "action": action,
            "acceptance": acceptance,
            "severity": issue["severity"],
        })

    counts = _by_severity(issues)
    decisions: list[dict] = [{
        "decision": f"整体结论：{'阻塞' if counts['blocker'] else '通过'}",
        "reason": _text((data or {}).get("summary"), 500),
    }]
    if counts["blocker"]:
        decisions.append({
            "decision": f"{len(_targets_of(issues, ('blocker',)))} 个任务返工后再评审",
            "reason": f"存在 {counts['blocker']} 个阻塞项，行动项已分配到任务角色",
        })

    if counts["blocker"]:
        verdict = "block"
    elif not actions:
        verdict = "fail"
    else:
        verdict = "pass"
    if actions:
        summary = (
            f"评审会：{len(minutes)} 个视角，{len(actions)} 条行动项"
            f"（阻塞 {counts['blocker']} / 重要 {counts['major']}），结论{'阻塞' if verdict == 'block' else '有行动项'}"
        )
    else:
        summary = "没有行动项的评审等于没开：纪要写了意见但没人需要改任何东西"

    return RoleResult(
        verdict=verdict,
        summary=summary,
        blocking=counts["blocker"],
        targets=_targets_of(issues, ("blocker",)),
        evidences={
            "minutes": minutes,
            "decisions": decisions,
            "actions": actions,
            "verdict": verdict,
            "blocking": counts["blocker"],
        },
        metrics={
            "participants": float(len(minutes)),
            "actions": float(len(actions)),
            "blocking": float(counts["blocker"]),
        },
        details={
            "by_severity": counts,
            "quorum": _as_int(rc.cfg("quorum", 0), 0),
            "review_slots": [task.get("task_uid") for task in review_tasks],
            "model_summary": _text((data or {}).get("summary"), 800),
        },
    )


# 注册表：runtime 只认 role_key →
HANDLERS: dict[str, Handler] = {
    "critic": critic_handler,
    "jqa_audit": jqa_audit_handler,
    "junior_qa": junior_qa_handler,
    "senior_qa": senior_qa_handler,
    "sqa_reviewer": sqa_reviewer_handler,
    "arbiter": arbiter_handler,
    "debate": debate_handler,
    "review_meeting": review_meeting_handler,
}

__all__ = [
    "Handler",
    "HANDLERS",
    "critic_handler",
    "jqa_audit_handler",
    "junior_qa_handler",
    "senior_qa_handler",
    "sqa_reviewer_handler",
    "arbiter_handler",
    "debate_handler",
    "review_meeting_handler",
]
