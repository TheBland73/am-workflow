#!/usr/bin/env python3
"""#42 验收：evaluation-spec 规格文档契约（D-098 独立编写）。

检查 docs-only 工单 #42 的验收面：
- docs/spec-evaluation.md 存在、非占位，且覆盖 11 个顶层主题；
- prompt §1 的 7 条最终决定落盘（8 角色/三席、目录/不可变、GoalSnapshot/主链、
  P-EVALUATION、evaluation-decision、v1 范围、规格先行与 E01–E20）；
- E01–E20 逐项存在，11 个契约模型与 Review/Finding 字段齐全；
- 报告模板 se.evaluation.report.v1 的固定八节顺序、空值规则、禁止自拟章节；
- 同步文档 spec-execution / spec-doc-contracts / spec-orchestrator / spec-runtime /
  spec-ui / spec-infra / DECISIONS / glossary 的契约一致；
- 当前规格无「固定七角色」「max_revisions 默认不是 2」等明显矛盾；
- 所有涉及文档均为合法 UTF-8 且非空。

脚本只读文档，不导入实现，不修改任何文件。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DOCS = REPO / "docs"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

DOC_NAMES = (
    "spec-evaluation.md",
    "spec-execution.md",
    "spec-doc-contracts.md",
    "spec-orchestrator.md",
    "spec-runtime.md",
    "spec-ui.md",
    "spec-infra.md",
    "DECISIONS.md",
    "glossary.md",
)

ROLE8_PATTERN = (
    r"第\s*8\s*个?\s*角色|第八个?角色|8\s*个(?:固定)?角色|八个角色|"
    r"8th\s+role|eight\s+roles|新增[^\n]{0,20}角色"
)

TOPICS = {
    "范围/目标": r"范围|目标|定位|Scope|Goal|概述|结论|背景",
    "术语/角色": r"术语|角色|职责|席位|Terms|Role|evaluator",
    "存储布局": r"存储|目录|布局|落盘|文件|Storage|Layout",
    "冻结输入与哈希/不可变": r"冻结|哈希|不可变|快照|Frozen|Hash|Immutab",
    "数据模型/Schema 版本": r"模型|schema|数据结构|契约|版本|Model",
    "确定性规则引擎": r"规则|引擎|裁决|决定|Rule|Engine",
    "人工决定": r"人工决定|人工|HumanDecision|Human Decision|人的决定",
    "报告模板": r"报告|模板|report|template",
    "集成接缝/状态": r"集成|接缝|状态|编排|流程|图|P-EVALUATION|P-GOAL|Integration|State",
    "可观测性": r"可观测|观测|日志|事件|统计|指标|Observ",
    "测试/验收": r"测试|验收|E01|E20|Test|Acceptance",
}

REPORT_HEADINGS = (
    "## 1. 本轮评价是什么",
    "## 2. 自动结论与下一步",
    "## 3. 需要处理的问题",
    "## 4. 待人工决定",
    "## 5. 各评审席位的意见",
    "## 6. 与上一轮相比",
    "## 7. 决定依据与待补事项",
    "## 8. 去哪里核对原件",
)

CONTRACT_MODELS = (
    "GoalSnapshot",
    "ProposalRevision",
    "EvaluationPlan",
    "EvaluationRound",
    "Review",
    "Finding",
    "Decision",
    "RevisionRequest",
    "AuthorResponse",
    "HumanDecision",
    "AcceptanceRecord",
)

REVIEW_FIELDS = (
    "severity",
    "kind",
    "category",
    "target",
    "claim",
    "evidence",
    "rationale",
    "missing_material",
    "required_change",
    "affected_goal_or_rule",
    "status",
    "prior_finding_reviews",
)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(f"#42 {message}")


def _read_doc(name: str) -> str:
    path = DOCS / name
    _require(path.is_file(), f"缺少必需文档 docs/{name}（期望存在且非空）")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise AssertionError(f"#42 docs/{name} 无法按 UTF-8 读取：{exc}") from exc
    _require(bool(text.strip()), f"docs/{name} 为空")
    return text


def _has_regex(text: str, pattern: str, flags: int = 0) -> bool:
    return bool(re.search(pattern, text, flags))


def _has_word(text: str, word: str, flags: int = 0) -> bool:
    pattern = rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])"
    return bool(re.search(pattern, text, flags))


def _word_pattern(word: str) -> str:
    escaped = re.escape(word)
    return rf"(?<![A-Za-z0-9_.-]){escaped}(?![A-Za-z0-9_-]|\.[a-z])"


def _has_field_like(text: str, word: str) -> bool:
    return bool(re.search(_word_pattern(word), text))


def _around(
    text: str,
    anchor: str,
    target: str,
    *,
    before: int = 400,
    after: int = 800,
    flags: int = 0,
) -> bool:
    anchor_re = re.compile(anchor, flags)
    target_re = re.compile(target, flags)
    for match in anchor_re.finditer(text):
        start = max(0, match.start() - before)
        end = min(len(text), match.end() + after)
        if target_re.search(text[start:end]):
            return True
    return False


def _require_tokens(text: str, tokens: tuple[str, ...], label: str) -> None:
    missing = [token for token in tokens if token not in text]
    _require(not missing, f"{label} 缺少必需标识：{', '.join(missing)}")


def _has_section(text: str, pattern: str) -> bool:
    for line in text.splitlines():
        if re.match(r"^#{1,3}\s+", line) and re.search(pattern, line, re.IGNORECASE):
            return True
    return False


def _has_three_seat_contract(text: str) -> bool:
    zh_names = (
        "需求与范围" in text
        and "交付与验证" in text
        and bool(re.search(r"技术(?:可行性)?与风险|技术与风险|技术可行性与风险", text))
    )
    phrase = bool(
        re.search(
            r"固定三(?:个)?(?:评审)?席位|三席|三个(?:固定)?(?:评审)?席位|"
            r"three\s+(?:fixed\s+)?seats",
            text,
            re.IGNORECASE,
        )
    )
    codes = all(_has_field_like(text, seat) for seat in ("requirement", "feasibility", "delivery"))
    return zh_names or phrase or codes


def _near_evaluation(text: str, pattern: str) -> bool:
    return _around(
        text,
        r"evaluation|evaluations/|评价|evaluation-decision",
        pattern,
        before=8000,
        after=8000,
        flags=re.IGNORECASE,
    )


def _glossary_has_term(text: str, term: str) -> bool:
    return bool(re.search(rf"^\s*\|.*{re.escape(term)}", text, re.MULTILINE))


def _extract_new_decisions(text: str) -> str:
    headers = list(re.finditer(r"^##\s+D-(\d+)\b.*$", text, re.MULTILINE))
    numbers = [int(match.group(1)) for match in headers]
    _require(bool(numbers), "docs/DECISIONS.md 未找到任何 ## D-<n> 决策条目")
    latest = max(numbers)
    _require(
        latest > 104,
        f"docs/DECISIONS.md 未新增 D-104 之后的决策（当前最大 D-{latest}）",
    )
    parts: list[str] = []
    for index, match in enumerate(headers):
        if int(match.group(1)) <= 104:
            continue
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        parts.append(text[match.start() : end])
    new_text = "\n".join(parts)
    _require(
        _has_word(new_text, "evaluator"),
        "docs/DECISIONS.md 新增决策未记录 evaluator（第 8 角色）",
    )
    _require(
        _has_regex(new_text, ROLE8_PATTERN, re.IGNORECASE),
        "docs/DECISIONS.md 新增决策未记录第 8 角色的决定",
    )
    _require(
        _has_regex(new_text, r"评价|evaluation", re.IGNORECASE),
        "docs/DECISIONS.md 新增决策未记录评价 v1 契约",
    )
    contract_tokens = (
        "targets/",
        "evaluations/",
        "acceptances/",
        "GoalSnapshot",
        "AcceptanceRecord",
        "evaluation-decision",
        "se.evaluation.report.v1",
        "P-EVALUATION",
        "max_revisions",
        "human-decisions/",
    )
    hits = [token for token in contract_tokens if token in new_text]
    _require(
        len(hits) >= 2,
        f"docs/DECISIONS.md 新增决策未记录足够评价契约选择（命中：{hits}）",
    )
    return new_text


def _check_eval_spec(spec: str, new_decisions_text: str) -> None:
    lines = [line for line in spec.splitlines() if line.strip()]
    compact = re.sub(r"\s+", "", spec)
    _require(
        len(lines) >= 60 and len(compact) >= 4000,
        f"docs/spec-evaluation.md 篇幅不足（{len(lines)} 非空行 / {len(compact)} 非空白字符），"
        "不像实质规格文档",
    )
    h2_count = sum(1 for line in spec.splitlines() if re.match(r"^##\s+\S", line))
    _require(
        h2_count >= 8,
        f"docs/spec-evaluation.md 顶层章节不足（仅 {h2_count} 个 ## 标题，至少 8 个）",
    )
    for topic, pattern in TOPICS.items():
        _require(
            _has_section(spec, pattern),
            f"docs/spec-evaluation.md 缺少覆盖「{topic}」的章节标题（匹配 /{pattern}/）",
        )

    # 决定 (a)：第 8 角色 evaluator + 三个固定席位同一角色模板
    _require(_has_word(spec, "evaluator"), "docs/spec-evaluation.md 未出现 evaluator 角色")
    _require(
        _has_regex(spec, ROLE8_PATTERN, re.IGNORECASE),
        "docs/spec-evaluation.md 未说明 evaluator 是第 8 个角色",
    )
    _require_tokens(
        spec,
        ("requirement", "feasibility", "delivery"),
        "docs/spec-evaluation.md 固定三席",
    )
    _require(
        _around(
            spec,
            r"evaluator",
            r"同一[^\n]{0,60}模板|同一个[^\n]{0,60}模板|同一套[^\n]{0,60}(?:模板|提示)|"
            r"共用[^\n]{0,60}模板|三席.{0,20}共用|三个席位.{0,20}共用|"
            r"same[^\n]{0,40}template|single[^\n]{0,30}template|shared[^\n]{0,30}template",
            before=600,
            after=600,
            flags=re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 未说明三席共用同一 evaluator 角色模板/同一套模板",
    )

    # 决定 (b)：运行级目录、记录文件、可读副本与不可变性
    _require_tokens(
        spec,
        (
            "targets/",
            "evaluations/",
            "acceptances/",
            "goal.json",
            "plan.json",
            "input-snapshot.json",
            "reviews/",
            "decision.json",
            "evaluation.md",
            "revision-request.json",
            "author-response.json",
            "human-decisions/",
            "proposal-0001-r1",
        ),
        "docs/spec-evaluation.md 存储布局/评价记录文件",
    )
    _require(
        "artifacts/proposal.md" in spec,
        "docs/spec-evaluation.md 未说明 artifacts/proposal.md 的定位",
    )
    _require(
        _around(
            spec,
            r"artifacts/proposal\.md|proposal\.md",
            r"副本|readable copy|当前可读|只保留",
            before=400,
            after=400,
            flags=re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 未说明 artifacts/proposal.md 只保留为当前可读副本",
    )
    _require(
        _around(
            spec,
            r"artifacts/proposal\.md|proposal\.md",
            r"唯一|sole|冻结快照|frozen|不可变|不能读取|不得作为|"
            r"不是[^\n]{0,20}(?:唯一|sole)|not[^\n]{0,20}(?:sole|only)",
            before=400,
            after=400,
            flags=re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 未说明评价不得把可变 proposal.md 当作唯一输入",
    )
    _require(
        _has_regex(spec, r"不可变|immutable", re.IGNORECASE),
        "docs/spec-evaluation.md 未说明记录不可变",
    )
    _require(
        _has_regex(spec, r"SHA-?256|sha256", re.IGNORECASE),
        "docs/spec-evaluation.md 未说明 SHA-256 哈希",
    )
    _require(
        _has_regex(spec, r"哈希|hash", re.IGNORECASE),
        "docs/spec-evaluation.md 未说明内容哈希",
    )
    _require(
        _has_regex(spec, r"冻结|frozen", re.IGNORECASE),
        "docs/spec-evaluation.md 未说明冻结输入",
    )

    # 决定 (c)：P-GOAL + goal.json + 锚点 + 规划主链
    _require_tokens(
        spec,
        ("P-GOAL", "goal.json", "DC-01", "CON-01"),
        "docs/spec-evaluation.md GoalSnapshot 规划任务/锚点",
    )
    normalized = spec.replace("`", "")
    arrow = r"\s*(?:→|⟶|⇒|➜|➔|➡|-->|->|=>)\s*"
    sep = r"\s*[,，、/&]\s*"
    pair = (
        rf"(?:\{{\s*(?:P-DESIGN{sep}P-TEST|P-TEST{sep}P-DESIGN)\s*\}}|"
        rf"(?:P-DESIGN{sep}P-TEST|P-TEST{sep}P-DESIGN))"
    )
    chain = (
        rf"P-DISCUSSION{arrow}P-GOAL{arrow}P-PROPOSAL{arrow}P-EVALUATION{arrow}"
        rf"P-REQUIREMENT{arrow}P-SPEC{arrow}{pair}{arrow}P-TASK"
    )
    _require(
        bool(re.search(chain, normalized, re.DOTALL)),
        "docs/spec-evaluation.md 未给出规划主链 "
        "P-DISCUSSION → P-GOAL → P-PROPOSAL → P-EVALUATION → P-REQUIREMENT → "
        "P-SPEC → {P-DESIGN, P-TEST} → P-TASK（允许箭头/空白差异）",
    )

    # 决定 (d)：P-EVALUATION 原子子流程、独立调用、确定性规则、预算、接受门
    _require(
        _around(
            spec,
            r"P-EVALUATION",
            r"原子|atomic|子流程|subflow|独立任务",
            before=600,
            after=1000,
            flags=re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 未说明 P-EVALUATION 是原子子流程",
    )
    _require(
        _has_regex(
            spec,
            r"三次独立|三席独立|(?:三|3)\s*(?:次|个|位)?\s*(?:独立|分别|并行)"
            r"[^\n]{0,40}(?:调用|评审|席位)|独立调用|独立上下文|彼此不可见|互相不可见|"
            r"相互不可见|不(?:能|得)?(?:读取|查看)[^\n]{0,20}(?:其他|另外).{0,10}席位|"
            r"independent",
            re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 未说明三个席位是独立调用/独立上下文",
    )
    _require(
        _has_regex(
            spec,
            r"确定性|纯函数|纯代码|deterministic|不调用模型|不用语言模型",
            re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 未说明由确定性/纯代码规则计算结论",
    )
    for outcome in ("pass", "revise", "needs_human"):
        _require(
            _has_word(spec, outcome),
            f"docs/spec-evaluation.md 缺少自动结果枚举 {outcome}",
        )
    _require_tokens(
        spec,
        ("RevisionRequest", "AuthorResponse"),
        "docs/spec-evaluation.md 返工契约",
    )
    _require(
        _has_regex(
            spec,
            r"新快照|新的快照|new snapshot|冻结[^\n]{0,20}快照|新修订[^\n]{0,15}快照",
            re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 未说明 AuthorResponse 后冻结成新快照",
    )
    _require(
        _has_word(spec, "max_revisions"),
        "docs/spec-evaluation.md 未出现 max_revisions 配置",
    )
    _require(
        _around(
            spec,
            r"max_revisions",
            r"默认[^\n]{0,60}(?:2|两)|(?:2|两)[^\n]{0,40}默认|="
            r"\s*2(?![0-9])|\|\s*2\s*\||default[^\n]{0,30}2",
            before=200,
            after=400,
            flags=re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 未说明 max_revisions 默认值为 2",
    )
    _require(
        _has_regex(spec, r"技术(?:性)?重试|技术失败|technical\s+retr", re.IGNORECASE),
        "docs/spec-evaluation.md 未区分技术重试",
    )
    _require(
        _has_regex(
            spec,
            r"修改预算|业务(?:修改)?预算|方案修改轮数|修改轮数|revision\s+budget",
            re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 未定义业务修改预算/轮数",
    )
    _require(
        _has_regex(
            spec,
            r"(?:技术(?:性)?重试|技术失败|technical\s+retr)[\s\S]{0,400}?"
            r"(?:不消耗|不算|不计入|不占用|分开|独立|does\s+not\s+consume)"
            r"[\s\S]{0,150}?(?:修改预算|业务预算|修改轮数|预算|revision\s+budget)|"
            r"(?:技术(?:性)?重试|技术失败|technical\s+retr)[\s\S]{0,120}?"
            r"(?:修改预算|业务预算|修改轮数|预算|revision\s+budget)[\s\S]{0,80}?"
            r"(?:不消耗|不算|不计入|不占用|分开|独立|separate|does\s+not\s+consume)|"
            r"(?:修改预算|业务预算|修改轮数|revision\s+budget)[\s\S]{0,250}?"
            r"(?:不消耗|不算|不计入|分开|独立|separate)[\s\S]{0,250}?"
            r"(?:技术(?:性)?重试|技术失败)",
            re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 未说明技术重试不消耗业务修改预算/两者分开计数",
    )
    _require(
        _has_word(spec, "AcceptanceRecord"),
        "docs/spec-evaluation.md 缺少 AcceptanceRecord",
    )
    _require(
        _around(spec, r"P-REQUIREMENT", r"AcceptanceRecord", before=800, after=800),
        "docs/spec-evaluation.md 未把 P-REQUIREMENT 与 AcceptanceRecord 关联",
    )
    _require(
        _around(
            spec,
            r"AcceptanceRecord",
            r"解锁|unlock|gate|门|必须|只有|仅|允许|启动|P-REQUIREMENT|需求阶段",
            before=600,
            after=800,
            flags=re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 未说明只有有效 AcceptanceRecord 才解锁 P-REQUIREMENT",
    )

    # 决定 (e)：evaluation-decision 控制命令
    _require(
        "evaluation-decision" in spec,
        "docs/spec-evaluation.md 缺少 evaluation-decision 控制命令",
    )
    for field in ("evaluation_id", "decision", "reason", "required_changes"):
        _require(
            _around(
                spec,
                r"evaluation-decision",
                _word_pattern(field),
                before=2500,
                after=3500,
            ),
            f"docs/spec-evaluation.md 的 evaluation-decision 命令缺少字段 {field}",
        )
    for value in ("accept", "request_revision", "terminate", "retry_evaluation"):
        _require(
            _around(
                spec,
                r"evaluation-decision",
                _word_pattern(value),
                before=2500,
                after=3500,
            ),
            f"docs/spec-evaluation.md 的 evaluation-decision 决策枚举缺少 {value}",
        )
    _require_tokens(
        spec,
        ("control/", "done/", "rejected/", "reason.json"),
        "docs/spec-evaluation.md 控制通道复用",
    )
    _require(
        _has_regex(spec, r"幂等|idempot", re.IGNORECASE),
        "docs/spec-evaluation.md 未说明 evaluation-decision 幂等规则",
    )

    # 决定 (f)：v1 范围 proposal→requirement、离线验证、不改 UI
    plain = spec.replace("`", "")
    _require(
        _has_regex(
            plain,
            r"proposal\s*(?:→|⟶|⇒|-->|->|到|至)\s*requirement|"
            r"(?:只|仅|仅限|限定)[^\n。]{0,80}(?:proposal|建设方案|提案)"
            r"[^\n。]{0,100}(?:requirement|需求规格|需求)",
            re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 未说明 v1 只评价 proposal → requirement 这一道门",
    )
    _require(
        _has_regex(spec, r"离线|offline", re.IGNORECASE),
        "docs/spec-evaluation.md 未说明离线验证",
    )
    _require(
        _has_regex(
            spec,
            r"(?:不|无|未)(?:改|修改|变更|动|做|接)[^\n。]{0,12}(?:UI|页面|前端)|"
            r"(?:UI|页面|前端)[^\n。]{0,40}(?:不改|不变|无变更|保持|后续阶段)|"
            r"no\s+UI\s+change|阶段\s*4",
            re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 未说明 v1 不改 UI/页面",
    )

    # 决定 (g)：规格先行
    _require(
        _has_regex(
            spec + "\n" + new_decisions_text,
            r"规格先行|先规格|规格先于|先写规格|spec[- ]first|contract[- ]first|"
            r"契约先行|文档先行|先[^\n]{0,10}规格[^\n]{0,10}后[^\n]{0,10}实现|"
            r"规格是[^\n]{0,20}(?:唯一|权威)",
            re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 或新增决策未体现「规格先行」",
    )

    # E01–E20 逐项存在且有期望行为描述
    for number in range(1, 21):
        eid = f"E{number:02d}"
        matches = list(re.finditer(rf"(?<![A-Za-z0-9]){eid}(?![0-9])", spec))
        _require(
            bool(matches),
            f"docs/spec-evaluation.md 缺少验收规则/用例 {eid}",
        )
        window = spec[matches[0].start() : matches[0].start() + 500]
        residue = re.sub(r"E\d{2}", "", window)
        residue = re.sub(r"\s+", "", residue)
        _require(
            len(residue) >= 10,
            f"docs/spec-evaluation.md 的 {eid} 只有编号，没有期望行为描述",
        )

    # 契约模型
    for model in CONTRACT_MODELS:
        _require(
            _has_word(spec, model),
            f"docs/spec-evaluation.md 缺少契约模型 {model}",
        )

    # Review / Finding 字段与枚举、prior_finding_reviews
    for field in REVIEW_FIELDS:
        _require(
            _has_field_like(spec, field),
            f"docs/spec-evaluation.md 缺少 Review/Finding 字段 {field}",
        )
    for token in ("blocking", "advisory"):
        _require(
            _around(
                spec,
                r"(?<![A-Za-z0-9_])severity(?![A-Za-z0-9_])",
                _word_pattern(token),
                before=300,
                after=1000,
            ),
            f"docs/spec-evaluation.md 的 severity 未记录枚举 {token}",
        )
    for token in ("fixable", "owner_decision"):
        _require(
            _around(
                spec,
                r"(?<![A-Za-z0-9_])kind(?![A-Za-z0-9_])",
                _word_pattern(token),
                before=300,
                after=1000,
            ),
            f"docs/spec-evaluation.md 的 kind 未记录枚举 {token}",
        )
    for token in ("open", "resolved", "withdrawn", "waived"):
        _require(
            _around(
                spec,
                r"(?<![A-Za-z0-9_])status(?![A-Za-z0-9_])",
                _word_pattern(token),
                before=300,
                after=1000,
            ),
            f"docs/spec-evaluation.md 的 Finding.status 未记录枚举 {token}",
        )
    _require(
        _has_regex(spec, r"prior_finding_reviews"),
        "docs/spec-evaluation.md 缺少 prior_finding_reviews",
    )
    _require(
        _around(spec, r"prior_finding_reviews", r"resolution", before=300, after=1200),
        "docs/spec-evaluation.md 的 prior_finding_reviews 缺少 resolution 字段",
    )
    for token in ("resolved", "unresolved", "withdrawn"):
        _require(
            _around(
                spec,
                r"prior_finding_reviews",
                _word_pattern(token),
                before=300,
                after=1500,
            ),
            f"docs/spec-evaluation.md 的 prior_finding_reviews.resolution 缺少枚举 {token}",
        )
    for status in ("pass", "revise", "needs_human"):
        _require(
            _has_word(spec, status),
            f"docs/spec-evaluation.md 缺少状态/结论 {status}",
        )
    _require(
        _has_regex(spec, r"reason_codes|reason_code", re.IGNORECASE),
        "docs/spec-evaluation.md 缺少 reason_codes 说明",
    )
    reason_codes = set(re.findall(r"\b(?:PASS|REVISE|HUMAN)_[A-Z][A-Z0-9_]{2,}\b", spec))
    _require(
        len(reason_codes) >= 4,
        f"docs/spec-evaluation.md 原因代码不足（找到 {sorted(reason_codes)}）",
    )

    # 报告模板与固定八节
    _require(
        "se.evaluation.report.v1" in spec,
        "docs/spec-evaluation.md 缺少报告模板版本 se.evaluation.report.v1",
    )
    report_plain = spec.replace("`", "")
    search_from = 0
    for heading in REPORT_HEADINGS:
        index = report_plain.find(heading, search_from)
        _require(
            index != -1,
            f"docs/spec-evaluation.md 缺少或顺序错误的报告模板固定章节：{heading}",
        )
        search_from = index + len(heading)
    _require(
        "无。" in spec and "不适用" in spec,
        "docs/spec-evaluation.md 未规定空值写法「无。」与「不适用」",
    )
    _require(
        _has_regex(
            spec,
            r"(?:没有内容|空内容|空值|空节|无内容)[^\n。]{0,100}(?:无。|不适用)|"
            r"(?:无。|不适用)[^\n。]{0,100}(?:固定|保留标题|空值|空内容)",
            re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 未说明空值固定写法/空节保留标题规则",
    )
    _require(
        _has_regex(
            spec,
            r"(?:不得|不能|不许|禁止|不)[^\n]{0,40}(?:自行|额外)?(?:增加|新增|自拟)"
            r"[^\n]{0,40}(?:章节|标题|小节)|模板之外[^\n]{0,40}章节|"
            r"not[^\n]{0,30}extra[^\n]{0,20}section|no[^\n]{0,20}additional[^\n]{0,20}section",
            re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 未禁止模板自拟额外章节",
    )

    # 当前规格无矛盾：max_revisions 默认不是 2 / evaluator 被说成七角色之一
    _require(
        not _around(
            spec,
            r"max_revisions",
            r"(?:不是|不为|≠|!=|not)\s*(?:2|两)",
            before=200,
            after=200,
            flags=re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 矛盾：max_revisions 默认值被写成不是 2",
    )
    _require(
        not _has_regex(
            spec,
            r"evaluator[^\n]{0,30}(?:是|属于|为)[^\n]{0,15}(?:七|7)\s*个?(?:固定)?角色|"
            r"(?:七|7)\s*个?(?:固定)?角色[^\n]{0,20}(?:之一|中)[^\n]{0,20}evaluator|"
            r"evaluator[^\n]{0,30}(?:之)?一[^\n]{0,10}(?:七|7)\s*个?角色",
            re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 矛盾：把 evaluator 说成七个角色之一",
    )
    _require(
        _around(
            spec,
            r"evaluator",
            ROLE8_PATTERN,
            before=500,
            after=500,
            flags=re.IGNORECASE,
        ),
        "docs/spec-evaluation.md 未把 evaluator 呈现为第 8 个角色",
    )


def _check_synced_docs(texts: dict[str, str]) -> None:
    spec_exec = texts["spec-execution.md"]
    _require(_has_word(spec_exec, "evaluator"), "docs/spec-execution.md 未同步 evaluator")
    _require(
        _has_regex(spec_exec, ROLE8_PATTERN, re.IGNORECASE),
        "docs/spec-execution.md 未同步 8 角色契约",
    )
    _require(
        _has_three_seat_contract(spec_exec),
        "docs/spec-execution.md 未同步固定三席契约",
    )
    _require(
        not _has_regex(
            spec_exec,
            r"(?:v1\s*)?角色(?:数)?固定为七(?:个)?|固定为七个角色",
        ),
        "docs/spec-execution.md 仍宣称角色固定为七个",
    )

    contracts = texts["spec-doc-contracts.md"]
    _require_tokens(
        contracts,
        ("targets/", "evaluations/", "acceptances/"),
        "docs/spec-doc-contracts.md 新运行目录",
    )
    contract_concepts = {
        "评价记录 schema/版本": r"schema|schema_version|JSON Schema|字段表|版本",
        "目录白名单": r"白名单|whitelist|允许目录|合法目录",
        "封存/seal": r"封存|seal|manifest",
        "不可变/不可覆盖": r"不可变|immutable|不可覆盖|只读|冻结",
        "清理/cleanup": r"清理|cleanup|gc|删除",
        "UI 读取白名单": r"UI|F\s*域|读取白名单|read whitelist|允许读取|读取",
    }
    for label, pattern in contract_concepts.items():
        _require(
            _near_evaluation(contracts, pattern),
            f"docs/spec-doc-contracts.md 未在评价记录契约附近说明「{label}」",
        )

    orchestrator = texts["spec-orchestrator.md"]
    _require_tokens(
        orchestrator,
        ("P-GOAL", "P-EVALUATION", "AcceptanceRecord"),
        "docs/spec-orchestrator.md 规划/评价门集成",
    )
    _require(
        _around(
            orchestrator,
            r"P-EVALUATION|P-REQUIREMENT|AcceptanceRecord",
            r"解锁|unlock|gate|门|必须|只有|仅|禁止|不得|依赖|前置|条件|启动|允许",
            before=600,
            after=800,
            flags=re.IGNORECASE,
        ),
        "docs/spec-orchestrator.md 未说明 P-REQUIREMENT 的 AcceptanceRecord 解锁/门控",
    )
    _require(
        _around(
            orchestrator,
            r"state\.json",
            r"evaluation|评价|acceptance|eval_id|evaluation_cycle|目标快照|轮次|"
            r"P-EVALUATION|evaluations/",
            before=800,
            after=1200,
            flags=re.IGNORECASE,
        ),
        "docs/spec-orchestrator.md 未说明评价在 state.json 中的新状态/指针",
    )
    _require(
        _around(
            orchestrator,
            r"P-EVALUATION|AcceptanceRecord|P-GOAL",
            r"events\.jsonl|事件|event",
            before=1200,
            after=1800,
            flags=re.IGNORECASE,
        ),
        "docs/spec-orchestrator.md 未说明评价新增事件",
    )
    event_identifiers = set(
        re.findall(
            r"\b(?:evaluation|eval|acceptance|goal|review|decision|revision|finding|human)"
            r"_[a-z][a-z0-9_]*\b",
            orchestrator,
        )
    )
    events_phrase = _has_regex(
        orchestrator,
        r"(?:新增|追加|扩展)[^\n。]{0,50}(?:事件|events?)|(?:评价|evaluation)[^\n。]{0,20}事件",
        re.IGNORECASE,
    )
    _require(
        bool(event_identifiers) or events_phrase,
        "docs/spec-orchestrator.md 未给出评价新增事件名或新增事件说明",
    )

    runtime = texts["spec-runtime.md"]
    _require_tokens(
        runtime,
        ("targets/", "evaluations/", "acceptances/", "evaluation-decision"),
        "docs/spec-runtime.md 新目录与控制命令",
    )

    ui = texts["spec-ui.md"]
    _require(
        "evaluations/" in ui,
        "docs/spec-ui.md 未加入 evaluations/ 读取路径",
    )
    _require(
        _around(
            ui,
            r"evaluations/",
            r"读取|允许|只允许|路径|read|白名单",
            before=1500,
            after=1500,
            flags=re.IGNORECASE,
        ),
        "docs/spec-ui.md 未把 evaluations/ 列为允许读取/展示路径",
    )
    _require(
        "evaluation-decision" in ui,
        "docs/spec-ui.md 未同步 evaluation-decision 控制命令",
    )
    display_tokens = (
        "evaluation.md",
        "reviews/",
        "decision.json",
        "human-decisions/",
        "acceptances/",
        "targets/",
        "AcceptanceRecord",
        "评价报告",
        "评价记录",
    )
    _require(
        any(token in ui for token in display_tokens),
        "docs/spec-ui.md 未说明评价展示数据/评价记录读取内容",
    )

    infra = texts["spec-infra.md"]
    _require_tokens(
        infra,
        ("targets/", "evaluations/", "acceptances/"),
        "docs/spec-infra.md 运行目录树",
    )

    glossary = texts["glossary.md"]
    for term in ("evaluator", "GoalSnapshot", "AcceptanceRecord"):
        _require(
            _glossary_has_term(glossary, term),
            f"docs/glossary.md 未以术语表条目登记 {term}",
        )
    _require(
        _has_regex(glossary, ROLE8_PATTERN, re.IGNORECASE),
        "docs/glossary.md 未同步第 8 角色/evaluator 契约",
    )
    _require(
        _has_three_seat_contract(glossary),
        "docs/glossary.md 未同步固定三席契约",
    )


def main() -> int:
    texts = {name: _read_doc(name) for name in DOC_NAMES}
    new_decisions_text = _extract_new_decisions(texts["DECISIONS.md"])
    _check_eval_spec(texts["spec-evaluation.md"], new_decisions_text)
    _check_synced_docs(texts)
    print(
        "OK #42 evaluation-spec: spec-evaluation sections/7 decisions/11 models/"
        "Review fields/E01-E20/report template + 8 synced docs + UTF-8 + no contradictions"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
