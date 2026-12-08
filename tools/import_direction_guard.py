#!/usr/bin/env python3
"""模块级导入方向守卫：引擎不反向依赖会议层，下层不依赖 API 层。

规则在文件顶部的 `RULES` 里配置，每条规则是「这些目录」不得在**模块级**导入
「这些模块前缀」。模块级的定义：`Import`/`ImportFrom` 不出现在任何
`FunctionDef`/`AsyncFunctionDef`/`ClassDef` 之内。函数体内的延迟导入放行，
但会在输出里计数（INFO 行）——它仍然是耦合，只是把代价推迟到真正调用的那一刻。

两个边界情形不算 FAIL，但会报 WARN，`--strict` 下同样拦截：

* `if TYPE_CHECKING:` 里的导入运行期不执行，静态耦合却仍然存在；
* 类体内的导入在导入期就执行，事实上等同模块级。

解析不了的文件按 FAIL 算：守卫不会为自己读不懂的文件背书（backend 的目标版本
固定，解析失败就是真的语法错误）。

用法：
    python tools/import_direction_guard.py            # 报告，FAIL 时 exit 1
    python tools/import_direction_guard.py --strict   # WARN 也算失败

退出码：
    0  无失败（--strict 下也无警告）
    1  有失败 / 规则目录不存在 / 文件解析失败 / --strict 下有警告
    2  参数错误（argparse 默认）
"""

from __future__ import annotations

import argparse
import ast
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = ROOT / "backend"

# 导入语句所在的三种作用域：只有 module 级的导入才算违规。
SCOPE_MODULE = "module"
SCOPE_FUNCTION = "function"
SCOPE_CLASS = "class"

DEF_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


@dataclass(frozen=True)
class Rule:
    """一条方向规则。路径相对仓库根，模块前缀是绝对模块名。"""

    key: str
    sources: tuple[str, ...]      # 被约束的目录
    forbidden: tuple[str, ...]    # 不得在模块级导入的模块前缀
    note: str                     # 给读者的解释，出现在 PASS 行


# 规则清单：加规则只动这里。
RULES: list[Rule] = [
    Rule(
        key="engine-no-meeting",
        sources=("backend/app/engine",),
        forbidden=("app.meeting",),
        note="app/engine 只能在函数体内延迟导入 app.meeting",
    ),
    Rule(
        key="lower-no-api",
        sources=("backend/app/engine", "backend/app/meeting"),
        forbidden=("app.api",),
        note="engine / meeting 不得依赖 app.api（方向只能是 api → engine/meeting）",
    ),
]


@dataclass
class Finding:
    level: str  # FAIL | WARN | INFO
    rule: str
    where: str  # 相对仓库根的 路径:行号
    detail: str


def rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def iter_py_files(source: Path) -> list[Path]:
    if not source.is_dir():
        return []
    return sorted(p for p in source.rglob("*.py") if p.is_file())


def package_parts(path: Path) -> list[str]:
    """文件所属的包（不含模块名）：backend/app/engine/judge.py → ['app', 'engine']。"""
    parts = list(path.relative_to(PACKAGE_ROOT).with_suffix("").parts)
    # 普通模块去掉文件名；__init__.py 去掉 "__init__"，剩下的都是包路径。
    return parts[:-1]


def is_type_checking(test: ast.expr) -> bool:
    """识别 `if TYPE_CHECKING:` / `if typing.TYPE_CHECKING:` / 它们的 `not` 形式。"""
    while isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        test = test.operand
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    if isinstance(test, ast.Attribute):
        return test.attr == "TYPE_CHECKING"
    return False


def imported_modules(node: ast.Import | ast.ImportFrom, path: Path) -> list[str] | None:
    """这条 import 语句实际引入的绝对模块名；相对导入越出包根时返回 None。

    `from app import meeting` 与 `import app.meeting` 都要能命中 `app.meeting`，
    所以对 `ImportFrom` 同时返回模块名和「模块名 + 别名」。
    """
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]

    if node.level == 0:
        base = node.module or ""
    else:
        pkg = package_parts(path)
        # level=1 指当前包，level=2 再往上一层，以此类推。
        drop = node.level - 1
        if drop >= len(pkg) and drop > 0:
            return None
        if drop:
            pkg = pkg[:-drop]
        base = ".".join(pkg)
        if node.module:
            base = f"{base}.{node.module}"

    names = [base]
    names.extend(f"{base}.{alias.name}" for alias in node.names if alias.name != "*")
    return names


def walk_body(body: list[ast.stmt], *, scope: str, type_checking: bool):
    """遍历语句块，产出 (import 节点, 所在 scope, 是否在 TYPE_CHECKING 分支内)。"""
    for node in body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node, scope, type_checking
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield from walk_body(node.body, scope=SCOPE_FUNCTION, type_checking=type_checking)
            continue
        if isinstance(node, ast.ClassDef):
            yield from walk_body(node.body, scope=SCOPE_CLASS, type_checking=type_checking)
            continue
        if isinstance(node, ast.If):
            inner = type_checking or (scope == SCOPE_MODULE and is_type_checking(node.test))
            yield from walk_body(node.body, scope=scope, type_checking=inner)
            yield from walk_body(node.orelse, scope=scope, type_checking=inner)
            continue
        if isinstance(node, ast.Match):
            for case in node.cases:
                yield from walk_body(case.body, scope=scope, type_checking=type_checking)
            continue
        for field in ("body", "orelse", "finalbody"):
            block = getattr(node, field, None)
            if isinstance(block, list):
                yield from walk_body(block, scope=scope, type_checking=type_checking)
        for handler in getattr(node, "handlers", None) or []:
            yield from walk_body(handler.body, scope=scope, type_checking=type_checking)


