"""判定类角色处理器：门禁 / 验收 / 护栏 / 审计 / 独立验证 / 预检 / 规格守卫 / 可追溯。

共同约定（与 ``spec.CRITERIA`` 的判据形态一一对应）：

- **只判定，不改工件**：工件由执行角色写，这里只产出结论与证据，避免"裁判顺手改卷子"；
- **判据形态不混用**：``exit_code`` 只看退出码，``ac`` 只看验收条目，``rules`` 只看边界，
  ``trace`` 只看链路。用"关键词命中"替代"命令跑过"，是这类节点最常见的退化；
- **配置缺失 = 不通过**：缺 ``config.command`` 之类的必需配置时返回
  ``RoleResult(verdict="fail", ...)``，由编排器按重试/升级处理。``RoleError`` 只留给编程
  错误，因此这里把它拦下来转成 ``fail``——一个字段笔误不该让整轮编排 fatal 崩掉；
- **证据键与目录对齐**：``evidences`` 的键取 ``catalog`` 里该角色 ``evidence`` 声明的名字，
  否则人工门与复盘读不到东西；
- **空校验按失败处理**：没有可校验对象（没挂 AC、目标工件为空）一律不通过。空校验比
  没校验更危险——下游会以为"这里已经验过了"。

全部检查都是确定性的：不调模型、不读环境变量、不开新的数据库会话（只走 ``support``），
模块导入期不碰库也不碰文件。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleError, RoleResult

Handler = Callable[[RoleContext], Awaitable[RoleResult]]

# 命令输出只留尾巴：前半段多数是环境噪声，定位问题靠最后几十行。
_OUTPUT_TAIL = 2000
# 明细条目的上限：证据是给人看的，刷到几千条就等于没有。
_MAX_ITEMS = 60
# 审计单个目录最多看多少个文件，防止误把仓库根目录配成扫描路径。
_MAX_AUDIT_FILES = 40
# 单个文件超过这个大小就不读：审计不该被一个大 log 拖住。
_MAX_FILE_BYTES = 400_000

_TEXT_SUFFIXES = {
    ".py", ".md", ".txt", ".json", ".toml", ".yaml", ".yml", ".ini", ".cfg",
    ".ts", ".tsx", ".js", ".jsx", ".css", ".html", ".sql", ".sh", ".ps1",
}
_SKIP_DIRS = {
    ".git", "__pycache__", "node_modules", ".venv", "venv", "dist", "build",
    ".pytest_cache", ".mypy_cache", ".ruff_cache",
}

# 严重度排序：审计与护栏都按这个阶梯分流，避免各处各写一套高低判断。
_SEVERITY_RANK = {"minor": 1, "major": 2, "blocker": 3}


# ==================== 通用工具 ====================


async def _log(rc: RoleContext, level: str, message: str, **extra: Any) -> None:
    """写一条节点日志。日志是旁路：写失败也绝不能改变判定结果。"""
    try:
        await rc.emit("node_log", {"level": level, "message": message, **extra})
    except Exception:  # noqa: BLE001 - 日志旁路，任何异常都吞掉，判定已经算完了
        return


def _tail(text: Any, limit: int = _OUTPUT_TAIL) -> str:
    """取正文尾部一段。"""
    return str(text or "")[-limit:]


def _int_cfg(value: Any, default: int) -> int:
    """数字型配置：写错就退回默认值，不在门禁里抛 ValueError。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_list(value: Any) -> list[Any]:
    """把配置项规范成列表：字符串按换行/中英文逗号分号切分，dict 取值。"""
    if value in (None, ""):
        return []
    if isinstance(value, str):
        return [item.strip() for item in re.split(r"[\n,，;；]+", value) if item.strip()]
    if isinstance(value, dict):
        return [item for item in value.values() if item not in (None, "")]
    if isinstance(value, (list, tuple, set)):
        return [item for item in value if item not in (None, "")]
    return [value]


def _unique(items: Iterable[Any]) -> list[str]:
    """去重且保序：报告里同一处问题只该出现一次。"""
    seen: list[str] = []
    for item in items:
        text = str(item or "").strip()
        if text and text not in seen:
            seen.append(text)
    return seen


def _pattern_text(item: Any) -> str:
    """取规则项的原始文本：既支持纯字符串，也支持 ``{"pattern": ...}`` 这种写法。"""
    if isinstance(item, dict):
        for key in ("pattern", "regex", "text", "value"):
            if item.get(key):
                return str(item[key])
        return ""
    return str(item or "")


def _compile(item: Any) -> re.Pattern[str]:
    """把规则项编译成正则。非法正则退回字面量匹配，空规则永不匹配。"""
    raw = _pattern_text(item)
    if not raw:
        return re.compile(r"(?!)")
    try:
        return re.compile(raw)
    except re.error:
        return re.compile(re.escape(raw))


def _read_artifact(run_id: str, kind: str) -> tuple[str, str]:
    """读工件正文，返回（正文，错误说明）。

    未知工件类型在 ``support.artifact_text`` 里是 ``RoleError``（本质是配置笔误），
    这里转成可读的错误说明，让调用方用 ``fail`` 表达，而不是让节点 fatal。
    """
    if not kind:
        return "", "未指定工件类型"
    try:
        return support.artifact_text(run_id, kind) or "", ""
    except RoleError as exc:
        return "", exc.message


def _first_artifact(run_id: str, kinds: Iterable[str]) -> tuple[str, str, str]:
    """按顺序返回第一个非空工件：（类型，正文，错误说明）。"""
    errors: list[str] = []
    for kind in kinds:
        if not kind:
            continue
        text, error = _read_artifact(run_id, kind)
        if text.strip():
            return kind, text, ""
        if error:
            errors.append(f"{kind}：{error}")
    return "", "", "；".join(errors) or "工件正文为空"


def _contains(text: str, needle: str) -> bool:
    """断言是否出现在正文里。

    数字按"独立数字"匹配（``200`` 不会在 ``1200`` 里假命中），其余按不区分大小写的子串。
    这条规则故意做得很笨：可解释比聪明重要，命中/不命中都要能让人一眼复核。
    """
    token = str(needle or "").strip()
    if not token:
        return False
    if re.fullmatch(r"\d+(?:\.\d+)*", token):
        return re.search(r"(?<![\d.])" + re.escape(token) + r"(?![\d.])", text) is not None
    return token.lower() in text.lower()


def _condense(text: str) -> str:
    """把一句话压成可直接子串比对的形式：去掉空白与标点。"""
    return re.sub(r"[\s\W_]+", "", str(text or ""), flags=re.UNICODE)


