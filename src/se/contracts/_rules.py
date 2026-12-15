"""Validation and catalog for opt-in v2 A1–A7 / B1–B5 rule files (D-105 / D-106)."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any

from ..config import Config, load_config

_FORBIDDEN = frozenset("require.md REQUIRE.md task.md test.md proposal.md design.md".split())
_VAGUE = ("尽量", "适当", "尽可能", "最好", "合理")
_UNTRUSTED = frozenset("llm agent model self self-report human-self-report".split())
_TASK_RE = re.compile(r"^\s*-\s*\[[ xX]\]\s+(.+?)<!--(.*?)-->\s*$")
_CHECKBOX_RE = re.compile(r"^\s*-\s*\[[ xX]\]")
_SKIP_DIRS = frozenset(".git .venv node_modules runs .se __pycache__".split())
_TEST_KEYS = "requirement preconditions input expected deploy_cmd probe_cmd read_only_for".split()
_TC_RE = re.compile(r"TC-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")
_Fn = Callable[[str, str], list["RuleIssue"]]


@dataclasses.dataclass(frozen=True, slots=True)
class RuleSpec:
    """Metadata specification for one A1–A7 / B1–B5 rule file."""

    key: str
    code: str
    filename: str
    layer: str
    default_enabled: bool
    stage: str
    template: str


@dataclasses.dataclass(frozen=True, slots=True)
class RuleIssue:
    """Structured diagnostic aligned with ``spec-doc-contracts.md`` §6."""

    file: str
    rule: str
    path: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"file": self.file, "rule": self.rule, "path": self.path, "message": self.message}


@dataclasses.dataclass(frozen=True, slots=True)
class RuleCheckResult:
    """Aggregated outcome of validating one rule file or project rules."""

    ok: bool
    checked: tuple[str, ...]
    skipped: tuple[str, ...]
    errors: tuple[RuleIssue, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "checked": list(self.checked),
            "skipped": list(self.skipped),
            "errors": [i.to_dict() for i in self.errors],
        }


_err = RuleIssue


def _exact_case(path: Path) -> bool:
    return path.is_file() and path.name in {e.name for e in path.parent.iterdir()}


def _rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _sections(text: str, level: int = 2) -> dict[str, str]:
    prefix, secs, cur, buf = "#" * level + " ", dict[str, str](), None, list[str]()
    for line in text.splitlines():
        if line.startswith(prefix):
            if cur is not None:
                secs[cur] = "\n".join(buf).strip()
            cur, buf = line[len(prefix) :].strip(), []
        elif cur is not None:
            buf.append(line)
    if cur is not None:
        secs[cur] = "\n".join(buf).strip()
    return secs


def _meta(text: str, key: str) -> str | None:
    m = re.search(rf"^{re.escape(key)}\s*:\s*(.*)$", text, re.M)
    return m.group(1).strip() if m else None


def _req_secs(
    secs: Mapping[str, str], lbl: str, names: tuple[str, ...], doc: str, rule: str = "R3"
) -> list[RuleIssue]:
    return [
        _err(lbl, rule, n, f"{doc} 缺章节 ## {n}")
        for n in names
        if not (b := secs.get(n, "").strip()) or re.fullmatch(r"[-*]?\s*<[^>]+>", b)
    ]


def _check_constraints(text: str, lbl: str) -> list[RuleIssue]:
    items = re.findall(r"^\s*\d+\.\s+(.+)$", text, re.M)
    if not 1 <= len(items) <= 10:
        return [_err(lbl, "R2", "items", f"CONSTRAINTS 须 1–10 条，当前 {len(items)}")]
    return [
        _err(lbl, "R3", f"items[{i}]", f"含模糊词：{', '.join(bad)}")
        for i, ln in enumerate(items, 1)
        if (bad := [w for w in _VAGUE if w in ln])
    ]


def _check_decisions(text: str, lbl: str) -> list[RuleIssue]:
    entries = [m for m in re.finditer(r"^##\s+(D-\d+)\b(.*)$", text, re.M) if "<一句话" not in m[2]]
    if not entries:
        return [_err(lbl, "R2", "entries", "DECISIONS 至少需 1 条 D-xxx")]
    issues, seen = list[RuleIssue](), set[str]()
    for i, m in enumerate(entries):
        did = m[1]
        if did in seen:
            issues.append(_err(lbl, "R2", did, f"重复 {did}"))
        seen.add(did)
        body = text[m.end() : (entries[i + 1].start() if i + 1 < len(entries) else len(text))]
        for t in ("- 决策：", "- 放弃方案：", "- 状态："):
            if t not in body:
                issues.append(_err(lbl, "R3", did, f"{did} 缺 {t}"))
        if not any(t in body for t in ("- 背景：", "- 理由：", "- 依据：")):
            issues.append(_err(lbl, "R3", did, f"{did} 缺背景/理由/依据"))
    return issues


def _check_context(text: str, lbl: str) -> list[RuleIssue]:
    if re.search(r"```(?:python|py|ts|typescript|js|javascript)\b", text, re.I):
        return [_err(lbl, "R3", "body", "CONTEXT 不得贴代码副本")]
    body, skip = _sections(text, 2).get("模块表", text), re.compile(r"^\|\s*(?:-+|(?:模块|日期)\b)")
    rows = [
        ln
        for ln in body.splitlines()
        if ln.startswith("|") and not skip.match(ln) and "|" in ln.strip().strip("|")
    ]
    if not 1 <= len(rows) <= 30:
        return [_err(lbl, "R2", "table", f"模块表须 1–30 行，当前 {len(rows)}")]
    return [
        _err(lbl, "R2", f"table[{i}]", "缺反引号") for i, r in enumerate(rows, 1) if "`" not in r
    ]


def _check_agents(text: str, lbl: str) -> list[RuleIssue]:
    n = len(text.splitlines())
    issues = [_err(lbl, "R2", "lines", f"超 30 行：{n}")] if n > 30 else []
    if "`" not in text:
        issues.append(_err(lbl, "R3", "commands", "AGENTS.md 缺门禁命令"))
    if not re.search(r"\]\([^)]+\)", text):
        issues.append(_err(lbl, "R3", "links", "AGENTS.md 缺内链指针"))
    return issues


def _has_cycle(graph: Mapping[str, list[str]]) -> bool:
    visiting, visited = set[str](), set[str]()

    def dfs(node: str) -> bool:
        if node in visited or node in visiting:
            return node in visiting
        visiting.add(node)
        if any(dfs(dep) for dep in graph.get(node, ())):
            return True
        visiting.remove(node)
        visited.add(node)
        return False

    return any(dfs(node) for node in graph)


def _check_tasks(text: str, lbl: str) -> list[RuleIssue]:
    if any(p in {"runs", "artifacts"} for p in Path(lbl).parts):
        return [_err(lbl, "R1", "path", "TASKS.md 不得位于 runs/artifacts 下")]
    issues, tasks = list[RuleIssue](), dict[str, list[str]]()
    for ln, line in enumerate(text.splitlines(), 1):
        if (m := _TASK_RE.match(line)) is None:
            if _CHECKBOX_RE.match(line):
                issues.append(_err(lbl, "R2", f"line:{ln}", "缺 <!-- id:... -->"))
            continue
        if not 5 <= len(m[1].strip()) <= 60:
            issues.append(_err(lbl, "R3", f"line:{ln}", "摘要须 5–60 字"))
        chunks = [c.partition(":") for c in m[2].split(";") if c.strip()]
        if any(not sep for _, sep, _ in chunks):
            issues.append(_err(lbl, "R3", f"line:{ln}", "元数据须 key:value;"))
            continue
        meta = {k.strip(): v.strip() for k, _, v in chunks}
        if miss := [k for k in ("id", "deps", "scope", "req", "cp") if not meta.get(k)]:
            issues.append(_err(lbl, "R3", f"line:{ln}", f"缺 {', '.join(miss)}"))
            continue
        tid = meta["id"]
        if tid in tasks:
            issues.append(_err(lbl, "R4", tid, f"重复 ID：{tid}"))
        if not re.fullmatch(r"REQ-[A-Za-z0-9_-]+", meta["req"]):
            issues.append(_err(lbl, "R3", tid, f"req 非法：{meta['req']!r}"))
        d = meta["deps"]
        tasks[tid] = [] if d == "-" else [x.strip() for x in d.split(",") if x.strip()]
    if not tasks and not issues:
        return [_err(lbl, "R2", "tasks", "TASKS.md 至少需 1 条任务")]
    for tid, deps in tasks.items():
        if unk := [d for d in deps if d not in tasks]:
            issues.append(_err(lbl, "R4", tid, f"未知依赖：{', '.join(unk)}"))
    if not issues and _has_cycle(tasks):
        issues.append(_err(lbl, "R4", "deps", "TASKS.md 存在依赖环"))
    return issues


def _check_test(text: str, lbl: str) -> list[RuleIssue]:
    cases = {k: v for k, v in _sections(text, 3).items() if _TC_RE.fullmatch(k)}
    if not cases:
        return [_err(lbl, "R2", "cases", "TEST.md 至少需 1 个 ### TC-<id>")]
    issues: list[RuleIssue] = []
    for cid, body in cases.items():
        for k in _TEST_KEYS:
            if not (val := _meta(body, k)):
                issues.append(_err(lbl, "R3", f"{cid}.{k}", f"{cid} 缺 {k}"))
            elif k in {"deploy_cmd", "probe_cmd"} and ("<" in val or "TBD" in val):
                issues.append(_err(lbl, "R4", f"{cid}.{k}", f"{cid}.{k} 含占位符"))
        ro = _meta(body, "read_only_for") or ""
        if ro and "coder" not in ro and "POLICY_DENIED" not in ro:
            issues.append(_err(lbl, "R3", f"{cid}.read_only_for", "须声明只读边界"))
    return issues


def _check_proposal(text: str, lbl: str) -> list[RuleIssue]:
    secs = _sections(text, 2)
    issues = _req_secs(
        secs, lbl, ("Why", "What Changes", "Capabilities", "Non-Goals"), "PROPOSAL", "R2"
    )
    if (ng := secs.get("Non-Goals", "")) and not re.search(r"^\s*(?:[-*]|\d+\.)\s+\S+", ng, re.M):
        issues.append(_err(lbl, "R3", "Non-Goals", "## Non-Goals 须含排除项"))
    return issues


def _check_prd(text: str, lbl: str) -> list[RuleIssue]:
    reqs = {k: v for k, v in _sections(text, 3).items() if re.match(r"^REQ-[A-Za-z0-9_-]+\b", k)}
    if not reqs:
        return [_err(lbl, "R2", "reqs", "PRD.md 至少需 1 条 ### REQ-<id>")]
    issues: list[RuleIssue] = []
    for rid, body in reqs.items():
        for t in ("MUST|SHALL", "GIVEN", "WHEN", "THEN"):
            if not re.search(rf"\b(?:{t})\b", body):
                issues.append(_err(lbl, "R3", rid, f"{rid} 缺 {t.replace('|', '/')}"))
        if not re.search(r"\d+", body):
            issues.append(_err(lbl, "R3", rid, f"{rid} 缺可测量阈值"))
        if not any(w in body for w in ("Exception", "异常", "错误", "失败", "reject", "409")):
            issues.append(_err(lbl, "R3", rid, f"{rid} 须覆盖异常路径"))
    return issues


def _check_design(text: str, lbl: str) -> list[RuleIssue]:
    if (tier := _meta(text, "change_tier")) not in {"T1", "T2", "T3"}:
        return [_err(lbl, "R2", "change_tier", f"change_tier 非法：{tier!r}")]
    base = ("1. 变更分级与架构影响",)
    full = (*base, "2. 备选方案与淘汰理由", "3. PoC 评分", "4. 回滚计划")
    return _req_secs(_sections(text, 2), lbl, base if tier == "T1" else full, "DESIGN")


def _check_evidence(text: str, lbl: str) -> list[RuleIssue]:
    if not (signer := _meta(text, "signed_by")) or signer.lower() in _UNTRUSTED:
        return [_err(lbl, "R2", "signed_by", f"signed_by 禁止 {signer!r}")]
    secs = _sections(text, 2)
    issues = _req_secs(
        secs, lbl, ("命令与退出码", "产物校验与指纹", "探针与可观察结果"), "EVIDENCE"
    )
    if not re.search(r"exit_code\s*:\s*-?\d+", secs.get("命令与退出码", "")):
        issues.append(_err(lbl, "R3", "exit_code", "缺 exit_code: <整数>"))
    fp = secs.get("产物校验与指纹", "")
    if "sha256" not in fp.lower() and not re.search(r"\b[0-9a-f]{64}\b", fp):
        issues.append(_err(lbl, "R3", "sha256", "缺 SHA-256 指纹"))
    if "我改好了" in text or "self-attested" in text:
        issues.append(_err(lbl, "R4", "body", "禁止主观自评"))
    return issues


def _check_handoff(text: str, lbl: str) -> list[RuleIssue]:
    issues: list[RuleIssue] = []
    if not (updated := _meta(text, "updated_at")):
        issues.append(_err(lbl, "R2", "updated_at", "缺 updated_at"))
    else:
        try:
            datetime.fromisoformat(updated.replace("Z", "+00:00"))
        except ValueError:
            issues.append(_err(lbl, "R2", "updated_at", f"非法 ISO-8601：{updated!r}"))
    if not (_meta(text, "branch") or _meta(text, "run_id")):
        issues.append(_err(lbl, "R2", "branch", "缺 branch 或 run_id"))
    return issues + _req_secs(
        _sections(text, 2), lbl, ("压缩上下文", "已定与未决项", "下一步"), "HANDOFF"
    )


def _r(k: str, c: str, n: str, d: bool, s: str, fn: _Fn | None) -> tuple[RuleSpec, _Fn | None]:
    t = "AGENTS.fractal.md" if k == "fractal_agents" else n
    return RuleSpec(k, c, n, "dev", d, s, f"templates/rules/{t}"), fn


_ROWS: tuple[tuple[RuleSpec, _Fn | None], ...] = (
    _r("constraints", "A1", "CONSTRAINTS.md", True, "session_start", _check_constraints),
    _r("decisions", "A2", "DECISIONS.md", True, "architecture", _check_decisions),
    _r("context", "A3", "CONTEXT.md", True, "navigation", _check_context),
    _r("agents", "A4", "AGENTS.md", True, "session_start", _check_agents),
    _r("fractal_agents", "A4-ext", "AGENTS.md", False, "module_routing", None),
    _r("tasks", "A6", "TASKS.md", False, "planning", _check_tasks),
    _r("test", "A7", "TEST.md", False, "verification", _check_test),
    _r("proposal", "B1", "PROPOSAL.md", False, "proposal", _check_proposal),
    _r("prd", "B2", "PRD.md", False, "requirements", _check_prd),
    _r("design", "B3", "DESIGN.md", False, "design", _check_design),
    _r("evidence", "B4", "EVIDENCE.md", False, "verification", _check_evidence),
    _r("handoff", "B5", "HANDOFF.md", False, "handoff", _check_handoff),
)
RULE_FILE_KEYS: tuple[str, ...] = tuple(s.key for s, _ in _ROWS)
RULE_SPECS: Mapping[str, RuleSpec] = MappingProxyType({s.key: s for s, _ in _ROWS})
_VALIDATORS: dict[str, _Fn] = {s.key: fn for s, fn in _ROWS if fn is not None}


def _check_fractal(root: Path, rules_dir: Path) -> tuple[list[RuleIssue], bool]:
    issues, subdirs, refs_dir = list[RuleIssue](), list[Path](), rules_dir / "refs"
    has_refs = refs_dir.is_dir() and any(
        p.is_file() and p.read_text("utf-8-sig").strip() for p in refs_dir.glob("*.md")
    )
    for path in root.rglob("[aA][gG][eE][nN][tT][sS].[mM][dD]"):
        if not path.is_file() or _SKIP_DIRS.intersection(path.relative_to(root).parts):
            continue
        rel = _rel(path, root)
        if path.name != "AGENTS.md":
            issues.append(_err(rel, "R2", "name", f"须全大写：{rel}"))
            continue
        limit = 30 if path.parent == rules_dir else 40
        if (n := len(path.read_text("utf-8-sig").splitlines())) > limit:
            issues.append(_err(rel, "R2", "lines", f"{rel} 超过 {limit} 行：{n}"))
        if path.parent != rules_dir:
            subdirs.append(path)
    if _exact_case(ra := rules_dir / "AGENTS.md"):
        r_rel = _rel(ra, root)
        for t in re.findall(r"\]\((refs/[^)#\s]+\.md)\)", ra.read_text("utf-8-sig")):
            if not (rules_dir / t).is_file():
                issues.append(_err(r_rel, "R3", t, f"缺失引用 {t}"))
    if not (has_frac := has_refs or bool(subdirs)):
        r_lbl = _rel(rules_dir, root) or "."
        issues.append(_err(r_lbl, "R1", "refs", "缺 refs/*.md 或子目录 AGENTS.md"))
    return issues, has_frac


def _resolve_dir(root: Path, configured: str) -> tuple[Path | None, RuleIssue | None]:
    raw = Path(configured)
    if raw.is_absolute() or ".." in raw.parts or "runs" in raw.parts:
        return None, _err("se.toml", "R0_PATH", "rules.dir", f"rules.dir 非法：{configured!r}")
    candidate = root / raw
    if candidate.exists() and (
        candidate.is_symlink() or not candidate.resolve().is_relative_to(root.resolve())
    ):
        return None, _err("se.toml", "R0_PATH", "rules.dir", "rules.dir 越出根目录或 symlink")
    return candidate, None


def validate_rule_file(key: str, path: str | Path) -> RuleCheckResult:
    """Validate one rule file against its A1–A7 / B1–B5 contract."""
    if key not in _VALIDATORS:
        raise ValueError(f"不支持单文件校验的规矩键：{key!r}")
    target, spec = Path(path), RULE_SPECS[key]
    lbl = target.as_posix()
    if not target.exists():
        return RuleCheckResult(False, (), (), (_err(lbl, "R0_MISSING", "file", f"找不到 {lbl}"),))
    if not _exact_case(target) or target.name != spec.filename:
        names = {e.name.lower(): e.name for e in target.parent.iterdir()}
        msg = f"须为 {spec.filename}，实际 {names.get(target.name.lower(), target.name)}"
        return RuleCheckResult(False, (), (), (_err(lbl, "R1", "filename", msg),))
    issues = _VALIDATORS[key](target.read_text("utf-8-sig"), lbl)
    return RuleCheckResult(not issues, (key,), (), tuple(issues))


def check_rules(root: str | Path | None = None, *, config: Config | None = None) -> RuleCheckResult:
    """Validate project rule files enabled by ``se.toml`` ``[rules]`` (D-105 / D-106)."""
    root_p = Path(root).resolve() if root is not None else Path.cwd().resolve()
    cfg = config if config is not None else load_config(root_p / "se.toml")
    if not cfg.rules.enabled:
        return RuleCheckResult(True, (), (), ())
    rules_dir, path_err = _resolve_dir(root_p, cfg.rules.dir)
    if path_err is not None or rules_dir is None:
        return RuleCheckResult(False, (), (), (path_err,) if path_err else ())
    errors, checked, skipped = list[RuleIssue](), list[str](), list[str]()
    if rules_dir.is_dir():
        for e in sorted(rules_dir.iterdir(), key=lambda p: p.name):
            if e.name in _FORBIDDEN:
                errors.append(_err(_rel(e, root_p), "R1_COLLISION", "filename", f"禁止 {e.name}"))
    for key in cfg.rules.enabled:
        is_frac = key == "fractal_agents"
        target = rules_dir if is_frac else rules_dir / RULE_SPECS[key].filename
        missing = not target.is_dir() if is_frac else not target.exists()
        if missing and not cfg.rules.strict:
            skipped.append(key)
        elif missing:
            rel_p = cfg.rules.dir if is_frac else _rel(target, root_p)
            msg = "缺目录" if is_frac else f"缺 {target.name}"
            errors.append(_err(rel_p, "R0_MISSING", "dir" if is_frac else "file", msg))
        elif is_frac:
            frac_issues, has_frac = _check_fractal(root_p, rules_dir)
            if has_frac or cfg.rules.strict:
                checked.append(key)
                errors.extend(frac_issues)
            else:
                skipped.append(key)
        else:
            checked.append(key)
            errors.extend(validate_rule_file(key, target).errors)
    return RuleCheckResult(not errors, tuple(checked), tuple(skipped), tuple(errors))
