"""工作区取证：按文件/小节/uid 找证据。"""

from __future__ import annotations

import re

from app.engine.roles import support

_FILE_RE = re.compile(
    r"[\w./\\-]+\.(?:py|pyi|ts|tsx|js|jsx|mjs|md|json|ya?ml|toml|ini|cfg|css|scss|html|"
    r"sql|sh|ps1|bat|go|rs|java|kt|swift|rb|php|c|h|cpp|hpp)\b",
    re.I,
)

_SECTION_RE = re.compile(
    r"(?:§\s*\d+(?:\.\d+)*|\b\d+\.\d+(?:\.\d+)*\b|第\s*\d+\s*[章节条]|第\s*\d+\s*行|\bL\d+\b)"
)

_UID_RE = re.compile(r"\b(?:T|TC|AC|R|D)[-._]?\d+(?:\.\d+)*\b")

_SKIP_DIRS = frozenset(
    {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build",
     ".pytest_cache", ".mypy_cache", ".idea", "target", ".next", "coverage"}
)

_SCAN_LIMIT = 3000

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
