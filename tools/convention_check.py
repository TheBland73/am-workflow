#!/usr/bin/env python3
"""六组工程约定的可执行判定。

对应 `docs/guides/03-工程约定.md` 的六节：

* g1 事务与写库：`session_scope()` 块内不许 await / commit / 会话逃逸；
* g2 状态集封闭：`RUN_STATUSES` 恰七元，api 层的 run 状态不得越界；
* g3 命名同源：`pyproject.toml`、`structure_audit.EXTRA_BANNED`、`naming.md` 三方一致；
* g4 测试打桩点：新增测试里 mock `DocStore` / `emit` / `set_run_status` / `session_scope` 报 WARN；
* g5 文档引用：转调 `docs_check.py --strict --all --anchor --cross naming --index --budget`；
* g6 提交与 PR：分支名走 `branch_name_check.py`，提交首行走前缀正则。

用法：
    python tools/convention_check.py                  # 报告
    python tools/convention_check.py --strict         # 有 FAIL 就 exit 1
    python tools/convention_check.py --only g1,g2     # 只跑指定组
    python tools/convention_check.py --commit-message .git/COMMIT_EDITMSG

退出码：0 = 无 FAIL（WARN 不算失败）；1 = 至少一组 FAIL；2 = 参数错误。
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# run 状态的封闭七值；顺序就是分布图柱序。
EXPECTED_RUN_STATUSES = (
    "created", "running", "paused", "waiting_human", "finished", "failed", "stopped",
)

# 本地 pre-commit 的提交前缀。`batch(Sn)` 是 20 批次整改期间的显式例外，
# 与 `docs/refactor/plans/AGENT-BRIEF.md` 的批次号对应。
COMMIT_PREFIX = re.compile(r"^(refactor|fix|docs|feat|batch\(S\d+\)):\s+\S")

MOCK_RE = re.compile(
    r"(?:monkeypatch\.setattr|mock\.patch|mocker\.patch)\s*\([^)]*"
    r"[\"'](DocStore|emit|set_run_status|session_scope)[\"']"
)


@dataclass
class Result:
    key: str
    title: str
    problems: list[str] = field(default_factory=list)
    warns: list[str] = field(default_factory=list)
    note: str = ""

    @property
    def ok(self) -> bool:
        return not self.problems


def rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def parse(path: Path) -> ast.Module | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError):
        return None


def call_name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def literal_strings(node: ast.expr, consts: dict[str, list[str]] | None = None) -> list[str] | None:
    """把字符串字面量容器（含 frozenset({...}) 包装）摊成 list；不是纯字面量返回 None。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        values: list[str] = []
        for element in node.elts:
            if isinstance(element, ast.Constant) and isinstance(element.value, str):
                values.append(element.value)
            else:
                return None
        return values
    if isinstance(node, ast.Call) and call_name(node.func) in {"frozenset", "set", "tuple", "list"}:
        if len(node.args) == 1:
            return literal_strings(node.args[0], consts)
        return None
    if isinstance(node, ast.Name) and consts is not None:
        return consts.get(node.id)
    return None


def module_constants(tree: ast.Module) -> dict[str, list[str]]:
    consts: dict[str, list[str]] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            values = literal_strings(node.value)
            if values is None:
                continue
            for target in node.targets:
                if isinstance(target, ast.Name):
                    consts[target.id] = values
    return consts


def _block_violations(path: Path, node: ast.With, session: str, root: Path) -> list[str]:
    problems: list[str] = []
    for sub in ast.walk(node):
        if not hasattr(sub, "lineno"):  # withitem 这类辅助节点没有行号
            continue
        where = f"{rel(root, path)}:{sub.lineno}"
        if isinstance(sub, ast.Await):
            problems.append(f"{where} 块内出现 await")
        if (
            isinstance(sub, ast.Call)
            and isinstance(sub.func, ast.Attribute)
            and sub.func.attr == "commit"
        ):
            problems.append(f"{where} 块内调用 commit()")
        if (
            session
            and isinstance(sub, ast.Return)
            and isinstance(sub.value, ast.Name)
            and sub.value.id == session
        ):
            problems.append(f"{where} 会话对象 return 逃逸")
        if session and isinstance(sub, (ast.Assign, ast.AnnAssign)):
            value = sub.value
            targets = sub.targets if isinstance(sub, ast.Assign) else [sub.target]
            escaped = isinstance(value, ast.Name) and value.id == session
            target_escapes = any(
                isinstance(target, (ast.Attribute, ast.Subscript)) for target in targets
            )
            if escaped and target_escapes:
                problems.append(f"{where} 会话对象赋值逃逸")
    return problems


