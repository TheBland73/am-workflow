"""验收标准 → 测试断言映射（P1-3）。

入口是 :func:`run_map`：verify 节点在 ``config.mode == "acceptance_map"`` 时调用它。
三件事拆开，便于单测与复用：

1. :func:`parse_ac` 从 requirement 工件里抽可验收条目，兼容 ``AC-1`` / ``AC1``
   编号、``R1.1`` 这类编号条目，以及 ``Given/When/Then``（GWT）结构；
2. :func:`collect_test_names` 从 test 工件与 verify 事件里收集「测试名 → 出处」；
3. :func:`build_map` 按 AC id 在测试名、文件路径、测试文件正文里的出现情况建映射。

映射缺口是硬失败：工件先落盘、再抛 ``NodeFailureError(fatal=True)``。这样失败现场
可查，也不会把「没测到」静默算成「通过」。``config.require_all=false`` 是唯一例外，
但 summary 必须显式写「未强制全覆盖」，让下游看得见这是放宽后的结论。
"""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

from app.artifacts import store
from app.db.base import session_scope
from app.db.models import Event
from app.engine.runners.base import NodeContext, NodeFailureError

#: ``AC-1`` / ``AC1`` / ``AC_1``，允许出现在标题、列表项或行首定义位置。
_AC_HEAD = re.compile(
    r"^\s*#{0,6}\s*(?:[-*+]\s+|\d+[.)]\s+)?\*{0,2}\s*AC[\s_-]?(\d+)\b", re.I
)
#: ``### R1`` / ``### R1.1`` 这类需求编号标题。
_R_HEADING = re.compile(
    r"^\s*#{1,6}\s*(?:[-*+]\s+)?\*{0,2}\s*(R\d+(?:\.\d+)*)\b", re.I
)
#: 列表项或行首的 ``R1.1`` 编号条目（至少一个小数位，避免把正文里的 ``R1`` 当条目）。
_R_ENTRY = re.compile(
    r"^\s*(?:[-*+]\s+|\d+[.)]\s+)?\*{0,2}\s*(R\d+(?:\.\d+)+)\b", re.I
)
#: 单行 GWT：要求 Given / When / Then 三个关键字同时出现。
_GWT_LINE = re.compile(r"\bGiven\b.*\bWhen\b.*\bThen\b", re.I)
#: 写法说明 ``Given/When/Then``（含全角括号里那种标签），不是真正的验收条目。
_GWT_LABEL = re.compile(r"given\s*/\s*when\s*/\s*then", re.I)

#: pytest 节点 id：``tests/test_a.py::TestA::test_x``。
_PYTEST_NODE = re.compile(r"([A-Za-z0-9_./\\-]+\.py)::([A-Za-z0-9_:.\[\]-]+)")
#: unittest verbose：``test_login (tests.test_auth.TestLogin) ... ok``。
_UNITTEST_VERBOSE = re.compile(
    r"^(test[A-Za-z0-9_]*)\s+\(([A-Za-z0-9_.]+)\)\s+\.\.\.\s+(?:ok|FAIL|ERROR|skipped)",
    re.M,
)
#: unittest 结果行：``ok: test_login (tests.test_auth.TestLogin)``。
_UNITTEST_RESULT = re.compile(
    r"^(?:ok|FAIL|ERROR):\s+(test[A-Za-z0-9_]*)\s+\(([A-Za-z0-9_.]+)\)", re.M
)
#: cargo 风格：``ok - test_name``。
_CARGO_OK = re.compile(r"^ok\s+-\s+([A-Za-z0-9_:.\-\[\]]+)\s*$", re.M)

#: 读测试文件正文的上限：只为找 AC 引用，不把大文件整个吞进内存。
_SOURCE_LIMIT = 200_000


def _clean(line: str) -> str:
    """去掉标题井号、列表前缀与粗体标记，留下人读的条目文本。"""
    text = line.strip()
    text = re.sub(r"^#{1,6}\s*", "", text)
    text = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", text)
    return text.replace("**", "").strip()


