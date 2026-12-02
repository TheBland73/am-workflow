"""同包共用：常量、日志旁路、工件读取、断言匹配与编号抽取。"""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterable
from typing import Any

from app.engine.roles import support
from app.engine.roles.spec import RoleContext, RoleError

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
    except Exception:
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
            for prev, cur in itertools.pairwise(ordered):
                if cur - prev > 1:
                    gaps.append({
                        "scope": scope,
                        "from": prev,
                        "to": cur,
                        "missing": list(range(prev + 1, cur))[:20],
                    })
    return gaps