def _session_scope_violations(root: Path) -> list[str]:
    problems: list[str] = []
    for path in (root / "backend" / "app").rglob("*.py"):
        tree = parse(path)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.With):
                continue
            for item in node.items:
                call = item.context_expr
                if not (isinstance(call, ast.Call) and call_name(call.func) == "session_scope"):
                    continue
                session = item.optional_vars.id if isinstance(item.optional_vars, ast.Name) else ""
                problems.extend(_block_violations(path, node, session, root))
    return problems


def _session_local_violations(root: Path) -> list[str]:
    problems: list[str] = []
    for path in (root / "backend" / "app").rglob("*.py"):
        if path == root / "backend" / "app" / "db" / "base.py":
            continue
        tree = parse(path)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and call_name(node.func) == "SessionLocal":
                problems.append(f"{rel(root, path)}:{node.lineno} 绕过 session_scope 自建会话")
    return problems


def g1_transactions(root: Path) -> Result:
    problems = _session_scope_violations(root) + _session_local_violations(root)
    return Result("g1", "事务与写库", problems)


def is_run_status_label(label: str) -> bool:
    compact = label.replace(" ", "")
    if "run_status" in compact:
        return True
    if re.search(r"\brun\.status\b|\bRun\.status\b", compact):
        return True
    return "run['status']" in compact or 'run["status"]' in compact


def _run_statuses_constant(root: Path) -> list[str] | None:
    tree = parse(root / "backend" / "app" / "engine" / "analytics.py")
    if tree is None:
        return None
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        if "RUN_STATUSES" in names:
            return literal_strings(node.value)
    return None


def _api_status_violations(root: Path, allowed: set[str]) -> list[str]:
    problems: list[str] = []
    for path in (root / "backend" / "app" / "api").rglob("*.py"):
        tree = parse(path)
        if tree is None:
            continue
        consts = module_constants(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                names = [t.id for t in node.targets if isinstance(t, ast.Name)]
                for name in names:
                    if "RUN_STATUS" not in name:
                        continue
                    found = literal_strings(node.value, consts)
                    if found is not None and not set(found) <= allowed:
                        extra = sorted(set(found) - allowed)
                        where = f"{rel(root, path)}:{node.lineno}"
                        problems.append(f"{where} {name} 含集合外值 {extra}")
            if isinstance(node, ast.Compare) and is_run_status_label(ast.unparse(node.left)):
                for comparator in node.comparators:
                    found = literal_strings(comparator, consts)
                    if found is not None and not set(found) <= allowed:
                        extra = sorted(set(found) - allowed)
                        where = f"{rel(root, path)}:{node.lineno}"
                        problems.append(f"{where} run 状态比较含集合外值 {extra}")
    return problems


def g2_status(root: Path) -> Result:
    problems: list[str] = []
    values = _run_statuses_constant(root)
    if values is None:
        problems.append("analytics.py 找不到 RUN_STATUSES 字面量")
    elif tuple(values) != EXPECTED_RUN_STATUSES:
        problems.append(f"RUN_STATUSES 不是封闭七值：{tuple(values)}")
    problems.extend(_api_status_violations(root, set(EXPECTED_RUN_STATUSES)))
    return Result("g2", "状态集封闭", problems)


def g3_naming(root: Path) -> Result:
    problems: list[str] = []
    declared: set[str] = set()
    try:
        data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        declared = {
            str(name).lower()
            for name in data["tool"]["amworkflow"]["structure"]["forbid_dir_names"]
        }
    except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError) as exc:
        problems.append(f"读取 pyproject.toml 失败：{exc}")

    extra: set[str] = set()
    structure = parse(root / "tools" / "structure_audit.py")
    if structure is not None:
        for node in structure.body:
            if isinstance(node, ast.Assign):
                names = [t.id for t in node.targets if isinstance(t, ast.Name)]
                if "EXTRA_BANNED" in names:
                    extra = set(literal_strings(node.value) or [])
                    break
    if not extra:
        problems.append("structure_audit.py 找不到 EXTRA_BANNED 字面量")

    try:
        text = (root / "docs" / "refs" / "naming.md").read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        problems.append(f"读取 naming.md 失败：{exc}")
        text = ""
    forbidden_match = re.search(r"```naming-forbidden\n(.*?)```", text, re.DOTALL)
    dirs_match = re.search(r"```naming-dirs\n(.*?)```", text, re.DOTALL)
    forbidden = (
        {line.strip().lower() for line in forbidden_match.group(1).splitlines() if line.strip()}
        if forbidden_match else set()
    )
    dirs = (
        {line.strip().lower() for line in dirs_match.group(1).splitlines() if line.strip()}
        if dirs_match else set()
    )
    if not forbidden_match:
        problems.append("naming.md 缺少 naming-forbidden 代码块")
    if not dirs_match:
        problems.append("naming.md 缺少 naming-dirs 代码块")

    expected = declared | extra
    if forbidden and forbidden != expected:
        problems.append(
            f"naming-forbidden 与运行时并集不同源：md 多出 {sorted(forbidden - expected)}，"
            f"缺少 {sorted(expected - forbidden)}"
        )
    if dirs and dirs != declared:
        problems.append(
            f"naming-dirs 与 pyproject 不同源：md 多出 {sorted(dirs - declared)}，"
            f"缺少 {sorted(declared - dirs)}"
        )
    note = (
        f"目录 {len(dirs & declared)}/{len(declared)}，"
        f"并集 {len(forbidden & expected)}/{len(expected)}"
    )
    return Result("g3", "命名同源", problems, note=note)


