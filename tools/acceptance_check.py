#!/usr/bin/env python3
r"""验收清单校验器：`specs/acceptance/<template_key>.json` 的结构与可执行性。

对应 `docs/refactor/plans/04-过程资产.md` A6 与 `02-运行规范控制.md` C4：

* 每条 required AC 必须有 `probe.cmd` 与非空的 `cases[]`；
* 每个精确用例名必须能由 `pytest --collect-only` 收集到；
* `cases[].sha256` 必须与 `backend/` 下的测试文件逐字节一致；
* `requirement` 必须在同文件的 `requirements[]` 里声明；
* 每条 required AC 的 `evidence_packages[]` 必须指向真实证据包，且该包的
  `receipt.json` 里有同 id、`status=passed` 的条目与 `exit_code == 0`，避免验收只靠
  人工结论。

用法（仓库根）：
    .\.venv\Scripts\python.exe tools\acceptance_check.py --check
    .\.venv\Scripts\python.exe tools\acceptance_check.py --check --json
    .\.venv\Scripts\python.exe tools\acceptance_check.py --check --no-collect

退出码：0 = 全部通过；1 = 至少一条问题；2 = 参数或目录缺失。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.engine import acceptance  # noqa: E402

EVIDENCE_DIR = Path("evidence")


def binding_problems(manifest: dict, base_dir: Path) -> list[str]:
    """required AC 必须在自己的 ``evidence_packages`` 里找到 passed 证据。"""
    problems: list[str] = []
    cases = manifest.get("acceptance_cases")
    if not isinstance(cases, list):
        return problems
    for case in cases:
        if not isinstance(case, dict) or case.get("required") is not True:
            continue
        ac_id = case.get("ac_id")
        packages = case.get("evidence_packages")
        if not isinstance(ac_id, str) or not isinstance(packages, list) or not packages:
            # 结构问题由 acceptance.validate_manifest 报，这里避免重复。
            continue
        covered = 0
        for package in packages:
            if not isinstance(package, str) or not acceptance.EVIDENCE_PACKAGE_RE.match(package):
                # 路径格式问题由 acceptance.validate_manifest 报，且不允许越出 evidence/。
                continue
            receipt = base_dir / EVIDENCE_DIR / package / "receipt.json"
            if not receipt.is_file():
                problems.append(
                    f"{ac_id} 绑定的证据包不存在：evidence/{package}/receipt.json"
                )
                continue
            try:
                data = json.loads(receipt.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                problems.append(f"{ac_id} 的证据包 {package} 读取失败：{exc}")
                continue
            if not isinstance(data, dict):
                problems.append(f"{ac_id} 的证据包 {package} receipt 不是对象")
                continue
            entries = data.get("ac")
            matched = [
                item for item in entries
                if isinstance(item, dict) and item.get("id") == ac_id
                and item.get("status") == "passed"
            ] if isinstance(entries, list) else []
            if not matched:
                problems.append(
                    f"{ac_id} 在证据包 {package} 里没有 status=passed 条目"
                )
                continue
            exit_code = (data.get("result") or {}).get("exit_code")
            if exit_code != 0:
                problems.append(
                    f"{ac_id} 的证据包 {package} 退出码 {exit_code!r} != 0"
                )
                continue
            covered += 1
        if covered == 0:
            problems.append(f"{ac_id} 没有可用的证据包覆盖")
    return problems


def check_all(
    *, base_dir: Path, collect: bool, template_key: str | None = None,
) -> tuple[list[dict], list[str]]:
    directory = base_dir / acceptance.MANIFEST_DIR
    problems: list[str] = []
    results: list[dict] = []
    if not directory.is_dir():
        return results, [f"验收目录不存在：{directory}"]

    manifests = sorted(directory.glob("*.json"))
    if template_key is not None:
        manifests = [path for path in manifests if path.stem == template_key]
        if not manifests:
            return results, [f"找不到验收清单：{template_key}.json"]

    for path in manifests:
        key = path.stem
        manifest, load_problems = acceptance.load_manifest(key, base_dir)
        if manifest is None:
            problems.extend(load_problems)
            results.append({"template_key": key, "ok": False, "ac": 0})
            continue
        case_problems = acceptance.validate_manifest(
            manifest, base_dir=base_dir, collect=collect, template_key=key,
        )
        case_problems = [*case_problems, *binding_problems(manifest, base_dir)]
        cases = manifest.get("acceptance_cases")
        count = len(cases) if isinstance(cases, list) else 0
        results.append({"template_key": key, "ok": not case_problems, "ac": count})
        problems.extend(f"{key}: {item}" for item in case_problems)
    return results, problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="验收清单结构与可执行性校验")
    parser.add_argument("--check", action="store_true", help="执行校验（必填）")
    parser.add_argument("--template", help="只校验指定 template_key")
    parser.add_argument("--no-collect", action="store_true", help="跳过 pytest --collect-only")
    parser.add_argument("--json", action="store_true", help="输出机读汇总")
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根（默认脚本所在仓库）")
    args = parser.parse_args(argv)

    if not args.check:
        print("[acceptance] 请用 --check 指定校验模式", file=sys.stderr)
        return 2
    root = args.root.resolve()
    if not root.is_dir():
        print(f"[acceptance] 仓库根不存在：{root}", file=sys.stderr)
        return 2

    results, problems = check_all(
        base_dir=root, collect=not args.no_collect, template_key=args.template,
    )
    code = 1 if problems else 0
    if args.json:
        print(json.dumps(
            {"ok": code == 0, "manifests": results, "problems": problems},
            ensure_ascii=False, indent=2,
        ))
        return code
    for item in problems:
        print(f"[acceptance] {item}")
    total = sum(item["ac"] for item in results)
    print(
        f"\n验收清单 {len(results)} 份；AC {total} 条；问题 {len(problems)} 条；退出码 {code}"
    )
    return code


if __name__ == "__main__":
    sys.exit(main())