# 编号：先走 support.trace_ids，再用"允许中英相邻"的宽松式补齐。
# 原因：support.trace_ids 用 \b 定界，而中文也是 \w，写成「需求R1」时边界不成立会漏号；
# 补齐只做加法，不改动它已经抽到的结果。
def _trace_ids(
    text: str, prefixes: Iterable[str] = ("R", "D", "T", "TC", "AC")
) -> dict[str, list[str]]:
    """按前缀抽编号（R1 / T1.1 / TC-03），宽松式补齐中文紧贴编号的情况。"""
    names = tuple(dict.fromkeys(str(item) for item in prefixes if str(item)))
    found: dict[str, list[str]] = {
        key: list(value) for key, value in support.trace_ids(text, names).items()
    }
    if not names:
        return found
    pattern = re.compile(
        r"(?<![A-Za-z0-9])("
        + "|".join(sorted(names, key=len, reverse=True))
        + r")[-_.]?(\d+(?:\.\d+)*)"
    )
    for prefix, number in pattern.findall(str(text or "")):
        ident = f"{prefix}{number}"
        bucket = found.setdefault(prefix, [])
        if ident not in bucket:
            bucket.append(ident)
    return found


def _number_gaps(groups: dict[str, list[str]]) -> list[dict[str, Any]]:
    """编号跳号：同一前缀、同一父编号下，末级序号不连续即为跳号。

    只报跳号不报重复：重复可能是正常的引用，跳号一定意味着有条目被删过。
    """
    gaps: list[dict[str, Any]] = []
    for prefix, idents in groups.items():
        buckets: dict[str, list[int]] = {}
        for ident in idents:
            number = ident[len(prefix):].strip("._-")
            if not number:
                continue
            parts = number.split(".")
            if not parts[-1].isdigit():
                continue
            parent = ".".join(parts[:-1])
            buckets.setdefault(f"{prefix}{parent}", []).append(int(parts[-1]))
        for scope, seq in buckets.items():
            ordered = sorted(set(seq))
            for prev, cur in zip(ordered, ordered[1:]):
                if cur - prev > 1:
                    gaps.append({
                        "scope": scope,
                        "from": prev,
                        "to": cur,
                        "missing": list(range(prev + 1, cur))[:20],
                    })
    return gaps


# ==================== 1. gate：命令门禁 ====================


async def gate_handler(rc: RoleContext) -> RoleResult:
    """命令门禁（criteria=exit_code）：跑一条命令，只看退出码。

    退出码是唯一判据：输出再难看，退出码 0 就算过；输出再漂亮，退出码非 0 就是不过。
    没有配置命令不是"给个面子通过"，而是配置错误——直接不通过，让上游把命令补上。
    """
    command = str(rc.cfg("command") or "").strip()
    if not command:
        await _log(rc, "error", "命令门禁缺少 config.command，按不通过处理")
        return RoleResult(
            verdict="fail",
            summary="缺少 config.command",
            evidences={"command": "", "exit_code": None, "output_tail": ""},
            details={"reason": "missing_config", "config_key": "command"},
            blocking=1,
        )

    timeout_s = _int_cfg(rc.cfg("timeout_s", 180), 180)
    outcome = await support.run_command(rc.run_id, command, timeout_s=timeout_s)
    exit_code = outcome.get("exit_code")
    output = str(outcome.get("output") or "")
    passed = isinstance(exit_code, int) and exit_code == 0

    details: dict[str, Any] = {
        "timeout_s": timeout_s,
        "ok": passed,
        "output_excerpt": output[-500:],
    }
    verify_uids = rc.task_uids("verify")
    if verify_uids:
        # 挂了哪些验证任务，事后要能对上"这条命令替谁跑的"。
        details["verified_tasks"] = verify_uids
    if outcome.get("error"):
        details["error"] = str(outcome["error"])

    metrics: dict[str, float] = {"output_chars": float(len(output))}
    if isinstance(exit_code, int):
        metrics["exit_code"] = float(exit_code)

    evidences = {"command": command, "exit_code": exit_code, "output_tail": _tail(output)}

    if passed:
        return RoleResult(
            verdict="pass",
            summary=f"命令门禁通过：{command}",
            evidences=evidences,
            metrics=metrics,
            details=details,
        )

    if exit_code is None:
        summary = f"命令未能执行：{command}"
    else:
        summary = f"命令门禁失败：退出码 {exit_code}（{command}）"
    await _log(rc, "error", summary, exit_code=exit_code)
    return RoleResult(
        verdict="fail",
        summary=summary,
        evidences=evidences,
        metrics=metrics,
        details=details,
        blocking=1,
    )


# ==================== 2. verify：结构与验收校验 ====================

_QUOTED_RE = re.compile(r"[\"'“”‘’「」『』]([^\"'“”‘’「」『』\n]{2,40})[\"'“”‘’「」『』]")
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_TRACE_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])[A-Z]{1,3}[-_.]?\d+(?:\.\d+)*")
_NUMBER_RE = re.compile(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])")


def _assertion_tokens(title: str) -> tuple[list[str], list[str], list[str]]:
    """从 AC 标题里抽三类可解释断言：（引用短语，编号/字段名，数字）。

    只抽这三类，是因为它们都能被"工件里到底有没有"直接回答；
    语义相似度一律不做——一旦允许"意思差不多"，这条门就退化成模型自评。
    """
    text = str(title or "")
    phrases = [item for item in _QUOTED_RE.findall(text) if item.strip()]
    tokens = _TRACE_TOKEN_RE.findall(text) + _IDENT_RE.findall(text)
    idents = [item for item in tokens if len(item) >= 2]
    numbers = _NUMBER_RE.findall(text)
    return _unique(phrases), _unique(idents), _unique(numbers)


def _schema_fields(value: Any) -> list[str]:
    """把 ``config.schema`` 规范成必填字段名列表。

    兼容四种写法：逗号串、字符串列表、``{"required": [...]}``、``{"properties": {...}}``。
    """
    if not value:
        return []
    if isinstance(value, str):
        raw: list[Any] = re.split(r"[\n,，;；\s]+", value)
    elif isinstance(value, dict):
        required = value.get("required")
        properties = value.get("properties")
        if isinstance(required, (list, tuple)) and required:
            raw = list(required)
        elif isinstance(properties, dict) and properties:
            raw = list(properties.keys())
        else:
            raw = list(value.keys())
    elif isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        raw = [value]

    fields: list[str] = []
    for item in raw:
        if isinstance(item, dict):
            item = item.get("name") or item.get("field") or item.get("key") or ""
        text = str(item or "").strip().strip("\"'`")
        if text and text not in fields:
            fields.append(text)
    return fields