def git_lines(root: Path, *args: str) -> list[str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )
    except OSError:
        return []
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def new_test_files(root: Path) -> list[Path]:
    rels = set(git_lines(root, "ls-files", "--others", "--exclude-standard", "--", "backend/tests"))
    rels |= set(
        git_lines(root, "diff", "--name-only", "--diff-filter=A", "HEAD", "--", "backend/tests")
    )
    return [
        root / name for name in sorted(rels)
        if name.endswith(".py") and (root / name).is_file()
    ]


def g4_test_mocks(root: Path) -> Result:
    warns: list[str] = []
    files = new_test_files(root)
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if MOCK_RE.search(line) and "# guard-ok:" not in line:
                warns.append(f"{rel(root, path)}:{lineno} mock 一等入口：{line.strip()[:80]}")
    return Result("g4", "测试打桩点", warns=warns, note=f"新增测试 {len(files)} 个")


def g5_docs(root: Path) -> Result:
    command = [
        sys.executable, "-X", "utf8", str(root / "tools" / "docs_check.py"),
        "--strict", "--all", "--anchor", "--cross", "naming", "--index", "--budget",
        "--root", str(root),
    ]
    proc = subprocess.run(
        command, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    tail = [line for line in proc.stdout.splitlines() if line.strip()]
    note = tail[-1] if tail else ""
    problems = [] if proc.returncode == 0 else [f"docs_check 退出码 {proc.returncode}"]
    return Result("g5", "文档引用", problems, note=note)


def load_branch_module(root: Path):
    path = root / "tools" / "branch_name_check.py"
    spec = importlib.util.spec_from_file_location("branch_name_check_under_test", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def g6_commit(root: Path, message_file: str | None) -> Result:
    problems: list[str] = []
    branches = git_lines(root, "symbolic-ref", "--short", "HEAD")
    branch = branches[0] if branches else ""
    if branch:
        module = load_branch_module(root)
        if module is None:
            problems.append("无法加载 branch_name_check.py")
        else:
            problems.extend(f"分支名：{item}" for item in module.check(branch))

    if message_file:
        path = Path(message_file)
        if not path.is_absolute():
            path = root / path
        if path.is_file():
            content = path.read_text(encoding="utf-8", errors="replace")
            lines = [
                line.strip() for line in content.splitlines()
                if line.strip() and not line.strip().startswith("#")
            ]
            subject = lines[0] if lines else ""
            if not COMMIT_PREFIX.match(subject):
                problems.append(f"提交首行不匹配 {COMMIT_PREFIX.pattern}：{subject!r}")
    return Result("g6", "提交与 PR", problems, note=f"分支 {branch or '(detached)'}")


def main() -> int:
    parser = argparse.ArgumentParser(description="六组工程约定的可执行判定")
    parser.add_argument("--strict", action="store_true", help="有 FAIL 时以退出码 1 结束")
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根（默认脚本所在仓库）")
    parser.add_argument("--only", default="", help="只跑指定组，逗号分隔，例如 g1,g2")
    parser.add_argument("--commit-message", help="提交信息文件（pre-commit 传 COMMIT_EDITMSG）")
    args = parser.parse_args()

    root = args.root.resolve()
    checks = {
        "g1": lambda: g1_transactions(root),
        "g2": lambda: g2_status(root),
        "g3": lambda: g3_naming(root),
        "g4": lambda: g4_test_mocks(root),
        "g5": lambda: g5_docs(root),
        "g6": lambda: g6_commit(root, args.commit_message),
    }
    selected = [key for key in checks if not args.only or key in args.only.split(",")]

    failed = False
    results: list[Result] = []
    for key in selected:
        result = checks[key]()
        results.append(result)
        warn = f"（WARN {len(result.warns)}）" if result.warns else ""
        note = f"：{result.note}" if result.note else ""
        print(f"[{key}] {'PASS' if result.ok else 'FAIL'} {result.title}{warn}{note}")
        for problem in result.problems:
            print(f"[{key}]   - {problem}")
        for warning in result.warns:
            print(f"[{key}]   ! {warning}")
        failed = failed or not result.ok

    print(f"\n六组约定：{sum(result.ok for result in results)}/{len(results)} PASS")
    if failed and args.strict:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