def matched_prefix(module: str, prefixes: tuple[str, ...]) -> str | None:
    for prefix in prefixes:
        if module == prefix or module.startswith(prefix + "."):
            return prefix
    return None


def classify(node: ast.Import | ast.ImportFrom, path: Path, scope: str,
             type_checking: bool, rule: Rule) -> Finding | None:
    modules = imported_modules(node, path)
    where = f"{rel(path)}:{node.lineno}"
    if modules is None:
        return Finding(
            "WARN", rule.key, where, "相对导入越出包根，无法解析成绝对模块名",
        )
    hits = sorted({m for m in modules if matched_prefix(m, rule.forbidden)}, key=len)
    if not hits:
        return None
    # `from app.meeting.runner import run_meeting` 同时给出模块与「模块.别名」，
    # 只保留最短的那一层，避免把同一个依赖重复列两遍。
    roots: list[str] = []
    for module in hits:
        if not any(module.startswith(root + ".") for root in roots):
            roots.append(module)

    target = "、".join(roots)
    if scope == SCOPE_FUNCTION:
        return Finding(
            "INFO", rule.key, where,
            f"函数体内延迟导入 {target}（放行，但计入方向耦合）",
        )
    if scope == SCOPE_CLASS:
        return Finding(
            "WARN", rule.key, where,
            f"类体内导入 {target}（导入期即执行，事实上是模块级依赖）",
        )
    if type_checking:
        return Finding(
            "WARN", rule.key, where,
            f"TYPE_CHECKING 分支导入 {target}（运行期不加载，静态耦合仍在）",
        )
    return Finding(
        "FAIL", rule.key, where,
        f"模块级导入 {target}（应改为函数内延迟导入，或把共享符号下沉到更底层的模块）",
    )


def scan_rule(rule: Rule) -> tuple[list[Finding], int]:
    """返回 (发现项, 扫描文件数)。"""
    findings: list[Finding] = []
    files: list[Path] = []
    for source in rule.sources:
        files.extend(iter_py_files(ROOT / source))
    files = sorted(set(files))
    if not files:
        findings.append(Finding(
            "FAIL", rule.key, "、".join(rule.sources),
            "目录不存在或没有 .py 文件，规则无法生效",
        ))
        return findings, 0

    for path in files:
        try:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
        except (OSError, SyntaxError, UnicodeDecodeError) as exc:
            findings.append(Finding(
                "FAIL", rule.key, rel(path), f"无法解析，无法核对导入方向：{exc}",
            ))
            continue
        for node, scope, type_checking in walk_body(
            tree.body, scope=SCOPE_MODULE, type_checking=False
        ):
            finding = classify(node, path, scope, type_checking, rule)
            if finding is not None:
                findings.append(finding)
    return findings, len(files)


def configure_root(root: Path) -> None:
    """把模块级 ROOT / PACKAGE_ROOT 指向指定仓库根。"""
    global ROOT, PACKAGE_ROOT  # noqa: PLW0603 - 守卫自测需要把模块级根换到 tmp 目录
    ROOT = root.resolve()
    PACKAGE_ROOT = ROOT / "backend"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="模块级导入方向守卫（规则见文件顶部 RULES）",
        epilog="退出码：0 = 通过；1 = 有失败 / --strict 下有警告。",
    )
    parser.add_argument("--strict", action="store_true", help="警告也按失败处理")
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根（默认脚本所在仓库）")
    args = parser.parse_args()
    configure_root(args.root)

    print("== 导入方向守卫 ==")

    all_findings: list[Finding] = []
    scanned: dict[str, int] = {}
    for rule in RULES:
        findings, count = scan_rule(rule)
        scanned[rule.key] = count
        all_findings.extend(findings)

    detail = "；".join(f"{rule.key} 扫描 {scanned[rule.key]} 个文件" for rule in RULES)
    print(f"规则 {len(RULES)} 条：{detail}")

    fails = [f for f in all_findings if f.level == "FAIL"]
    warns = [f for f in all_findings if f.level == "WARN"]
    infos = [f for f in all_findings if f.level == "INFO"]

    for finding in fails + warns + infos:
        print(f"[{finding.level}] {finding.where}  {finding.detail}")

    passes = 0
    for rule in RULES:
        findings = [f for f in all_findings if f.rule == rule.key]
        if any(f.level in {"FAIL", "WARN"} for f in findings):
            continue
        deferred = sum(1 for f in findings if f.level == "INFO")
        print(f"[PASS] {rule.key}  {rule.note}（放行 {deferred} 处延迟导入）")
        passes += 1

    print(f"\n小结：{len(fails)} 项失败 / {len(warns)} 项警告 / {passes} 项通过")
    if fails:
        print("门禁未通过：存在模块级导入方向违规。", file=sys.stderr)
        return 1
    if args.strict and warns:
        print("门禁未通过（--strict）：存在警告。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
