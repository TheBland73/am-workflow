"""修订稿的定向补齐（只补缺的章节，不再要求作者整篇重写）。

整篇重写要花掉一次完整的输出额度，长方案很容易再次被 max_tokens 腰斩；补齐只要求
缺失的那几节，输出短得多，也不会覆盖已经写好的内容。这里只做纯文本处理，便于单测。
"""

from __future__ import annotations

from app.engine.validate import validate_artifact
from app.meeting import proposal

REVISION_NOTE = "## 修改说明"


def _split_sections(text: str) -> tuple[str, list[tuple[str, str]]]:
    """按二级标题把 Markdown 切块，返回（第一个标题前的内容，[(标题, 整块)]）。

    整块保留标题行：补齐回来的小节原样插进稿子里，不再重新拼标题。
    围栏代码块里的 `## 示例` 不算章节——那只是稿子里抄的一段输出，按它判「这节已经有」
    就会漏补真正的章节。
    """
    head: list[str] = []
    blocks: list[list[str]] = []
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        if not fenced and line.startswith("## "):
            blocks.append([line])
        elif blocks:
            blocks[-1].append(line)
        else:
            head.append(line)
    return ("\n".join(head).strip(),
            [(block[0].strip(), "\n".join(block).strip()) for block in blocks])


def _titles(draft: str) -> set[str]:
    """稿子里真实存在的章节标题（行首二级标题，尾巴空白抹掉不参与比较）。"""
    return {title.rstrip() for title, _block in _split_sections(draft)[1]}


def _missing_titles(draft: str) -> list[str]:
    """缺哪些章节：六个正文小节按规范顺序在前，「## 修改说明」按惯例排在最后。"""
    present = _titles(draft)
    titles = [title for title in proposal.PROPOSAL_SECTIONS if title.rstrip() not in present]
    if REVISION_NOTE not in present:
        titles.append(REVISION_NOTE)
    return titles


def _fill_request(missing: list[str], draft: str) -> str:
    """补齐调用的提示片段：只有缺失清单与已有标题，不带整篇稿。

    再塞一遍全文，等于把刚才撞上限的那次请求原样重发一遍；作者只需要知道还缺什么。
    """
    listing = "\n".join(f"- {title}" for title in missing)
    present = "、".join(title for title, _block in _split_sections(draft)[1]) or "（无）"
    return (f"## 需要补写的章节（标题逐字照抄）\n{listing}\n\n"
            f"## 当前稿已有的章节\n{present}")


def _merge_missing_sections(draft: str, reply: str, missing: list[str]) -> str:
    """把补齐回复里标题命中的章节块并进 draft，其余块一律丢弃。

    只增不改：模型若顺手重写了已有章节，这里不采纳它的版本，原稿内容不会被覆盖；
    未在缺失清单里的块也丢掉，避免一次补齐反而把稿子改成另一种结构。
    正文小节按 PROPOSAL_SECTIONS 的顺序落位，「## 修改说明」放在开头之后第一段。
    """
    wanted = set(missing)
    provided = {title: block for title, block in _split_sections(reply)[1] if title in wanted}
    if not provided:
        return draft
    head, sections = _split_sections(draft)
    note = provided.pop(REVISION_NOTE, None)
    order = {title: index for index, title in enumerate(proposal.PROPOSAL_SECTIONS)}
    for title in proposal.PROPOSAL_SECTIONS:
        block = provided.get(title)
        if block is None:
            continue
        rank = order[title]
        position = len(sections)
        for index, (existing, _text) in enumerate(sections):
            existing_rank = order.get(existing)
            if existing_rank is not None and existing_rank > rank:
                position = index
                break
        sections.insert(position, (title, block))
    parts = [head, note, *(block for _title, block in sections)]
    return "\n\n".join(part for part in parts if part)


def _revision_issues(draft: str, *, repaired: bool) -> list[str]:
    """合并后的完整校验：工件校验 + 六节齐全 + 修改说明。

    repaired 只影响文案：补齐过一次还缺，说明这次补丁也没补全，得让人一眼看出来。
    """
    issues = validate_artifact("proposal", draft)
    present = _titles(draft)
    missing = [title for title in proposal.PROPOSAL_SECTIONS if title.rstrip() not in present]
    if missing:
        hint = "（已定向补齐一次仍缺少）" if repaired else ""
        issues.append(f"方案缺少这些章节{hint}：" + "、".join(missing))
    if REVISION_NOTE not in present:
        issues.append("修订版缺少「## 修改说明」一节")
    return issues


def _truncation_message(result: dict, draft: str, *, repaired: bool) -> str:
    """被截断时的文案：先说截断，再说还缺什么。

    截断与「模型没按要求写全」是两种病因，共用一句话会让上层按同一原因熔断，
    于是续写已经救回来一半的节点也被判死。
    """
    stop_reason = str(result.get("stop_reason") or "未知")
    tokens = result.get("output_tokens")
    continuations = int(result.get("continuations") or 0)
    message = (f"修订输出被截断：stop_reason={stop_reason}，"
               f"output_tokens={'未知' if tokens is None else tokens}；"
               f"已自动续写 {continuations} 次仍不完整")
    if repaired:
        message += "；定向补齐后仍未通过校验"
    missing = _missing_titles(draft)
    if missing:
        message += "；仍缺：" + "、".join(missing)
    return message


def _revise_failure_message(result: dict, draft: str, *, repaired: bool) -> str:
    """按病因选文案：被截断就说截断，不能再说成「方案缺少这些章节」。"""
    if result.get("truncated"):
        return _truncation_message(result, draft, repaired=repaired)
    return "修订后的方案校验未通过：" + "；".join(_revision_issues(draft, repaired=repaired))
