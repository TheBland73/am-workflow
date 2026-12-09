"""五维判分 + 三条二值硬门 + 三档阈值（S13 · 02 C3）。

纯函数、无 IO：输入是 ``probes.collect_report`` 的 rows，输出是可直接写进
``decision_json["score"]`` 的字典。硬门优先于分数——任一硬门失败总分封顶 49。

| 维度 | 权重 | 取分 |
|---|---|---|
| 正确性 | 30 | required AC 通过率 × 30 |
| 可复现 | 20 | 连跑 2 次一致得满；只跑 1 次得 10 |
| 覆盖 | 20 | 有映射 AC 占 required 一半 + 真跑用例占登记用例一半 |
| 风险 | 15 | 15 − 越界写 5/次 − 未登记依赖 3 − 超时 2，下限 0 |
| 文档证据 | 15 | receipt 六字段每个 2.5 |
"""

from __future__ import annotations

RECEIPT_FIELDS = ("cmd", "cwd", "exit_code", "duration_ms", "ac_ids", "sha256")
TIER_PASS = "PASS"
TIER_CONDITIONAL = "CONDITIONAL"
TIER_FAIL = "FAIL"
PASS_LINE = 85
CONDITIONAL_LINE = 70
HARD_CAP = 49

H1 = "H1"   # required AC 没有可执行映射 / 映射用例未登记
H2 = "H2"   # required AC 探针退出码非 0
H3 = "H3"   # 测试文件 SHA 不一致 / skipped·not_run 被计入 passed


def _ratio(part: float, total: float) -> float:
    return part / total if total else 0.0


def _required(rows: list[dict]) -> list[dict]:
    return [row for row in rows if row.get("required")]


def _present_fields(receipt: dict | None) -> int:
    receipt = receipt or {}
    return sum(1 for field in RECEIPT_FIELDS if receipt.get(field) not in (None, "", [], {}))


def hard_gates(rows: list[dict]) -> dict[str, bool]:
    required = _required(rows)
    h1 = any(not row.get("mapped") or row.get("missing_registered") for row in required)
    h2 = any(
        row.get("status") == "failed"
        or (row.get("exit_code") is not None
            and int(row.get("exit_code")) != int(row.get("expect_exit") or 0))
        for row in required
    )
    # skip / not_run 一律不算通过：不依赖调用方自报 counted_as_passed，
    # 否则「把用例 skip 掉」就能绕过硬门（C6 锁死这条）。
    h3 = any(
        bool(row.get("sha_mismatch")) or row.get("status") in ("skipped", "not_run")
        for row in required
    )
    return {H1: h1, H2: h2, H3: h3}


def _correctness(required: list[dict]) -> float:
    passed = sum(1 for row in required if row.get("status") == "passed")
    return _ratio(passed, len(required)) * 30


def _reproducibility(required: list[dict]) -> float:
    if not required:
        return 0.0
    total = 0.0
    for row in required:
        runs = int(row.get("runs") or 0)
        if runs >= 2:
            total += 20.0 if row.get("consistent", True) else 0.0
        elif runs == 1:
            total += 10.0
    return total / len(required)


def _coverage(required: list[dict]) -> float:
    mapped = sum(1 for row in required if row.get("mapped"))
    registered = sum(len(row.get("registered_cases") or []) for row in required)
    missing = sum(len(row.get("missing_registered") or []) for row in required)
    really_run = max(0, registered - missing)
    return _ratio(mapped, len(required)) * 10 + _ratio(really_run, registered) * 10


def _risk(rows: list[dict]) -> float:
    penalty = (5 * sum(int(row.get("policy_denied") or 0) for row in rows)
               + 3 * sum(int(row.get("undeclared_deps") or 0) for row in rows)
               + 2 * sum(int(row.get("timeouts") or 0) for row in rows))
    return max(0.0, 15.0 - penalty)


def _documentation(required: list[dict]) -> float:
    if not required:
        return 0.0
    total = sum(_present_fields(row.get("receipt")) / len(RECEIPT_FIELDS) * 15
                for row in required)
    return total / len(required)


def tier_for(total: float) -> str:
    if total >= PASS_LINE:
        return TIER_PASS
    if total >= CONDITIONAL_LINE:
        return TIER_CONDITIONAL
    return TIER_FAIL


def score_report(rows: list[dict]) -> dict:
    """把 AC 判定材料打成分数；返回的 ``total`` 已按硬门封顶。"""
    required = _required(rows)
    gates = hard_gates(rows)
    dimensions = {
        "correctness": round(_correctness(required), 2),
        "reproducibility": round(_reproducibility(required), 2),
        "coverage": round(_coverage(required), 2),
        "risk": round(_risk(rows), 2),
        "documentation": round(_documentation(required), 2),
    }
    raw_total = round(sum(dimensions.values()), 2)
    hard_failed = [name for name, failed in gates.items() if failed]
    total = min(raw_total, HARD_CAP) if hard_failed else raw_total
    return {
        "dimensions": dimensions,
        "hard_gates": gates,
        "hard_failed": hard_failed,
        "raw_total": raw_total,
        "total": total,
        "tier": tier_for(total),
        "required_total": len(required),
        "required_passed": sum(1 for row in required if row.get("status") == "passed"),
    }