async def verify_handler(rc: RoleContext) -> RoleResult:
    """结构与验收校验（criteria=ac）：把 AC 条目逐条对到工件正文上。

    没挂任何 ac 任务时直接失败：空校验会制造"已经验过了"的假象。
    ``require_all`` 为真时任一未命中即 fail；为假时只要有一条命中就算过（缺字段仍记录）。
    """
    ac_tasks = rc.tasks_of("ac")
    if not ac_tasks:
        return RoleResult(
            verdict="fail",
            summary="没有可校验的验收条目（空校验按失败处理）",
            evidences={"ac_results": [], "passed": 0, "failed": 0},
            details={"reason": "empty_ac", "slots": {key: len(rows) for key, rows in rc.slots.items()}},
            blocking=1,
        )

    configured = str(rc.cfg("artifact") or "")
    if configured:
        # 配了工件就认它：类型写错当场报出来，不许悄悄退回 task 工件糊弄过去。
        body, error = _read_artifact(rc.run_id, configured)
        if error:
            return RoleResult(
                verdict="fail",
                summary=f"工件类型不可用：{configured}（{error}）",
                evidences={"ac_results": [], "passed": 0, "failed": 0},
                details={"reason": "bad_artifact_config", "artifact": configured},
                blocking=1,
            )
        kind = configured
        if not body.strip():
            kind, body, error = _first_artifact(
                rc.run_id, [item for item in ("task", "design") if item != configured]
            )
    else:
        kind, body, error = _first_artifact(rc.run_id, ["task", "design"])

    if not body.strip():
        return RoleResult(
            verdict="fail",
            summary=f"目标工件为空，无法校验：{error or '工件正文为空'}",
            evidences={"ac_results": [], "passed": 0, "failed": 0},
            details={"reason": "empty_artifact", "artifact": configured or "task"},
            blocking=1,
        )

    schema_fields = _schema_fields(rc.cfg("schema", []))
    missing_fields = [field for field in schema_fields if not _contains(body, field)]
    require_all = bool(rc.cfg("require_all", True))
    condensed_body = _condense(body)

    results: list[dict[str, Any]] = []
    passed_count = 0
    targets: list[str] = []
    for task in ac_tasks:
        uid = str(task.get("task_uid") or "")
        title = str(task.get("title") or "").strip()
        phrases, idents, numbers = _assertion_tokens(title)
        needles = _unique(phrases + idents + numbers)
        missing: list[str] = []
        if needles:
            missing = [needle for needle in needles if not _contains(body, needle)]
            checked = needles[:12]
        else:
            # 抽不出断言时退回整句比对：命中即通过，否则按"无法核对"记失败。
            sentence = _condense(title)
            hit = bool(sentence) and sentence in condensed_body
            missing = [] if hit else [sentence or "<标题里没有可核对的断言>"]
            checked = [sentence] if sentence else []

        ok = not missing
        if ok:
            passed_count += 1
        elif uid:
            targets.append(uid)
        results.append({
            "task_uid": uid,
            "title": title,
            "status": "pass" if ok else "fail",
            "checked": checked,
            "missing": missing[:12],
        })

    total = len(results)
    failed_count = total - passed_count
    if require_all:
        ok = failed_count == 0 and not missing_fields
    else:
        ok = passed_count >= 1

    evidences = {"ac_results": results, "passed": passed_count, "failed": failed_count}
    metrics = {
        "ac_total": float(total),
        "ac_passed": float(passed_count),
        "schema_missing": float(len(missing_fields)),
    }
    details: dict[str, Any] = {
        "artifact": kind,
        "require_all": require_all,
        "schema_fields": schema_fields,
        "schema_missing": missing_fields,
        "artifact_chars": len(body),
    }

    if ok:
        summary = f"验收校验通过：{passed_count}/{total} 条命中（工件 {kind}）"
        if missing_fields:
            details["note"] = "require_all=false：缺字段只记录，不作为拦截条件"
        return RoleResult(
            verdict="pass",
            summary=summary,
            evidences=evidences,
            metrics=metrics,
            details=details,
        )

    blocking = failed_count + len(missing_fields)
    summary = f"验收校验未通过：{failed_count}/{total} 条未命中"
    if missing_fields:
        summary += f"，缺必填字段 {len(missing_fields)} 个"
    return RoleResult(
        verdict="fail",
        summary=summary,
        evidences=evidences,
        metrics=metrics,
        details=details,
        blocking=max(1, blocking),
        targets=targets,
    )


# ==================== 3. guardrail：内容边界 ====================

_PATH_RE = re.compile(r"[A-Za-z0-9_.\-/\\]+")


def _extract_paths(text: str) -> list[str]:
    """抽正文里"像工程路径"的片段：带分隔符且有已知后缀，避免把普通斜杠词当路径。"""
    found: list[str] = []
    for raw in _PATH_RE.findall(str(text or "")):
        candidate = raw.strip("`'\"()[]<>，。；：、")
        if "/" not in candidate and "\\" not in candidate:
            continue
        last = candidate.replace("\\", "/").rsplit("/", 1)[-1]
        suffix = f".{last.rsplit('.', 1)[-1].lower()}" if "." in last else ""
        looks_absolute = candidate.startswith(("./", "../")) or re.match(r"^[A-Za-z]:", candidate)
        if suffix not in _TEXT_SUFFIXES and not looks_absolute:
            continue
        if len(candidate) < 3 or candidate in found:
            continue
        found.append(candidate[:200])
    return found[:_MAX_ITEMS]


