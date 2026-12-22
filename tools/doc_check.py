#!/usr/bin/env python3
"""docs/ 集成巡检 —— 只读，不改任何文件。

查五件事：
  1. 编号完整性：D-xxx 决策号、G-xx 术语号、Q-xx 待定号有没有缺口或重号
  2. 编号引用：正文里提到的 D-/G-/Q- 是否真实存在
  3. 章节引用：`spec-xxx.md` §N.M 指向的章节是否存在于目标文件
  4. 文件引用：提到的 docs/ 下 md 文件是否真实存在
  5. 术语状态：glossary 里还有多少条停在「待确认」

不做的事：不检查运行层产物（task.md / test.md 这类运行期才生成的文件）。

用法：python tools/doc_check.py
退出码：0 无 ERROR；1 有 ERROR
"""
from __future__ import annotations

import re
import sys
import pathlib

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = pathlib.Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"

# 运行层产物：运行时才生成，docs 里没有它们，引用它们不算错
RUN_ARTIFACTS = {
    "requirement.md", "design.md", "spec.md", "task.md", "test.md",
    "review.md", "proposal.md", "discussion.md", "CHANGELOG.md",
    "AGENTS.md", "DEVLOG.md", "changelog.md",
}

# 已知「计划中、v1 有意不创建」的文档：引用它们不算错，只做提示
PLANNED_FILES = {
    "spec-artifacts.md",  # D-005 明确列入「其余七份留 v2」
}

errors: list[str] = []
warns: list[str] = []
infos: list[str] = []


def load_docs() -> dict[str, str]:
    if not DOCS.is_dir():
        print(f"找不到 docs 目录：{DOCS}")
        sys.exit(2)
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(DOCS.glob("*.md"))}


TEXTS = load_docs()


# ---------------------------------------------------------------- 1. 编号完整性
def check_sequence(label: str, nums: list[int], width: int, start: int = 1) -> list[int]:
    counts: dict[int, int] = {}
    for n in nums:
        counts[n] = counts.get(n, 0) + 1

    for num, cnt in sorted(counts.items()):
        if cnt > 1:
            errors.append(f"{label} 重号：{num:0{width}d} 出现 {cnt} 次")

    if not counts:
        warns.append(f"{label} 一条都没解析到")
        return []

    top = max(counts)
    missing = [n for n in range(start, top + 1) if n not in counts]
    if missing:
        gap = "、".join(f"{n:0{width}d}" for n in missing)
        errors.append(f"{label} 缺号：{gap}（共 {len(missing)} 个）")

    infos.append(f"{label}：{len(counts)} 条，范围 {start:0{width}d}–{top:0{width}d}")
    return sorted(counts)


dec_text = TEXTS.get("DECISIONS.md", "")
glo_text = TEXTS.get("glossary.md", "")

# 决策定义行，排除文档开头的模板示例
d_defs = [
    m.group(1)
    for m in re.finditer(r"^##\s+(D-\d{3})\b(.*)$", dec_text, re.M)
    if "<一句话决策>" not in m.group(2)
]
# 待定项定义行：只认「## 待定」章节下的表行（「## 建议」里的同号是历史倾向记录，不是定义）
q_defs: list[str] = []
_in_pending = False
for _line in dec_text.splitlines():
    if _line.startswith("## "):
        _in_pending = "待定" in _line
    elif _in_pending:
        _m = re.match(r"^\|\s*(?:~~)?(Q-\d{2})(?:~~)?\s*\|", _line)
        if _m:
            q_defs.append(_m.group(1))
# 术语定义行
g_defs = re.findall(r"^\|\s*(G-\d{2,3})\s*\|", glo_text, re.M)

d_nums = check_sequence("D 决策号", [int(x[2:]) for x in d_defs], 3)
q_nums = check_sequence("Q 待定号", [int(x[2:]) for x in q_defs], 2)
g_nums = check_sequence("G 术语号", [int(x[2:]) for x in g_defs], 2)

D_SET = {f"D-{n:03d}" for n in d_nums}
Q_SET = {f"Q-{n:02d}" for n in q_nums}
G_SET = {f"G-{n:02d}" for n in g_nums}


# ---------------------------------------------------------------- 2. 编号引用
def scan_id_refs() -> None:
    for name, text in TEXTS.items():
        for lineno, line in enumerate(text.splitlines(), 1):
            if re.match(r"^##\s+D-\d{3}\b", line):
                continue
            if re.match(r"^\|\s*(?:~~)?(G|Q)-\d{2,3}", line):
                continue
            for tok in set(re.findall(r"\bD-\d{3}\b", line)):
                if tok not in D_SET:
                    errors.append(f"{name}:{lineno} 引用了不存在的决策 {tok}")
            for tok in set(re.findall(r"\bG-\d{2,3}\b", line)):
                if tok not in G_SET:
                    errors.append(f"{name}:{lineno} 引用了不存在的术语 {tok}")
            for tok in set(re.findall(r"\bQ-\d{2}\b", line)):
                if tok not in Q_SET:
                    errors.append(f"{name}:{lineno} 引用了不存在的待定项 {tok}")


