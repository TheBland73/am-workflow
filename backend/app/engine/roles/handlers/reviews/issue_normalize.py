"""评分档位、问题归一化与评审结果小工具。"""

from __future__ import annotations

import copy
import dataclasses
import json
import re
from typing import Any

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleResult

from .codescan import (
    _FILE_RE,
    _SECTION_RE,
    _UID_RE,
)

_SEVERITY_ORDER: dict[str, int] = {"blocker": 3, "major": 2, "minor": 1}

_SEVERITY_CN: dict[str, str] = {"blocker": "阻塞", "major": "重要", "minor": "次要"}

_STANCE_CN: dict[str, str] = {"block": "驳回", "pass": "通过", "unknown": "未表态"}

_SCORE_PENALTY: dict[str, int] = {"blocker": 25, "major": 10, "minor": 0}

_BLOCKER_KEY_MAX = 220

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

def _blocker_key(issue: dict) -> str:
    """去重键：同一个文件上的同一条问题，在下一轮不该算"新论据"。

    归一化会吃掉空白与标点，避免模型换了个标点就被当成新论据、把辩论拖到轮次上限。
    """
    message = re.sub(r"[\s，。；、,.;:!?！？\"'（）()【】\[\]]+", "", str(issue.get("message") or ""))
    return f"{issue.get('file') or ''}::{message}"[:_BLOCKER_KEY_MAX]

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