async def guardrail_handler(rc: RoleContext) -> RoleResult:
    """护栏（criteria=rules）：禁止项 / 必须项 / 路径白名单，命中即 tripwire。

    与 verify 的分工：verify 管"够不够"，护栏只管"许不许"。所以命中禁止项给 ``block``
    （语义是立刻停手，不是再试一次）；缺必须项给 ``fail``（这是"不够"，可以补）。
    ``config.on_trip == "fail"`` 时把 block 降级为 fail，交给重试链路。
    """
    forbid = _as_list(getattr(rc, "forbid", None) or rc.cfg("forbid", []))
    require = _as_list(rc.cfg("require", []))
    allowed_paths = [
        str(item).replace("\\", "/").strip()
        for item in _as_list(rc.cfg("paths", []))
        if str(item).strip()
    ]
    target_kind = str(rc.cfg("target") or rc.cfg("artifact") or "task")
    on_trip = str(rc.cfg("on_trip", "block") or "block").lower()

    body, error = _read_artifact(rc.run_id, target_kind)
    if not body.strip():
        return RoleResult(
            verdict="fail",
            summary=f"护栏目标工件为空：{target_kind}（{error or '正文为空'}）",
            evidences={"violations": [], "tripped": False},
            details={"reason": "empty_target", "artifact": target_kind},
            blocking=1,
        )

    violations: list[dict[str, Any]] = []
    for item in forbid:
        pattern = _compile(item)
        for number, line in enumerate(body.splitlines(), start=1):
            if pattern.search(line):
                # 同一条禁止项只报第一处：报告要能指位置，不是要刷行数。
                violations.append({
                    "rule": "forbid",
                    "pattern": _pattern_text(item),
                    "line": number,
                    "snippet": line.strip()[:200],
                })
                break

    missing_require: list[dict[str, Any]] = []
    for item in require:
        if not _compile(item).search(body):
            missing_require.append({"rule": "require", "pattern": _pattern_text(item)})

    out_of_scope: list[dict[str, Any]] = []
    if allowed_paths:
        for path in _extract_paths(body):
            normalized = path.replace("\\", "/")
            if not any(normalized.startswith(prefix) for prefix in allowed_paths):
                out_of_scope.append({"rule": "paths", "path": path})

    tripped_count = len(violations) + len(out_of_scope)
    tripped = tripped_count > 0

    evidences = {
        "violations": (violations + out_of_scope)[:_MAX_ITEMS],
        "tripped": tripped,
    }
    metrics = {
        "violations": float(len(violations)),
        "missing_require": float(len(missing_require)),
        "paths_out_of_scope": float(len(out_of_scope)),
    }
    details: dict[str, Any] = {
        "artifact": target_kind,
        "on_trip": on_trip,
        "tripped": tripped,
        "forbid_rules": len(forbid),
        "require_rules": len(require),
        "path_scope": allowed_paths[:_MAX_ITEMS],
        "out_of_scope": out_of_scope[:_MAX_ITEMS],
        "missing_require": missing_require[:_MAX_ITEMS],
        "body_chars": len(body),
    }

    if tripped:
        verdict = "fail" if on_trip == "fail" else "block"
        if verdict == "block":
            summary = f"护栏命中 {tripped_count} 项禁止内容，已短路"
        else:
            summary = f"护栏命中 {tripped_count} 项禁止内容（按 on_trip=fail 降级为不通过）"
        await _log(rc, "warn", summary)
        return RoleResult(
            verdict=verdict,
            summary=summary,
            evidences=evidences,
            metrics=metrics,
            details=details,
            blocking=tripped_count,
        )

    if missing_require:
        summary = f"护栏缺少 {len(missing_require)} 项必须内容"
        return RoleResult(
            verdict="fail",
            summary=summary,
            evidences=evidences,
            metrics=metrics,
            details=details,
            blocking=len(missing_require),
        )

    if not forbid and not require and not allowed_paths:
        # 什么都没配的护栏等于没装：让它过，但必须把"这次没拦任何东西"写进证据。
        details["note"] = "未配置 forbid / require / paths，本次未执行任何边界检查"
        await _log(rc, "warn", "护栏未配置任何规则，本次未拦截任何内容")

    summary = (
        f"护栏通过：{len(forbid)} 条禁止项、{len(require)} 条必须项、"
        f"{len(allowed_paths)} 条路径前缀均满足"
    )
    return RoleResult(
        verdict="pass",
        summary=summary,
        evidences=evidences,
        metrics=metrics,
        details=details,
    )


# ==================== 4. audit：安全审计 ====================

_AUDIT_RULES: dict[str, dict[str, Any]] = {
    "secrets": {
        "label": "疑似密钥/凭据",
        "severity": "blocker",
        "patterns": [
            r"(?i)api[_-]?key\s*[:=]",
            r"(?i)access[_-]?token\s*[:=]",
            r"(?i)(?:secret|password|passwd)\s*[:=]",
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
        ],
    },
    "dangerous": {
        "label": "危险调用",
        "severity": "major",
        "patterns": [
            r"(?<![A-Za-z0-9_.])eval\s*\(",
            r"(?<![A-Za-z0-9_.])exec\s*\(",
            r"os\.system\s*\(",
            r"subprocess\.[A-Za-z_]+\([^)]*shell\s*=\s*True",
            r"pickle\.loads\s*\(",
        ],
    },
    "broad_perms": {
        "label": "权限过宽",
        "severity": "major",
        "patterns": [
            r"chmod\s+(?:-R\s+)?0?777",
            r"(?i)(?:mode|permission|权限)[^\n]{0,20}777",
        ],
    },
    "todo": {
        "label": "TODO/FIXME 残留",
        "severity": "minor",
        "patterns": [r"\b(?:TODO|FIXME|XXX)\b"],
    },
}


def _read_text_file(path: Path) -> str:
    """读文本文件；二进制、超大、读不到一律返回空串（审计不能因为读文件失败而中断）。"""
    if path.suffix.lower() not in _TEXT_SUFFIXES:
        return ""
    try:
        if path.stat().st_size > _MAX_FILE_BYTES:
            return ""
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _collect_audit_targets(rc: RoleContext) -> tuple[list[tuple[str, str]], list[str], str]:
    """收集待审计正文：（位置，正文）列表、跳过项、主工件的读取错误。"""
    configured = str(rc.cfg("artifact") or "design")
    kind, body, error = _first_artifact(rc.run_id, [configured, "task"])
    targets: list[tuple[str, str]] = []
    if body.strip():
        targets.append((kind, body))

    skipped: list[str] = []
    workspace = support.workspace(rc.run_id)
    workspace_resolved = workspace.resolve()
    for item in _as_list(rc.cfg("paths", [])):
        raw = str(item).strip()
        if not raw:
            continue
        try:
            resolved = (workspace / raw).resolve()
        except OSError:
            skipped.append(f"{raw}（无法解析）")
            continue
        # 只读工作区内的东西：越界路径一律跳过，不跟着配置去翻宿主机。
        if workspace_resolved not in resolved.parents and resolved != workspace_resolved:
            skipped.append(f"{raw}（越界）")
            continue
        if resolved.is_dir():
            files = [path for path in sorted(resolved.rglob("*")) if path.is_file()]
            for path in files[:_MAX_AUDIT_FILES]:
                if any(part in _SKIP_DIRS for part in path.parts):
                    continue
                text = _read_text_file(path)
                if text:
                    targets.append((path.relative_to(workspace_resolved).as_posix(), text))
        elif resolved.is_file():
            text = _read_text_file(resolved)
            if text:
                targets.append((raw, text))
            else:
                skipped.append(f"{raw}（二进制或为空）")
        else:
            skipped.append(f"{raw}（不存在）")
    return targets, skipped, error


