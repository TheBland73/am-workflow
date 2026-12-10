"""验收清单（`specs/acceptance/<template_key>.json`）的读取与规划期校验。

对应 `docs/refactor/plans/02-运行规范控制.md` §3.4 与 `04-过程资产.md` A6：

* 清单是手写的 AC 契约，每条 AC 带一段可执行的 pytest 探针（`probe.cmd`）和精确用例名
  （`cases[]`，含测试文件 SHA）；
* 规划期只做**静态可执行性**校验——required AC 必须有探针、用例能被 `pytest --collect-only`
  收集、测试文件 SHA 与登记值一致；required AC 还必须显式绑定至少一个证据包
  （`evidence_packages`，见 `tools/acceptance_check.py` 的交叉校验）。真正的执行与三态
  判定归 S13 的 C5；
* 读取失败、schema 不符、探针缺失都返回问题列表，由调用方决定 HTTP 语义
  （`plan_commit` 翻译成 400 + `MISSING_RUNTIME_PROBE`）。

这里不写库、不发事件，只有一次可选的 `pytest --collect-only` 子进程。
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

DEFAULT_TEMPLATE = "sdlc_v1"
MANIFEST_DIR = Path("specs") / "acceptance"
AC_ID_RE = re.compile(r"^AC-[A-Z0-9][A-Z0-9-]{1,19}$")
REQUIREMENT_ID_RE = re.compile(r"^R[0-9]{1,2}$")
CASE_RE = re.compile(r"^[A-Za-z0-9_./-]+::[A-Za-z0-9_:\[\]-]+$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
EVIDENCE_PACKAGE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}/[a-z0-9][a-z0-9-]{2,40}$")
COLLECT_TIMEOUT_S = 120


def repo_root(base_dir: Path | None = None) -> Path:
    return (base_dir or Path(__file__).resolve().parents[3]).resolve()


def manifest_path(template_key: str, base_dir: Path | None = None) -> Path:
    return repo_root(base_dir) / MANIFEST_DIR / f"{template_key}.json"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def case_file(case: str) -> str:
    """`tests/test_x.py::test_y` → `tests/test_x.py`。"""
    return case.split("::", 1)[0]


def load_manifest(
    template_key: str = DEFAULT_TEMPLATE, base_dir: Path | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """读清单；解析失败返回 ``(None, [问题])``。"""
    path = manifest_path(template_key, base_dir)
    if not path.is_file():
        return None, [f"验收清单不存在：{path}"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        return None, [f"验收清单读取失败：{exc}"]
    except json.JSONDecodeError as exc:
        return None, [f"验收清单 JSON 解析失败：{exc}"]
    if not isinstance(data, dict):
        return None, ["验收清单根节点必须是对象"]
    return data, []


def _expect_str(value: object, where: str, problems: list[str]) -> None:
    if not isinstance(value, str) or not value.strip():
        problems.append(f"{where} 必须是非空字符串")


def _validate_requirements(manifest: dict, problems: list[str]) -> set[str]:
    requirements = manifest.get("requirements")
    if not isinstance(requirements, list) or not requirements:
        problems.append("requirements 必须是非空数组")
        return set()
    ids: set[str] = set()
    for index, item in enumerate(requirements):
        where = f"requirements[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{where} 必须是对象")
            continue
        requirement_id = item.get("id")
        if not isinstance(requirement_id, str) or not REQUIREMENT_ID_RE.match(requirement_id):
            problems.append(f"{where}.id 不匹配 {REQUIREMENT_ID_RE.pattern}：{requirement_id!r}")
            continue
        if requirement_id in ids:
            problems.append(f"requirements 里 id 重复：{requirement_id}")
        ids.add(requirement_id)
        _expect_str(item.get("title"), f"{where}.title", problems)
    return ids


def _validate_probe(case: dict, where: str, problems: list[str]) -> None:
    probe = case.get("probe")
    if not isinstance(probe, dict):
        problems.append(f"{where}.probe 缺失：required AC 必须带可执行探针")
        return
    cmd = probe.get("cmd")
    if not isinstance(cmd, list) or not cmd or not all(isinstance(arg, str) for arg in cmd):
        problems.append(f"{where}.probe.cmd 必须是非空字符串数组")
    _expect_str(probe.get("cwd"), f"{where}.probe.cwd", problems)
    timeout_s = probe.get("timeout_s")
    if not isinstance(timeout_s, int) or isinstance(timeout_s, bool) or timeout_s <= 0:
        problems.append(f"{where}.probe.timeout_s 必须是正整数")
    expect_exit = probe.get("expect_exit")
    if not isinstance(expect_exit, int) or isinstance(expect_exit, bool):
        problems.append(f"{where}.probe.expect_exit 必须是整数")


def _validate_cases(
    case: dict, where: str, base_dir: Path | None, problems: list[str],
) -> list[str]:
    cases = case.get("cases")
    if not isinstance(cases, list) or not cases:
        problems.append(f"{where}.cases 必须是非空数组：required AC 必须登记精确用例名")
        return []
    names: list[str] = []
    backend = repo_root(base_dir) / "backend"
    for index, item in enumerate(cases):
        item_where = f"{where}.cases[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{item_where} 必须是对象")
            continue
        name = item.get("case")
        if not isinstance(name, str) or not CASE_RE.match(name):
            problems.append(f"{item_where}.case 不是精确 pytest 节点：{name!r}")
            continue
        names.append(name)
        digest = item.get("sha256")
        if not isinstance(digest, str) or not SHA_RE.match(digest):
            problems.append(f"{item_where}.sha256 不是 64 位小写 hex")
            continue
        source = backend / case_file(name)
        if not source.is_file():
            problems.append(f"{item_where} 指向的测试文件不存在：{source}")
            continue
        actual = sha256_file(source)
        if actual != digest:
            problems.append(
                f"{item_where}.sha256 与测试文件不符（登记 {digest[:12]}，实际 {actual[:12]}）："
                f"{source}"
            )
    return names


def _validate_evidence_packages(case: dict, where: str, problems: list[str]) -> None:
    """required AC 必须显式绑定证据包，避免验收只剩人工结论。"""
    packages = case.get("evidence_packages")
    if not isinstance(packages, list) or not packages:
        problems.append(f"{where}.evidence_packages 必须是非空数组：required AC 必须绑定证据包")
        return
    seen: set[str] = set()
    for index, item in enumerate(packages):
        item_where = f"{where}.evidence_packages[{index}]"
        if not isinstance(item, str) or not EVIDENCE_PACKAGE_RE.match(item):
            problems.append(
                f"{item_where} 不匹配 {EVIDENCE_PACKAGE_RE.pattern}：{item!r}"
            )
            continue
        if item in seen:
            problems.append(f"{item_where} 重复：{item}")
        seen.add(item)


def _collect_problems(names: list[str], base_dir: Path | None) -> list[str]:
    """在 `backend/` 下跑一次 `pytest --collect-only -q`，确认每个精确用例名都能收集。"""
    unique = sorted(set(names))
    if not unique:
        return []
    backend = repo_root(base_dir) / "backend"
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q", *unique],
            cwd=backend,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=COLLECT_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [f"pytest --collect-only 无法执行：{exc}"]
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-5:]
        return [f"pytest --collect-only 失败（exit {proc.returncode}）：{' / '.join(tail)}"]
    missing = [name for name in unique if name not in proc.stdout]
    if missing:
        return [f"pytest 收集不到登记的用例：{name}" for name in missing]
    return []


def validate_manifest(
    manifest: dict[str, Any],
    *,
    base_dir: Path | None = None,
    collect: bool = True,
    template_key: str = DEFAULT_TEMPLATE,
) -> list[str]:
    """校验清单结构、测试文件 SHA 与可收集性；返回问题列表（空 = 通过）。"""
    problems: list[str] = []
    if manifest.get("schema_version") != 1:
        problems.append("schema_version 必须是 1")
    if manifest.get("template_key") != template_key:
        problems.append(
            f"template_key 必须是 {template_key!r}：{manifest.get('template_key')!r}"
        )
    version = manifest.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        problems.append("version 必须是正整数")

    requirement_ids = _validate_requirements(manifest, problems)
    acceptance_cases = manifest.get("acceptance_cases")
    if not isinstance(acceptance_cases, list) or not acceptance_cases:
        problems.append("acceptance_cases 必须是非空数组")
        return problems

    seen: set[str] = set()
    collect_names: list[str] = []
    for index, case in enumerate(acceptance_cases):
        where = f"acceptance_cases[{index}]"
        if not isinstance(case, dict):
            problems.append(f"{where} 必须是对象")
            continue
        ac_id = case.get("ac_id")
        if not isinstance(ac_id, str) or not AC_ID_RE.match(ac_id):
            problems.append(f"{where}.ac_id 不匹配 {AC_ID_RE.pattern}：{ac_id!r}")
        elif ac_id in seen:
            problems.append(f"acceptance_cases 里 ac_id 重复：{ac_id}")
        else:
            seen.add(ac_id)
        if not isinstance(case.get("required"), bool):
            problems.append(f"{where}.required 必须是布尔")
        requirement = case.get("requirement")
        if not isinstance(requirement, str) or requirement not in requirement_ids:
            problems.append(f"{where}.requirement 未在 requirements 里声明：{requirement!r}")
        for field in ("title", "given", "when", "then"):
            _expect_str(case.get(field), f"{where}.{field}", problems)
        if case.get("required") is True:
            _validate_probe(case, where, problems)
            _validate_evidence_packages(case, where, problems)
            collect_names.extend(_validate_cases(case, where, base_dir, problems))

    if collect and not any("probe" in item or "cases" in item for item in problems):
        problems.extend(_collect_problems(collect_names, base_dir))
    return problems


def validate_for_commit(
    template_key: str = DEFAULT_TEMPLATE,
    *,
    base_dir: Path | None = None,
    collect: bool = True,
) -> list[str]:
    """提交前的一站式校验：读文件 → 校验结构/SHA/可收集性。"""
    manifest, problems = load_manifest(template_key, base_dir)
    if manifest is None:
        return problems
    return validate_manifest(
        manifest, base_dir=base_dir, collect=collect, template_key=template_key
    )