def _push(
    entries: list[tuple[int, str, str, bool]],
    seen: set[str],
    index: int,
    ac_id: str,
    text: str,
    gwt: bool,
) -> None:
    """按首次出现登记一条 AC；同一 id 的重复引用不重复计数。"""
    if not text or ac_id in seen:
        return
    seen.add(ac_id)
    entries.append((index, ac_id, text, gwt))


def _is_gwt(line: str) -> bool:
    """判断一行是不是 GWT 结构：先剥掉 ``Given/When/Then`` 这种写法说明。

    requirement 工件里常见 ``- 验收（Given/When/Then）`` 这样的标签行，直接拿关键字
    匹配会把标签当成一条验收标准，剥掉后再判。
    """
    return bool(_GWT_LINE.search(_GWT_LABEL.sub("", line)))


def parse_ac(requirement_text: str) -> list[dict]:
    """解析 requirement 工件里的验收标准。

    支持三种写法：

    - 显式编号 ``AC-1`` / ``AC1``（标题、列表项或行首定义）；
    - 编号条目 ``R1.1``（带小数位；``R1`` 这种整数标题只在小节没有 GWT 时才算条目）；
    - ``Given ... When ... Then ...`` 单行结构。GWT 归属最近的 ``R<n>`` 小节，
      id 记为 ``R<n>.GWT-<序号>``；不在任何 R 小节下时退回全局 ``AC-<n>``。

    解析不到任何一条直接硬失败，不返回空表当成功。
    """
    body = store.parse_front_matter(requirement_text)[1]
    entries: list[tuple[int, str, str, bool]] = []
    seen: set[str] = set()
    headings: list[tuple[int, str, str]] = []
    gwt_rows: list[tuple[int, str, str]] = []
    anchors_with_gwt: set[str] = set()
    gwt_counts: dict[str, int] = {}
    anchor = ""
    ac_no = 0

    for index, line in enumerate(body.splitlines()):
        if not line.strip():
            continue
        heading = _R_HEADING.match(line)
        if heading:
            rid = heading.group(1).upper()
            anchor = rid
            if "." in rid:
                # ``### R1.1`` 本身就是可验收条目，同时作为后续 GWT 的锚。
                _push(entries, seen, index, rid, _clean(line), False)
            else:
                # 整数标题先挂起：小节里有 GWT 时它只是容器，不单独算一条。
                headings.append((index, rid, _clean(line)))
            continue
        explicit = _AC_HEAD.match(line)
        if explicit:
            number = int(explicit.group(1))
            ac_no = max(ac_no, number)
            _push(entries, seen, index, f"AC-{number}", _clean(line), False)
            continue
        if line.lstrip().startswith("#"):
            # 非 R 编号的标题（范围、假设、总览）结束当前 R 锚点。
            anchor = ""
            continue
        numbered = _R_ENTRY.match(line)
        if numbered:
            _push(entries, seen, index, numbered.group(1).upper(), _clean(line), False)
            continue
        if _is_gwt(line):
            gwt_rows.append((index, anchor, _clean(line)))
            if anchor:
                anchors_with_gwt.add(anchor)

    for index, rid, text in headings:
        if rid not in anchors_with_gwt:
            _push(entries, seen, index, rid, text, False)

    for index, rid, text in gwt_rows:
        if rid:
            count = gwt_counts.get(rid, 0) + 1
            gwt_counts[rid] = count
            ac_id = f"{rid}.GWT-{count}"
        else:
            ac_no += 1
            while f"AC-{ac_no}" in seen:
                ac_no += 1
            ac_id = f"AC-{ac_no}"
        _push(entries, seen, index, ac_id, text, True)

    if not entries:
        raise NodeFailureError("requirement 工件里没有可解析的验收标准", fatal=True)

    entries.sort(key=lambda item: item[0])
    return [
        {"id": ac_id, "text": text, "gwt": gwt}
        for _, ac_id, text, gwt in entries
    ]