async def audit_handler(rc: RoleContext) -> RoleResult:
    """安全审计（criteria=rules）：内置规则集扫工件与工作区文件，按严重度分流。

    严重度是分流的唯一依据：blocker 拦、major 在阈值是 major 时拦、minor 只记账。
    阈值可以在配置里放宽，但放宽的事实会写进证据——事后必须能看出"这次是放过的"。
    """
    configured_rules = [str(item).strip().lower() for item in _as_list(rc.cfg("rules", []))]
    rule_names = configured_rules or list(_AUDIT_RULES)
    known = [name for name in rule_names if name in _AUDIT_RULES]
    unknown = [name for name in rule_names if name not in _AUDIT_RULES]
    threshold = str(rc.cfg("severity_threshold", "major") or "major").lower()
    if threshold not in _SEVERITY_RANK:
        threshold = "major"

    targets, skipped, artifact_error = _collect_audit_targets(rc)
    if not targets:
        return RoleResult(
            verdict="fail",
            summary="没有可审计的内容（工件为空且 paths 未提供可读文件）",
            evidences={"findings": [], "severity_counts": {"blocker": 0, "major": 0, "minor": 0}},
            details={
                "reason": "empty_target",
                "artifact_error": artifact_error,
                "skipped_paths": skipped[:_MAX_ITEMS],
            },
            blocking=1,
        )

    findings: list[dict[str, Any]] = []
    counts: dict[str, int] = {"blocker": 0, "major": 0, "minor": 0}
    for location, text in targets:
        for name in known:
            rule = _AUDIT_RULES[name]
            severity = str(rule["severity"])
            for raw_pattern in rule["patterns"]:
                pattern = _compile(raw_pattern)
                for number, line in enumerate(text.splitlines(), start=1):
                    if not pattern.search(line):
                        continue
                    counts[severity] = counts.get(severity, 0) + 1
                    if len(findings) < _MAX_ITEMS:
                        findings.append({
                            "rule": name,
                            "label": rule["label"],
                            "severity": severity,
                            "location": location,
                            "line": number,
                            "snippet": line.strip()[:200],
                        })

    rank = _SEVERITY_RANK[threshold]
    hit = sum(count for severity, count in counts.items() if _SEVERITY_RANK[severity] >= rank)
    total = sum(counts.values())

    evidences = {"findings": findings, "severity_counts": counts}
    metrics = {
        "findings": float(total),
        "above_threshold": float(hit),
        "blocker": float(counts["blocker"]),
        "major": float(counts["major"]),
        "minor": float(counts["minor"]),
    }
    details: dict[str, Any] = {
        "rules": known,
        "unknown_rules": unknown,
        "severity_threshold": threshold,
        "scanned": [location for location, _ in targets][:_MAX_ITEMS],
        "skipped_paths": skipped[:_MAX_ITEMS],
        "audit_tasks": rc.task_uids("audit"),
    }
    if artifact_error:
        details["artifact_error"] = artifact_error

    if hit == 0:
        summary = (
            f"安全审计通过：{total} 条 findings 全部低于阈值 {threshold}"
            if total
            else f"安全审计通过：未发现问题（阈值 {threshold}）"
        )
        return RoleResult(
            verdict="pass",
            summary=summary,
            evidences=evidences,
            metrics=metrics,
            details=details,
        )

    summary = (
        f"安全审计未通过：{hit} 条达到 {threshold} 及以上"
        f"（blocker {counts['blocker']} / major {counts['major']} / minor {counts['minor']}）"
    )
    await _log(rc, "warn", summary)
    return RoleResult(
        verdict="fail",
        summary=summary,
        evidences=evidences,
        metrics=metrics,
        details=details,
        blocking=hit,
    )


# ==================== 5. verifier：独立验证 ====================


async def verifier_handler(rc: RoleContext) -> RoleResult:
    """独立验证（criteria=ac）：不信执行者自述，自己把验证跑一遍。

    判定顺序：先跑 ``config.command``（自己跑出来的退出码才算数），再确认 ``config.script``
    指向的验证脚本确实在工作区里。两者都没有 = 没有验证手段 = 不通过。
    脚本只校验存在性，是否执行由 ``config.command`` 显式给出——避免"自动猜解释器"把
    环境差异算成被验证对象的错。
    """
    command = str(rc.cfg("command") or "").strip()
    script = str(rc.cfg("script") or "").strip()
    verified_tasks = list(dict.fromkeys(rc.task_uids("verify") + rc.task_uids("ac")))

    if not command and not script:
        return RoleResult(
            verdict="fail",
            summary="缺少 config.command 与 config.script：没有可复现的验证手段",
            evidences={"reproduced": {}, "exit_code": None},
            details={"reason": "no_verification_means", "verified_tasks": verified_tasks},
            blocking=1,
        )

    reproduced: dict[str, Any] = {}
    problems: list[str] = []
    exit_code: Any = None

    if command:
        timeout_s = _int_cfg(rc.cfg("timeout_s", 180), 180)
        outcome = await support.run_command(rc.run_id, command, timeout_s=timeout_s)
        exit_code = outcome.get("exit_code")
        output = str(outcome.get("output") or "")
        reproduced.update({
            "command": command,
            "timeout_s": timeout_s,
            "output_tail": _tail(output),
        })
        if exit_code != 0:
            problems.append(f"验证命令退出码 {exit_code}：{command}")

    if script:
        workspace = support.workspace(rc.run_id)
        workspace_resolved = workspace.resolve()
        try:
            target = (workspace / script).resolve()
        except OSError:
            target = workspace_resolved / "?"
        inside = workspace_resolved in target.parents or target == workspace_resolved
        exists = inside and target.is_file()
        reproduced.update({
            "script": script,
            "script_inside_workspace": inside,
            "script_exists": exists,
        })
        if exists:
            try:
                reproduced["script_bytes"] = target.stat().st_size
            except OSError:
                pass
        if not inside:
            problems.append(f"验证脚本路径越界：{script}")
        elif not exists:
            problems.append(f"验证脚本不存在：{script}")

    details: dict[str, Any] = {
        "verified_tasks": verified_tasks,
        "problems": problems,
        "script_note": "只校验脚本存在；要真正执行请配置 config.command",
    }
    metrics: dict[str, float] = {"problems": float(len(problems))}
    if isinstance(exit_code, int):
        metrics["exit_code"] = float(exit_code)
    evidences = {"reproduced": reproduced, "exit_code": exit_code}

    if problems:
        return RoleResult(
            verdict="fail",
            summary=f"独立验证未通过：{problems[0]}",
            evidences=evidences,
            metrics=metrics,
            details=details,
            blocking=len(problems),
        )

    summary = "独立验证通过："
    if command:
        summary += f"命令 {command}"
    if script:
        summary += f"{'；' if command else ''}脚本 {script} 就位"
    return RoleResult(
        verdict="pass",
        summary=summary,
        evidences=evidences,
        metrics=metrics,
        details=details,
    )


# ==================== 6. pre_qa_selfcheck：预检自检 ====================

_EMPTY_IMPL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("TODO", re.compile(r"\bTODO\b")),
    ("pass  #", re.compile(r"\bpass\s+#")),
    ("NotImplementedError", re.compile(r"\bNotImplementedError\b")),
    ("<placeholder>", re.compile(r"<\s*placeholder\s*>", re.I)),
)


