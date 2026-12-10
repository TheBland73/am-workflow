#!/usr/bin/env python3
r"""变更包状态机与冻结锁：五件套齐全后才能 `--freeze`，冻结后改一字节即 `--verify` 红。

对应 `docs/refactor/plans/04-过程资产.md` A12 与 §3.7–§3.8：

* 一个变更包是 `docs/changes/<CHG-xxxx-slug>/{proposal,spec,tasks,test,evidence}.md`；
* `status` 七态封闭：draft / in_review / approved / rejected / frozen / stale / archived；
* `--freeze` 要求 `status: approved`、`--approval-ref` 非空、spec 每条 REQ 带 AC、
  test 覆盖 spec 的全部 AC、evidence 的 `signed_by` 是工具名且 `receipt_sha256`
  与 `evidence_dir/receipt.json` 一致；通过后把五件状态改成 frozen 并写 `lock.json`；
* `--verify` 只读：重算五件 SHA 与 `root_sha256`，任何字节变化都报 stale 并退出 1。

用法（仓库根）：
    .\.venv\Scripts\python.exe tools/change_lock.py --status docs/changes/CHG-0001-*
    .\.venv\Scripts\python.exe tools/change_lock.py --freeze docs/changes/CHG-0001-* ^
        --approval-ref "user 2026-12-09: S12 scope approved"
    .\.venv\Scripts\python.exe tools/change_lock.py --verify docs/changes/CHG-0001-*

退出码：0 = 通过；1 = 校验失败或 stale；2 = 参数/目录/文件缺失。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHANGES_REL = Path("docs/changes")
DOCS = ("proposal", "spec", "tasks", "test", "evidence")
STATUSES = frozenset(
    {"draft", "in_review", "approved", "rejected", "frozen", "stale", "archived"}
)
CHANGE_ID_RE = re.compile(r"^CHG-[0-9]{4}-[a-z0-9][a-z0-9-]*$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
REQ_RE = re.compile(r"\bREQ-[0-9]{2,3}\b")
AC_RE = re.compile(r"\bAC-[0-9]{2,3}\b")
FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)

COMMON_REQUIRED = {
    "id", "change_id", "doc_type", "status", "owner", "created", "updated", "depends_on",
}
EXTRA_REQUIRED = {
    "proposal": set(),
    "spec": {"spec_version", "acceptance_ref"},
    "tasks": {"wave"},
    "test": {"baseline_ref"},
    "evidence": {"evidence_dir", "receipt_sha256", "signed_by"},
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def root_hash(entries: list[tuple[str, str]]) -> str:
    """与证据记录同算法：按 path 排序后 `path\\0sha256\\n` 的 SHA-256。"""
    payload = "".join(f"{path}\0{sha}\n" for path, sha in sorted(entries))
    return sha256_bytes(payload.encode("utf-8"))


def parse_scalar(raw: str) -> object:
    value = raw.strip()
    if not value:
        return ""
    if value[0] in "[{":
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    if value in {"true", "false"}:
        return value == "true"
    if value == "null":
        return None
    return value


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """返回 (frontmatter, 正文)。没有 frontmatter 时返回 ({}, 原文)。"""
    match = FRONTMATTER_RE.match(text)
    if match is None:
        return {}, text
    body = match.group(1)
    data: dict = {}
    for line in body.splitlines():
        if not line.strip() or line.lstrip().startswith("#") or ":" not in line:
            continue
        key, _, value = line.partition(":")
        data[key.strip()] = parse_scalar(value)
    return data, text[match.end():]


def read_doc(path: Path) -> tuple[dict, str, str]:
    text = path.read_text(encoding="utf-8")
    meta, body = parse_frontmatter(text)
    return meta, body, text


def rewrite_status(text: str, status: str) -> str:
    """只改 frontmatter 里的 status 行，正文不动。"""
    match = FRONTMATTER_RE.match(text)
    if match is None:
        raise ValueError("缺少 frontmatter")
    body = match.group(1)
    lines = body.splitlines()
    replaced = False
    for index, line in enumerate(lines):
        if line.strip().startswith("status:"):
            lines[index] = f"status: {status}"
            replaced = True
            break
    if not replaced:
        raise ValueError("frontmatter 缺少 status 字段")
    return "---\n" + "\n".join(lines) + "\n---\n" + text[match.end():]


def package_dir(raw: str, root: Path) -> Path:
    path = Path(raw)
    if not path.is_absolute():
        path = root / path
    return path


def collect_package(directory: Path, root: Path) -> tuple[dict[str, dict], list[str]]:
    """读五件套并做结构校验；返回 {doc_type: {meta, body, text, path}}。"""
    problems: list[str] = []
    docs: dict[str, dict] = {}
    name = directory.name
    if not CHANGE_ID_RE.match(name):
        problems.append(f"目录名不是 CHG-xxxx-slug：{name}")
    for kind in DOCS:
        path = directory / f"{kind}.md"
        if not path.is_file():
            problems.append(f"缺少 {kind}.md")
            continue
        try:
            meta, body, text = read_doc(path)
        except OSError as exc:
            problems.append(f"{kind}.md 读取失败：{exc}")
            continue
        docs[kind] = {"meta": meta, "body": body, "text": text, "path": path}
        missing = sorted(COMMON_REQUIRED - set(meta))
        missing += sorted(EXTRA_REQUIRED[kind] - set(meta))
        if missing:
            problems.append(f"{kind}.md frontmatter 缺字段：{', '.join(missing)}")
        if meta.get("doc_type") != kind:
            problems.append(f"{kind}.md 的 doc_type 应为 {kind}，实际 {meta.get('doc_type')}")
        if meta.get("change_id") != name:
            problems.append(f"{kind}.md 的 change_id 与目录名不一致：{meta.get('change_id')}")
        if meta.get("status") not in STATUSES:
            problems.append(f"{kind}.md 的 status 非法：{meta.get('status')}")

    if "spec" in docs:
        spec_text = docs["spec"]["text"]
        for heading in ("## ADDED", "## MODIFIED", "## REMOVED"):
            if heading not in spec_text:
                problems.append(f"spec.md 缺少章节 {heading}")
        req_ids: list[str] = []
        for line in spec_text.splitlines():
            if "REQ-" not in line:
                continue
            req_ids.extend(REQ_RE.findall(line))
            if not AC_RE.search(line):
                problems.append(f"spec.md 的 REQ 行没有 AC 映射：{line.strip()[:80]}")
        if not req_ids:
            problems.append("spec.md 没有 REQ-xx")
    else:
        req_ids = []

    if "test" in docs and "spec" in docs:
        covered = set(AC_RE.findall(docs["test"]["text"]))
        required = set(AC_RE.findall(docs["spec"]["text"]))
        uncovered = sorted(required - covered)
        if uncovered:
            problems.append(f"test.md 未覆盖 AC：{', '.join(uncovered)}")

    if "evidence" in docs:
        meta = docs["evidence"]["meta"]
        signed = str(meta.get("signed_by") or "")
        if not (signed.startswith("tools/") or signed.startswith("tools\\")):
            problems.append(f"evidence.md 的 signed_by 必须是工具路径，实际：{signed or '空'}")
        receipt_sha = str(meta.get("receipt_sha256") or "")
        if not SHA_RE.match(receipt_sha):
            problems.append("evidence.md 的 receipt_sha256 不是 64 位 hex")
        evidence_dir = root / str(meta.get("evidence_dir") or "")
        receipt = evidence_dir / "receipt.json"
        if not receipt.is_file():
            problems.append(f"evidence_dir 下没有 receipt.json：{meta.get('evidence_dir')}")
        elif SHA_RE.match(receipt_sha) and sha256_bytes(receipt.read_bytes()) != receipt_sha:
            problems.append("evidence.md 的 receipt_sha256 与 receipt.json 实际 SHA 不符")
        acceptance_ref = docs.get("spec", {}).get("meta", {}).get("acceptance_ref")
        if isinstance(acceptance_ref, str) and acceptance_ref:
            if not (root / acceptance_ref).is_file():
                problems.append(f"spec.md 的 acceptance_ref 不存在：{acceptance_ref}")

    if docs:
        statuses = {kind: str(doc["meta"].get("status")) for kind, doc in docs.items()}
        unique = set(statuses.values())
        if len(unique) > 1:
            problems.append(f"五件套 status 不一致：{statuses}")
    return docs, problems


def command_status(directory: Path, root: Path) -> int:
    docs, problems = collect_package(directory, root)
    status = docs["proposal"]["meta"].get("status") if "proposal" in docs else "?"
    lock = directory / "lock.json"
    lock_state = "frozen" if lock.is_file() else "no-lock"
    for item in problems:
        print(f"[change] {item}")
    print(f"[change] {directory.name}：status={status}，{lock_state}，问题 {len(problems)} 条")
    return 1 if problems else 0


def command_freeze(directory: Path, root: Path, approval_ref: str, approved_by: str) -> int:
    docs, problems = collect_package(directory, root)
    if problems:
        for item in problems:
            print(f"[change] {item}")
        return 1
    status = str(docs["proposal"]["meta"].get("status"))
    if status != "approved":
        print(f"[change] 只有 approved 的包能冻结，当前 status={status}")
        return 1
    if not approval_ref.strip():
        print("[change] --approval-ref 不能为空")
        return 1
    lock_path = directory / "lock.json"
    if lock_path.exists():
        print("[change] lock.json 已存在；先删除或走 --verify，不允许静默重复冻结")
        return 1

    # 先落状态再算哈希：否则 frozen 这个字节变化会把刚写好的 lock 立刻变 stale。
    for kind in DOCS:
        path = docs[kind]["path"]
        path.write_text(
            rewrite_status(path.read_text(encoding="utf-8"), "frozen"),
            encoding="utf-8",
            newline="\n",
        )

    files = []
    for kind in sorted(DOCS):
        path = directory / f"{kind}.md"
        data = path.read_bytes()
        files.append({"path": path.name, "sha256": sha256_bytes(data)})
    entries = [(item["path"], item["sha256"]) for item in files]
    acceptance_ids = sorted(set(AC_RE.findall(docs["spec"]["text"])))
    lock = {
        "schema_version": 1,
        "change_id": directory.name,
        "frozen_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "approved_by": approved_by,
        "approval_ref": approval_ref,
        "spec_version": docs["spec"]["meta"].get("spec_version"),
        "acceptance_ids": acceptance_ids,
        "files": files,
        "root_sha256": root_hash(entries),
    }
    lock_path.write_text(
        json.dumps(lock, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"[change] 已冻结 {directory.name}：{len(files)} 个文件，root_sha256={lock['root_sha256'][:16]}…")
    return 0


def command_verify(directory: Path, root: Path) -> int:
    lock_path = directory / "lock.json"
    if not lock_path.is_file():
        print(f"[change] 缺少 lock.json：{directory.name}")
        return 2
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[change] lock.json 无法解析：{exc}")
        return 2
    problems: list[str] = []
    recorded = lock.get("files")
    if not isinstance(recorded, list) or len(recorded) != len(DOCS):
        problems.append(f"lock.json 的 files 应恰有 {len(DOCS)} 项")
        recorded = []
    entries: list[tuple[str, str]] = []
    for item in recorded:
        path = directory / str(item.get("path"))
        if not path.is_file():
            problems.append(f"锁定文件不存在：{item.get('path')}")
            continue
        digest = sha256_bytes(path.read_bytes())
        entries.append((str(item.get("path")), digest))
        if digest != item.get("sha256"):
            problems.append(f"stale：{item.get('path')} 的 SHA 已变化")
    if len(entries) == len(recorded) == len(DOCS):
        recomputed = root_hash(entries)
        if recomputed != lock.get("root_sha256"):
            problems.append("stale：root_sha256 与文件聚合值不符")
    for kind in DOCS:
        path = directory / f"{kind}.md"
        if path.is_file():
            meta, _, _ = read_doc(path)
            if meta.get("status") != "frozen":
                problems.append(f"stale：{kind}.md 的 status={meta.get('status')}（应为 frozen）")
    for item in problems:
        print(f"[change] {item}")
    if problems:
        print(f"[change] {directory.name}：{len(problems)} 条问题，按 stale 处理")
        return 1
    print(f"[change] {directory.name}：lock 校验通过（{len(entries)} 个文件）")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="变更包状态机与冻结锁")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--status", metavar="DIR", help="打印状态与结构校验结果")
    mode.add_argument("--freeze", metavar="DIR", help="冻结一个 approved 的变更包")
    mode.add_argument("--verify", metavar="DIR", help="校验 lock.json 是否仍与文件一致")
    parser.add_argument("--approval-ref", default="", help="冻结时的评审依据（PR/会话链接）")
    parser.add_argument("--approved-by", default="", help="批准人；缺省取 proposal.owner")
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根（默认脚本所在仓库）")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    if args.status:
        return command_status(package_dir(args.status, root), root)
    if args.verify:
        return command_verify(package_dir(args.verify, root), root)

    directory = package_dir(args.freeze, root)
    if not directory.is_dir():
        print(f"[change] 目录不存在：{directory}")
        return 2
    approved_by = args.approved_by
    if not approved_by:
        proposal = directory / "proposal.md"
        if proposal.is_file():
            meta, _, _ = read_doc(proposal)
            approved_by = str(meta.get("owner") or "")
    return command_freeze(directory, root, args.approval_ref, approved_by or "unknown")


if __name__ == "__main__":
    sys.exit(main())