def _test_texts(run_id: str) -> list[tuple[str, str]]:
    """收集测试证据文本：test 工件正文 + verify 节点的事件载荷。

    verify runner 不把结果写回 attempt 行，真实可取的只有两类：
    ``node_finished`` 事件里合并进来的 result（summary / command / output），
    以及 verify 自己 ``emit`` 的 ``node_log.message``。
    """
    texts: list[tuple[str, str]] = []
    artifact = store.read_artifact(run_id, "test")
    if artifact:
        texts.append(("artifact:test", artifact))
    with session_scope() as s:
        rows = (
            s.query(Event)
            .filter(Event.run_id == run_id, Event.type.in_(("node_finished", "node_log")))
            .order_by(Event.seq.asc())
            .all()
        )
        for row in rows:
            payload = row.payload_json or {}
            if row.type == "node_finished":
                label = f"event:node_finished#{row.seq}"
                parts = [
                    str(payload.get("command") or ""),
                    str(payload.get("summary") or ""),
                    str(payload.get("output") or ""),
                ]
            else:
                label = f"event:node_log#{row.seq}"
                parts = [str(payload.get("message") or "")]
            text = "\n".join(part for part in parts if part)
            if text.strip():
                texts.append((label, text))
    return texts


def _parse_test_names(text: str) -> list[str]:
    """从一段输出里抽测试名；只认带用例名的行，``Ran N tests`` 这类汇总不伪造条目。"""
    names: list[str] = []
    for match in _PYTEST_NODE.finditer(text):
        path, node = match.group(1), match.group(2).strip(":")
        if node:
            names.append(f"{path}::{node}")
    for match in _UNITTEST_VERBOSE.finditer(text):
        name, module = match.group(1), match.group(2)
        names.append(f"{module}.{name}")
    for match in _UNITTEST_RESULT.finditer(text):
        name, module = match.group(1), match.group(2)
        names.append(f"{module}.{name}")
    for match in _CARGO_OK.finditer(text):
        names.append(match.group(1))
    return names


def _source_for(name: str, label: str, workspace: Path) -> str:
    """出处优先给工作区里的真实文件路径；找不到就记事件/工件标签。"""
    path_part = name.split("::", 1)[0]
    if path_part.endswith(".py"):
        candidate = workspace / path_part
        if candidate.is_file():
            return path_part
    return label


def collect_test_names(run_id: str) -> dict[str, str]:
    """收集「测试名 → 出处（文件或事件标签）」。

    拿不到证据就返回空 dict，绝不用占位名造覆盖率。
    """
    workspace = store.workspace_dir(run_id)
    found: dict[str, str] = {}
    for label, text in _test_texts(run_id):
        for name in _parse_test_names(text):
            if name not in found:
                found[name] = _source_for(name, label, workspace)
    return found


def _shape(raw: str) -> str:
    """把 AC id 变成可命中的形状：``AC-1`` → ``ac[._-]?1``，``R1.1`` → ``r1[._-]?1``。"""
    parts: list[str] = []
    for char in raw.lower():
        if char in ".-_":
            parts.append("[._-]?")
        elif char.isspace():
            parts.append(r"\s*")
        else:
            parts.append(re.escape(char))
    return "".join(parts)


def _patterns(ac_id: str) -> list[re.Pattern[str]]:
    """AC id 的匹配式；``R3.GWT-1`` 额外接受它所属的 ``R3`` 小节引用。"""
    ids = [ac_id]
    if ".GWT-" in ac_id:
        prefix = ac_id.rsplit(".GWT-", 1)[0]
        if prefix != ac_id:
            ids.append(prefix)
    patterns: list[re.Pattern[str]] = []
    for raw in ids:
        tail = r"(?![0-9.])" if re.fullmatch(r"R\d+", raw) else r"(?![0-9])"
        patterns.append(re.compile(rf"(?<![a-z0-9]){_shape(raw)}{tail}"))
    return patterns