def _empty_impl_hits(text: str) -> list[dict[str, Any]]:
    """空实现痕迹：写到一半的工件比没写更危险，因为它看起来是完整的。"""
    hits: list[dict[str, Any]] = []
    for label, pattern in _EMPTY_IMPL_PATTERNS:
        for number, line in enumerate(text.splitlines(), start=1):
            if pattern.search(line):
                # 每类只报第一处，够定位就行。
                hits.append({"pattern": label, "line": number, "snippet": line.strip()[:160]})
                break
    return hits


async def pre_qa_selfcheck_handler(rc: RoleContext) -> RoleResult:
    """预检自检（criteria=ac，纯确定性）：便宜的门先拦，绝不调模型。

    四类检查：①必需章节/关键词 ②编号连续性 ③空实现痕迹 ④正文过短。
    分级取舍：四类问题都只记 warning，不单独拦截；只有「空实现痕迹」与「编号跳号」
    会让本节点不通过——前者说明工件没写完，后者说明条目被删过，两者都会让下游读到
    假的完整度。缺章节、正文过短只写进 details，交给评审，不在这里拦。
    """
    candidates = [item for item in dict.fromkeys(
        [str(rc.cfg("artifact") or ""), "task", "design"]
    ) if item]
    kind, body, error = _first_artifact(rc.run_id, candidates)
    if not body.strip():
        return RoleResult(
            verdict="fail",
            summary=f"预检目标工件为空：{error or '工件正文为空'}",
            evidences={"checked": [], "missing": ["目标工件为空"]},
            details={"reason": "empty_target", "candidates": candidates},
            blocking=1,
        )

    rules = [str(item).strip() for item in _as_list(rc.cfg("rules", [])) if str(item).strip()]
    if not rules:
        rules = ["验收", "测试"]

    missing_sections = [keyword for keyword in rules if keyword not in body]
    gaps = _number_gaps(_trace_ids(body))
    empty_hits = _empty_impl_hits(body)
    chars = len(re.sub(r"\s+", "", body))
    too_short = chars < 200

    hard = len(gaps) + len(empty_hits)
    warnings = len(missing_sections) + (1 if too_short else 0)

    checks = [
        {
            "name": "required_sections",
            "label": "必需章节/关键词",
            "status": "warn" if missing_sections else "ok",
            "detail": (
                "缺：" + "、".join(missing_sections) if missing_sections
                else f"{len(rules)} 个关键词齐全"
            ),
        },
        {
            "name": "numbering",
            "label": "编号连续性",
            "status": "error" if gaps else "ok",
            "detail": (
                "；".join(f"{gap['scope']} 从 {gap['from']} 跳到 {gap['to']}" for gap in gaps[:8])
                if gaps else "未发现跳号"
            ),
        },
        {
            "name": "empty_impl",
            "label": "空实现痕迹",
            "status": "error" if empty_hits else "ok",
            "detail": (
                "；".join(f"{hit['pattern']}（第 {hit['line']} 行）" for hit in empty_hits)
                if empty_hits else "未发现空实现"
            ),
        },
        {
            "name": "length",
            "label": "正文长度",
            "status": "warn" if too_short else "ok",
            "detail": f"{chars} 字" + ("（过短）" if too_short else ""),
        },
    ]

    missing: list[str] = list(missing_sections)
    missing.extend(
        f"编号跳号 {gap['scope']} {gap['from']}→{gap['to']}" for gap in gaps[:_MAX_ITEMS]
    )
    missing.extend(f"空实现 {hit['pattern']}（第 {hit['line']} 行）" for hit in empty_hits)
    if too_short:
        missing.append(f"正文过短（{chars} 字）")

    evidences = {
        "checked": [check["name"] for check in checks],
        "missing": missing[:_MAX_ITEMS],
    }
    details = {
        "artifact": kind,
        "rules": rules,
        "checks": checks,
        "gaps": gaps[:_MAX_ITEMS],
        "empty_impl": empty_hits,
        "text_chars": chars,
        "warnings": warnings,
    }
    metrics = {
        "text_chars": float(chars),
        "gaps": float(len(gaps)),
        "empty_impl": float(len(empty_hits)),
        "warnings": float(warnings),
    }

    if hard:
        summary = (
            f"预检未通过：编号跳号 {len(gaps)} 处、空实现痕迹 {len(empty_hits)} 处"
            f"（工件 {kind}）"
        )
        return RoleResult(
            verdict="fail",
            summary=summary,
            evidences=evidences,
            metrics=metrics,
            details=details,
            blocking=hard,
        )

    summary = f"预检通过：{len(checks)} 项检查，{warnings} 条警告（工件 {kind}）"
    return RoleResult(
        verdict="pass",
        summary=summary,
        evidences=evidences,
        metrics=metrics,
        details=details,
    )


# ==================== 7. spec_integrity_guard：规格完整性 ====================

_R_ID_RE = re.compile(r"(?<![A-Za-z0-9])R[-_.]?(\d+(?:\.\d+)*)")
_SECTION_REF_RE = re.compile(r"design[-_ ]?section\s*[:：]\s*([0-9][0-9.]*)", re.I)
_TASK_ID_RE = re.compile(r"(?<![A-Za-z0-9])T[-_.]?(\d+(?:\.\d+)*)")
# 验收提示词：要么是 Gherkin 三连，要么「验收」带标签/冒号/标题的形态。
# 特意不认"正文里随便提到验收两个字"——「这里没有验收」不该算已写验收。
_AC_HINT_RE = re.compile(
    r"(?i)(?<![a-z])(given|when|then)(?![a-z])"
    r"|验收\s*[:：]"
    r"|验收(?:标准|条件|条目|要点|场景|用例|范围)"
    r"|acceptance[\s_-]*criteria"
    r"|(?<![a-z])ac[-_.]?\d"
)


def _has_ac_hint(chunk: str) -> bool:
    """需求片段里是否写了验收：三连/标签命中，或「验收」作为标题/列表项出现。"""
    text = str(chunk or "")
    if _AC_HINT_RE.search(text):
        return True
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#") and "验收" in stripped:
            return True
        if re.match(r"^[-*+]\s*验收", stripped):
            return True
    return False


def _requirement_blocks(text: str) -> dict[str, str]:
    """把需求正文按 R 编号切块：每个编号从首次出现到下一个新编号之前。"""
    blocks: dict[str, str] = {}
    matches = list(_R_ID_RE.finditer(str(text or "")))
    for index, match in enumerate(matches):
        ident = f"R{match.group(1)}"
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        blocks[ident] = blocks.get(ident, "") + str(text)[match.start():end]
    return blocks


def _section_number(value: Any) -> str:
    """从 design_section 里抽章节号：``3.1 接口设计`` → ``3.1``。"""
    match = re.match(r"\s*(\d+(?:\.\d+)*)", str(value or ""))
    return match.group(1) if match else ""