# ---------------------------------------------------------------- 3. 章节引用
def headings(name: str) -> set[str]:
    out = set()
    for line in TEXTS[name].splitlines():
        m = re.match(r"^#{2,5}\s+(\d+(?:\.\d+)*)[.、\s]", line)
        if m:
            out.add(m.group(1))
    return out


HEADINGS = {name: headings(name) for name in TEXTS}


def scan_section_refs() -> None:
    # 文件名可省 .md（如「spec-ui §6」），匹配基础名再补齐
    md = re.compile(r"\b(spec-[a-z0-9-]+)(?:\.md)?\b")
    sec = re.compile(r"§\s*(\d+(?:\.\d+)*)")

    for name, text in TEXTS.items():
        # 只查 spec 之间的引用；讨论稿里的 § 指向运行层产物，跳过
        if not name.startswith("spec-"):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for sm in sec.finditer(line):
                owners = list(md.finditer(line[: sm.start()]))
                owner = (owners[-1].group(1) + ".md") if owners else name
                if owner in RUN_ARTIFACTS:
                    continue
                if owner not in TEXTS:
                    errors.append(f"{name}:{lineno} §{sm.group(1)} 指向不存在的文件 {owner}")
                    continue
                num = sm.group(1)
                hs = HEADINGS[owner]
                if num in hs:
                    continue
                if any(h.startswith(num + ".") for h in hs):
                    continue
                errors.append(f"{name}:{lineno} §{num} 在 {owner} 里找不到对应章节")


# ---------------------------------------------------------------- 4. 文件引用
planned_hits: list[str] = []


def scan_file_refs() -> None:
    for name, text in TEXTS.items():
        for lineno, line in enumerate(text.splitlines(), 1):
            for base in set(re.findall(r"\b(spec-[a-z0-9-]+)\b", line)):
                target = base + ".md"
                if target in TEXTS:
                    continue
                if target in PLANNED_FILES:
                    planned_hits.append(f"{name}:{lineno} → {target}")
                    continue
                errors.append(f"{name}:{lineno} 引用了不存在的文件 {base}")
            for tok in set(re.findall(r"\]\(\.?/?([A-Za-z0-9_][^)\s]*\.md)\)", line)):
                target = tok.split("#")[0]
                if target in RUN_ARTIFACTS:
                    continue
                if (DOCS / target).exists() or target in TEXTS:
                    continue
                if target in PLANNED_FILES:
                    planned_hits.append(f"{name}:{lineno} → {target}")
                    continue
                errors.append(f"{name}:{lineno} 链接指向不存在的文件 {tok}")


# ---------------------------------------------------------------- 5. 术语状态
def check_term_status() -> None:
    pending, confirmed, superseded = [], [], []
    for line in glo_text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 7 or not re.fullmatch(r"G-\d{2,3}", cells[0]):
            continue
        status = cells[-1]
        if status.startswith("superseded"):
            superseded.append(cells[0])
        elif "已定" in status:
            confirmed.append(cells[0])
        else:
            pending.append(cells[0])

    infos.append(
        f"术语状态：已定 {len(confirmed)} 条 / superseded {len(superseded)} 条 / "
        f"待确认 {len(pending)} 条"
    )
    if pending:
        head = "、".join(pending[:10])
        more = f" …共 {len(pending)} 条" if len(pending) > 10 else ""
        warns.append(f"术语仍标「待确认」：{head}{more}")


# ---------------------------------------------------------------- 6. 状态头依据
def check_basis() -> None:
    for name, text in TEXTS.items():
        if not name.startswith("spec-"):
            continue
        head = "\n".join(text.splitlines()[:8])
        refs = re.findall(r"\bD-\d{3}\b", head)
        bad = [r for r in refs if r not in D_SET]
        if bad:
            errors.append(f"{name} 状态头引用了不存在的决策：{'、'.join(bad)}")
        if not refs:
            warns.append(f"{name} 状态头没有标依据决策")


scan_id_refs()
scan_section_refs()
scan_file_refs()
check_term_status()
check_basis()

if planned_hits:
    head = "；".join(planned_hits[:4])
    more = f" …共 {len(planned_hits)} 处" if len(planned_hits) > 4 else ""
    infos.append(f"引用「计划中、v1 不创建」的文档：{head}{more}")


# ---------------------------------------------------------------- 输出
def dump(title: str, items: list[str]) -> None:
    if not items:
        return
    print(f"\n{'=' * 62}\n{title}（{len(items)}）\n{'=' * 62}")
    for it in items:
        print(f"  - {it}")


print(f"巡检目录：{DOCS}")
print(f"扫描文件：{len(TEXTS)} 份")

dump("ERROR · 必须修", errors)
dump("WARN · 建议看", warns)
print(f"\n{'=' * 62}\nINFO\n{'=' * 62}")
for it in infos:
    print(f"  - {it}")

print(f"\n结论：{len(errors)} 个 ERROR，{len(warns)} 个 WARN")
sys.exit(1 if errors else 0)