def _matches(patterns: list[re.Pattern[str]], text: str) -> bool:
    lowered = text.lower()
    return any(pattern.search(lowered) for pattern in patterns)


def _read_source(source: str, workspace: Path, cache: dict[str, str]) -> str:
    """读测试文件正文找 docstring/注释里的 AC 引用；事件与工件标签不展开。"""
    if source in cache:
        return cache[source]
    text = ""
    if not source.startswith(("artifact:", "event:")):
        path = Path(source)
        candidate = path if path.is_absolute() else workspace / path
        try:
            if candidate.is_file() and candidate.stat().st_size <= _SOURCE_LIMIT:
                text = candidate.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            text = ""
    cache[source] = text
    return text


def build_map(run_id: str, requirement_text: str, test_names: dict[str, str]) -> dict:
    """为每条 AC 找测试映射。

    判定顺序：AC id（或其 R 小节前缀）出现在测试名/文件路径里 → 出现在测试文件正文里
    （docstring、注释、用例名常量）→ 无映射。两种来源都拿不到证据时状态是 ``missing``。
    """
    entries = parse_ac(requirement_text)
    workspace = store.workspace_dir(run_id)
    cache: dict[str, str] = {}
    items: list[dict] = []

    for entry in entries:
        patterns = _patterns(entry["id"])
        hits: list[str] = []
        for name, source in test_names.items():
            if _matches(patterns, name) or _matches(patterns, source):
                hits.append(name)
                continue
            body = _read_source(source, workspace, cache)
            if body and _matches(patterns, body):
                hits.append(name)
        covered_tests = sorted(dict.fromkeys(hits))
        items.append({
            "ac_id": entry["id"],
            "ac_text": entry["text"],
            "tests": covered_tests,
            "status": "covered" if covered_tests else "missing",
        })

    covered = sum(1 for item in items if item["status"] == "covered")
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "run_id": run_id,
        "items": items,
        "covered": covered,
        "missing": len(items) - covered,
    }


def _require_all(config: dict | None) -> bool:
    """``require_all`` 缺省为 True；只有显式关掉才放宽门禁。"""
    value = (config or {}).get("require_all", True)
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "0", "no", "off")
    return bool(value)


async def run_map(ctx: NodeContext) -> dict:
    """verify 节点的 acceptance_map 模式：解析 → 收集 → 映射 → 落盘 → 门禁。"""
    run_id = ctx.run_id
    requirement_text = store.read_artifact(run_id, "requirement")
    if not requirement_text:
        raise NodeFailureError("缺少 requirement 工件，无法建立验收映射", fatal=True)

    mapping = build_map(run_id, requirement_text, collect_test_names(run_id))
    artifact = store.write_json_artifact(
        run_id, "acceptance_map", mapping,
        created_by=ctx.node_key or "verify", status="draft",
    )
    payload = json.dumps(mapping, ensure_ascii=False, indent=2)
    (store.artifacts_dir(run_id) / "acceptance_map.json").write_text(
        payload + "\n", encoding="utf-8"
    )

    missing = [item["ac_id"] for item in mapping["items"] if item["status"] == "missing"]
    total = len(mapping["items"])
    ratio = f"{mapping['covered']}/{total}"
    require_all = _require_all(ctx.config)
    if missing and require_all:
        raise NodeFailureError(
            "验收标准未映射到测试：" + "、".join(missing), fatal=True
        )
    if missing:
        summary = (
            f"验收映射 {ratio}，未强制全覆盖"
            f"（artifact acceptance_map v{artifact['version']}）"
        )
    else:
        summary = (
            f"验收映射 {ratio} 全覆盖"
            f"（artifact acceptance_map v{artifact['version']}）"
        )
        if not require_all:
            summary += "；未强制全覆盖"
    return {"summary": summary, "artifact": artifact, "map": mapping}


__all__ = [
    "build_map",
    "collect_test_names",
    "parse_ac",
    "run_map",
]