def _task_section_refs(rows: Iterable[dict], task_text: str) -> list[dict[str, Any]]:
    """收集任务对设计章节的引用：任务行的 design_section + 任务工件里的 ``design-section:``。

    任务行是权威来源，任务工件是补充：同一 (任务, 章节) 只报一次，否则一处断链会在
    行与工件里各报一遍，blocking 数字虚高。
    """
    refs: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    row_sections: set[str] = set()
    for row in rows:
        uid = str(row.get("task_uid") or "")
        section = _section_number(row.get("design_section"))
        if section:
            row_sections.add(section)
            if (uid, section) not in seen:
                seen.add((uid, section))
                refs.append({"task_uid": uid, "section": section, "source": "task_row"})
    for number, line in enumerate(str(task_text or "").splitlines(), start=1):
        uid_match = _TASK_ID_RE.search(line)
        uid = f"T{uid_match.group(1)}" if uid_match else ""
        for match in _SECTION_REF_RE.finditer(line):
            section = match.group(1).rstrip(".")
            if not section or (uid, section) in seen:
                continue
            if not uid and section in row_sections:
                # 行里已经声明过这个章节，工件里再写一遍不构成新引用。
                continue
            seen.add((uid, section))
            refs.append({
                "task_uid": uid,
                "section": section,
                "source": "task_artifact",
                "line": number,
            })
    return refs


async def spec_integrity_guard_handler(rc: RoleContext) -> RoleResult:
    """规格完整性守卫（criteria=trace）：开跑前确认规格自洽，断链就不许开工。

    三类断链各算一条 blocking：
    ① 需求没写验收标准（找不到 Given/When/Then 或「验收」）；
    ② 设计引用了不存在的需求编号（幽灵引用）；
    ③ 任务引用的设计章节在设计标题里找不到（断链）。
    外加 ``require_task_link``：任务完全没引用设计章节也算断链。
    只判断"有没有对上"，不判断"内容对不对"——质量留给评审。
    """
    requirement, req_error = _read_artifact(rc.run_id, "requirement")
    design, design_error = _read_artifact(rc.run_id, "design")

    missing: list[str] = []
    if not requirement.strip():
        missing.append(f"requirement（{req_error or '正文为空'}）")
    if not design.strip():
        missing.append(f"design（{design_error or '正文为空'}）")
    if missing:
        return RoleResult(
            verdict="fail",
            summary="缺少工件：" + "、".join(missing),
            evidences={"spec_fingerprint": "", "broken_links": [], "declared_sections": []},
            details={
                "reason": "missing_artifact",
                "missing": [item.split("（")[0] for item in missing],
            },
            blocking=len(missing),
        )

    task_text, _task_error = _read_artifact(rc.run_id, "task")
    rows = rc.tasks or support.task_rows(rc.run_id)
    require_ac = bool(rc.cfg("require_ac", True))
    require_design_link = bool(rc.cfg("require_design_link", True))
    require_task_link = bool(rc.cfg("require_task_link", True))

    req_ids = _trace_ids(requirement, ("R",)).get("R", [])
    design_ids = _trace_ids(design, ("R",)).get("R", [])
    sections = support.headings(design)
    section_refs = _task_section_refs(rows, task_text)

    broken: list[dict[str, Any]] = []

    # ① 需求 ↔ 验收：每条需求附近必须有 AC，否则下游拿不到"怎样算做完"。
    if require_ac:
        if not req_ids:
            broken.append({
                "code": "requirement_ids_missing",
                "severity": "blocking",
                "message": "需求正文里没有任何 R 编号，无法建立追溯链",
            })
        for ident, chunk in _requirement_blocks(requirement).items():
            if not _has_ac_hint(chunk):
                broken.append({
                    "code": "requirement_without_ac",
                    "severity": "blocking",
                    "ref": ident,
                    "message": f"需求 {ident} 没有 Given/When/Then 或验收标准",
                })

    # ② 设计 ↔ 需求：引用了不存在的需求编号就是幽灵引用。
    if require_design_link:
        req_set = set(req_ids)
        for ident in design_ids:
            if ident not in req_set:
                broken.append({
                    "code": "design_ghost_requirement",
                    "severity": "blocking",
                    "ref": ident,
                    "message": f"设计引用了不存在的需求 {ident}",
                })

    # ③ 任务 ↔ 设计：章节号必须能在设计标题里找到。
    known_sections = set(sections)
    if section_refs and not known_sections:
        broken.append({
            "code": "design_headings_missing",
            "severity": "blocking",
            "message": "设计中没有任何编号标题，任务的 design-section 无从对上",
        })
    for ref in section_refs:
        if known_sections and ref["section"] not in known_sections:
            broken.append({
                "code": "task_section_missing",
                "severity": "blocking",
                "task_uid": ref["task_uid"],
                "ref": ref["section"],
                "source": ref["source"],
                "message": (
                    f"任务 {ref['task_uid'] or '（未署名）'} 引用的设计章节 "
                    f"{ref['section']} 不存在"
                ),
            })

    # ④ 任务必须能指回设计章节，否则它就是一个没有来源的孤立任务。
    if require_task_link:
        referenced = {ref["task_uid"] for ref in section_refs if ref["task_uid"]}
        for row in rows:
            uid = str(row.get("task_uid") or "")
            if uid and uid not in referenced:
                broken.append({
                    "code": "task_without_section",
                    "severity": "blocking",
                    "task_uid": uid,
                    "message": f"任务 {uid} 没有引用任何设计章节",
                })

    fingerprint = support.spec_fingerprint(requirement + "\n" + design)
    targets = _unique(
        [str(item.get("task_uid")) for item in broken if item.get("task_uid")]
    )
    evidences = {
        "spec_fingerprint": fingerprint,
        "broken_links": broken[:_MAX_ITEMS],
        "declared_sections": sections[:_MAX_ITEMS],
    }
    metrics = {
        "requirements": float(len(req_ids)),
        "sections": float(len(sections)),
        "tasks": float(len(rows)),
        "broken_links": float(len(broken)),
    }
    details: dict[str, Any] = {
        "requirement_ids": req_ids[:_MAX_ITEMS],
        "design_requirement_refs": design_ids[:_MAX_ITEMS],
        "task_section_refs": section_refs[:_MAX_ITEMS],
        "task_count": len(rows),
        "checks": {
            "require_ac": require_ac,
            "require_design_link": require_design_link,
            "require_task_link": require_task_link,
        },
    }

    if broken:
        codes = _unique([str(item.get("code")) for item in broken])
        summary = f"规格断链 {len(broken)} 处（{'、'.join(codes[:4])}），不允许开工"
        await _log(rc, "error", summary)
        return RoleResult(
            verdict="fail",
            summary=summary,
            evidences=evidences,
            metrics=metrics,
            details=details,
            blocking=len(broken),
            targets=targets,
        )

    summary = (
        f"规格自洽：{len(req_ids)} 条需求有验收、{len(design_ids)} 处设计引用有效、"
        f"{len(section_refs)} 处任务章节引用均能对上"
    )
    return RoleResult(
        verdict="pass",
        summary=summary,
        evidences=evidences,
        metrics=metrics,
        details=details,
    )


