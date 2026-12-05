"""工件校验：程序的判定权（设计规格 §5.6）。"""
from __future__ import annotations

import re

from app.engine.planner import extract_sections

#: 模块清单表格的第一格：反引号包住的标识符，如 `ui` / `service`（TaskService）。
_MODULE_CELL_RE = re.compile(r"^`([^`\s]+)`")
#: 任务行里的设计引用：`design-section: 3.1 模块清单（domain 行）；4.1 数据模型`
_DESIGN_SECTION_RE = re.compile(r"design-section:\s*([^;\n]*)", re.I)


def _design_modules(design_text: str) -> list[str]:
    """从设计规格的「模块」章节表格里抽模块名（标注「可选」的行不算）。

    只看标题含「模块」的章节（排除「模块依赖」之类）：设计里还有数据模型等表格，
    第一列同样可能是 `id` / `title` 这样反引号标识符，全篇扫描会把字段误当模块。
    章节边界复用 `planner.extract_sections`，不另起一套 Markdown 标题解析。
    """
    sections = extract_sections(design_text)
    lines = design_text.splitlines()
    regions: list[tuple[int, int]] = []
    for index, section in enumerate(sections):
        title = str(section.get("title") or "")
        if "模块" not in title or "依赖" in title:
            continue
        end = len(lines)
        for later in sections[index + 1:]:
            if int(later["level"]) <= int(section["level"]):
                end = max(0, int(later["line"]) - 1)
                break
        regions.append((max(0, int(section["line"]) - 1), end))

    modules: list[str] = []
    for start, end in regions:
        for raw in lines[start:end]:
            if not raw.lstrip().startswith("|") or "可选" in raw:
                continue
            cells = [cell.strip() for cell in raw.strip().strip("|").split("|")]
            if not cells:
                continue
            match = _MODULE_CELL_RE.match(cells[0])
            if match is None:
                continue
            name = match.group(1).strip()
            if name and name not in modules:
                modules.append(name)
    return modules


def _mentions_module(text: str, module: str) -> bool:
    """按标识符边界匹配模块名：避免 `ui` 命中 `build`、`api` 命中 `capital`。"""
    pattern = rf"(?<![A-Za-z0-9_]){re.escape(module)}(?![A-Za-z0-9_])"
    return re.search(pattern, text, re.I) is not None


def _task_coverage_issues(text: str, design_text: str) -> list[str]:
    """设计列出的模块，是否在每个任务的 design-section 里至少被提到一次。"""
    modules = _design_modules(design_text)
    if not modules:
        # 设计里没有可识别的模块表格（或全是可选壳）：没有判据就不判，避免误伤老格式
        return []
    sections = "\n".join(_DESIGN_SECTION_RE.findall(text))
    uncovered = [module for module in modules if not _mentions_module(sections, module)]
    if not uncovered:
        return []
    return [
        "设计模块未被任何任务承接：" + "、".join(uncovered)
        + "（每个非“可选壳”模块至少要有一个任务）"
    ]


def validate_artifact(
    kind: str, body: str, design_text: str | None = None
) -> list[str]:
    issues: list[str] = []
    text = body.strip()
    if len(text) < 200:
        issues.append("正文过短（少于 200 字），请给出完整内容")
    if kind == "requirement":
        ears = re.findall(r"WHEN\s+.+?\s+THE SYSTEM SHALL\s+.+", text)
        if len(ears) < 3:
            issues.append(
                "EARS 需求条目不足 3 条：每条写成 `WHEN <触发> THE SYSTEM SHALL <行为>`"
            )
        if "Given" not in text and "GIVEN" not in text:
            issues.append("缺少 Given/When/Then 验收标准")
    elif kind == "task":
        ids = re.findall(r"<!--[^>]*\bid:\s*([A-Za-z0-9.\-]+)", text)
        if len(ids) < 1:
            issues.append("没有符合格式的任务行：`- [ ] 标题 <!-- id: T1.1; deps: ... -->`")
        if len(ids) != len(set(ids)):
            issues.append("任务 id 重复")
        if design_text:
            issues.extend(_task_coverage_issues(text, design_text))
    elif kind == "design":
        sections = re.findall(r"^#{2,3}\s*\d+(?:\.\d+)*", text, re.M)
        if len(sections) < 3:
            issues.append("设计文档需要至少 3 个编号章节（如 `## 3.1 模块划分`）")
    elif kind == "proposal" and "##" not in text:
        issues.append("方案至少需要章节标题（##）")
    return issues