# ==================== 8. traceability_check：出口侧可追溯 ====================


def _cases(value: Any) -> list[Any]:
    """把 test_cases_json 规范成列表：空值、``[]``、字符串化 JSON 都算"没有用例"。"""
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, str):
        text = value.strip()
        if not text or text in ("[]", "null", "None"):
            return []
        try:
            parsed = json.loads(text)
        except ValueError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


async def traceability_check_handler(rc: RoleContext) -> RoleResult:
    """可追溯校验（criteria=trace，出口侧）：需求 ↔ 设计 ↔ 任务 ↔ 测试是否闭合。

    三类问题：孤立任务（没有 design-section）、孤儿需求（没有任何设计章节引用）、
    无测试用例的任务。``strict`` 为真时任一非空即不通过；否则只把覆盖率写进 details。
    """
    requirement, req_error = _read_artifact(rc.run_id, "requirement")
    design, design_error = _read_artifact(rc.run_id, "design")

    missing: list[str] = []
    if not requirement.strip():
        missing.append(f"requirement（{req_error or '正文为空'}）")
    if not design.strip():
        missing.append(f"design（{design_error or '正文为空'}）")
    if missing:
        return RoleResult(
            verdict="fail",
            summary="缺少工件：" + "、".join(missing) + "，无法计算覆盖率",
            evidences={"broken_links": [], "coverage": {}},
            details={"reason": "missing_artifact",
                     "missing": [item.split("（")[0] for item in missing]},
            blocking=len(missing),
        )

    task_text, _task_error = _read_artifact(rc.run_id, "task")
    rows = rc.tasks or support.task_rows(rc.run_id)
    strict = bool(rc.cfg("strict", True))

    req_ids = _trace_ids(requirement, ("R",)).get("R", [])
    design_ids = set(_trace_ids(design, ("R",)).get("R", []))
    orphan_requirements = [ident for ident in req_ids if ident not in design_ids]

    refs = _task_section_refs(rows, task_text)
    linked = {ref["task_uid"] for ref in refs if ref["task_uid"]}

    isolated: list[str] = []
    untested: list[str] = []
    cases_total = 0
    uids: list[str] = []
    for row in rows:
        uid = str(row.get("task_uid") or "")
        if not uid:
            continue
        uids.append(uid)
        cases = _cases(row.get("test_cases_json"))
        cases_total += len(cases)
        if uid not in linked:
            isolated.append(uid)
        if not cases:
            untested.append(uid)

    notes: list[str] = []
    if not rows and str(task_text or "").strip() and not refs:
        notes.append("任务工件里没有任何 design-section 引用")
        isolated.append("task 工件（未解析出 design-section）")

    broken: list[dict[str, Any]] = []
    broken.extend(
        {"code": "orphan_requirement", "ref": ident,
         "message": f"需求 {ident} 没有被任何设计章节引用"}
        for ident in orphan_requirements
    )
    broken.extend(
        {"code": "isolated_task", "task_uid": uid,
         "message": f"任务 {uid} 没有 design-section，来源不明"}
        for uid in isolated
    )
    broken.extend(
        {"code": "task_without_test", "task_uid": uid,
         "message": f"任务 {uid} 没有测试用例"}
        for uid in untested
    )

    task_total = len(uids)
    linked_total = task_total - len([uid for uid in isolated if uid in uids])
    tested_total = task_total - len([uid for uid in untested if uid in uids])

    def _rate(part: int, whole: int) -> float:
        return round(part / whole, 4) if whole else 0.0

    coverage = {
        "requirements": len(req_ids),
        "requirements_covered": len(req_ids) - len(orphan_requirements),
        "design_requirement_refs": len(design_ids),
        "tasks": task_total,
        "tasks_linked": linked_total,
        "tasks_tested": tested_total,
        "test_cases": cases_total,
        "orphan_requirements": orphan_requirements[:_MAX_ITEMS],
        "isolated_tasks": isolated[:_MAX_ITEMS],
        "untested_tasks": untested[:_MAX_ITEMS],
        "counts": {
            "orphan_requirements": len(orphan_requirements),
            "isolated_tasks": len(isolated),
            "untested_tasks": len(untested),
        },
    }
    if notes:
        coverage["notes"] = notes

    evidences = {"broken_links": broken[:_MAX_ITEMS], "coverage": coverage}
    metrics = {
        "requirement_coverage": _rate(len(req_ids) - len(orphan_requirements), len(req_ids)),
        "task_link_coverage": _rate(linked_total, task_total),
        "task_test_coverage": _rate(tested_total, task_total),
        "problems": float(len(broken)),
    }
    details: dict[str, Any] = {
        "strict": strict,
        "coverage": coverage,
        "task_section_refs": refs[:_MAX_ITEMS],
    }

    if broken and strict:
        summary = (
            f"可追溯校验未通过：孤儿需求 {len(orphan_requirements)} 条、"
            f"孤立任务 {len(isolated)} 个、无用例任务 {len(untested)} 个"
        )
        await _log(rc, "warn", summary)
        return RoleResult(
            verdict="fail",
            summary=summary,
            evidences=evidences,
            metrics=metrics,
            details=details,
            blocking=len(broken),
            # 返工目标按任务原始顺序给出，便于人工按清单从上往下过。
            targets=[uid for uid in uids if uid in set(isolated) | set(untested)],
        )

    if broken:
        details["note"] = "strict=false：覆盖率缺口只记录，不拦截"
        summary = f"可追溯校验完成（strict=false）：记录 {len(broken)} 处覆盖缺口"
        return RoleResult(
            verdict="pass",
            summary=summary,
            evidences=evidences,
            metrics=metrics,
            details=details,
        )

    summary = (
        f"可追溯校验通过：{len(req_ids)} 条需求全部被设计覆盖，"
        f"{task_total} 个任务均有章节来源与测试用例"
    )
    return RoleResult(
        verdict="pass",
        summary=summary,
        evidences=evidences,
        metrics=metrics,
        details=details,
    )


# ==================== 注册表 ====================

HANDLERS: dict[str, Handler] = {
    "gate": gate_handler,
    "verify": verify_handler,
    "guardrail": guardrail_handler,
    "audit": audit_handler,
    "verifier": verifier_handler,
    "pre_qa_selfcheck": pre_qa_selfcheck_handler,
    "spec_integrity_guard": spec_integrity_guard_handler,
    "traceability_check": traceability_check_handler,
}
