#!/usr/bin/env python3
"""证据三闸校验器：让「结论 + 回执 + patch」能被退出码复现。

对应 `docs/refactor/plans/04-过程资产.md` §3.6：

* 闸 1 结论↔退出码：README 的 `结论：` / `复跑：` 与 receipt 的退出码、argv 对齐；
* 闸 2 patch 可独立 apply：在图表钉住的 commit 上开临时 worktree 跑 `git apply --check`；
* 闸 3 SHA 自洽 + 顶层索引：重算文件 SHA、`root_sha256`、`bundle.json` 与
  `evidence/bundle.json` 三层单向哈希。

用法：
    python tools/evidence_check.py                  # 全量记录，闸 1+3
    python tools/evidence_check.py --all            # 全量记录，闸 1+2+3
    python tools/evidence_check.py --changed        # 只查 git diff 命中的记录目录
    python tools/evidence_check.py --record evidence/2026-12-08/demo --all
    python tools/evidence_check.py --json           # 机读汇总
    python tools/evidence_check.py --self-test      # 篡改 1 字节，必须返回 1

退出码：
    0  全绿（或没有记录可查）
    1  结论/命令/SHA 等内容不符
    2  参数错误、根目录或记录目录缺失
    3  patch 无法在钉住的 commit 上 apply（含 CRLF 污染）
    4  receipt/bundle schema 不符，或顶层索引缺条目
    5  `--self-test` 自身失效（基线都没过，或篡改没被捕获）
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

RECORD_ID_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}/[a-z0-9][a-z0-9-]{2,40}$")
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
AC_RE = re.compile(r"^AC-[0-9]{2,3}$")
SAFE_PATH_RE = re.compile(r"^[^/\\]+(/[^/\\]+)*$")

RECEIPT_KEYS = {
    "schema_version", "record_id", "created_at", "git", "env", "command", "result",
    "run", "gates", "usage", "ac", "artifacts", "reproducible", "files",
    "root_sha256", "notes",
}
BUNDLE_KEYS = {"record_id", "created_at", "receipt_sha256", "root_sha256", "files"}
FILE_ROLES = {"readme", "screenshot", "patch", "bundle"}
BUNDLE_FILE_ROLES = FILE_ROLES | {"receipt"}

CONCLUSION_RE = re.compile(r"^结论[：:]\s*(.+?)\s*$", re.MULTILINE)
RERUN_RE = re.compile(r"^复跑[：:]\s*(.+?)\s*$", re.MULTILINE)
COVERAGE_RE = re.compile(r"^覆盖 AC[：:]\s*(.+?)\s*$", re.MULTILINE)
COVERAGE_ITEM_RE = re.compile(r"^(AC-[0-9]{2,3})(?:\((passed|failed|not_run|skipped)\))?$")


@dataclass
class Failure:
    code: int
    gate: int
    record: str
    detail: str


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def root_hash(entries: list[dict]) -> str:
    """`files[]` 排序后 `path + "\\0" + sha256 + "\\n"` 的 SHA-256。"""
    lines = sorted((str(item.get("path", "")), str(item.get("sha256", ""))) for item in entries)
    payload = "".join(f"{path}\0{digest}\n" for path, digest in lines).encode("utf-8")
    return sha256_bytes(payload)


def split_command(text: str) -> list[str]:
    """按空白切 argv，支持单双引号；反斜杠按字面保留（Windows 路径）。"""
    tokens: list[str] = []
    buf: list[str] = []
    quote = ""
    for char in text.strip():
        if quote:
            if char == quote:
                quote = ""
            else:
                buf.append(char)
        elif char in "\"'":
            quote = char
        elif char.isspace():
            if buf:
                tokens.append("".join(buf))
                buf = []
        else:
            buf.append(char)
    if buf:
        tokens.append("".join(buf))
    return tokens


def normalize_dir(text: str) -> str:
    return text.replace("\\", "/").removeprefix("./").rstrip("/").lower()


def split_rerun(text: str) -> tuple[list[str], str]:
    """拆 `cd <dir> && <argv…>`；没有 cd 前缀时返回空 cwd。"""
    tokens = split_command(text)
    if len(tokens) >= 3 and tokens[0].lower() == "cd" and tokens[2] == "&&":
        return tokens[3:], tokens[1]
    return tokens, ""


def expect_dict(value: object, where: str, problems: list[str]) -> dict | None:
    if not isinstance(value, dict):
        problems.append(f"{where} 必须是对象")
        return None
    return value


def expect_list(value: object, where: str, problems: list[str]) -> list | None:
    if not isinstance(value, list):
        problems.append(f"{where} 必须是数组")
        return None
    return value


def require(value: dict, keys: set[str], where: str, problems: list[str]) -> None:
    missing = sorted(key for key in keys if key not in value)
    if missing:
        problems.append(f"{where} 缺少字段 {missing}")


def only(value: dict, keys: set[str], where: str, problems: list[str]) -> None:
    extra = sorted(set(value) - keys)
    if extra:
        problems.append(f"{where} 出现未声明字段 {extra}")


def expect_str(value: object, where: str, problems: list[str]) -> None:
    if not isinstance(value, str):
        problems.append(f"{where} 必须是字符串")


def expect_int(value: object, where: str, problems: list[str], minimum: int | None = None) -> None:
    if not isinstance(value, int) or isinstance(value, bool):
        problems.append(f"{where} 必须是整数")
    elif minimum is not None and value < minimum:
        problems.append(f"{where} 不能小于 {minimum}")


def check_file_entry(entry: object, where: str, roles: set[str], problems: list[str]) -> None:
    item = expect_dict(entry, where, problems)
    if item is None:
        return
    require(item, {"path", "role", "sha256", "bytes"}, where, problems)
    only(item, {"path", "role", "sha256", "bytes"}, where, problems)
    path = item.get("path")
    if not isinstance(path, str) or not SAFE_PATH_RE.match(path) or path.startswith("."):
        problems.append(f"{where}.path 不是安全的相对路径：{path!r}")
    if item.get("role") not in roles:
        problems.append(f"{where}.role 不在 {sorted(roles)} 内：{item.get('role')!r}")
    if not isinstance(item.get("sha256"), str) or not SHA_RE.match(item["sha256"]):
        problems.append(f"{where}.sha256 不是 64 位小写 hex")
    expect_int(item.get("bytes"), f"{where}.bytes", problems, minimum=0)


def validate_receipt(data: object) -> list[str]:  # noqa: PLR0912, PLR0915 - 逐字段 schema，拆开丢上下文
    problems: list[str] = []
    receipt = expect_dict(data, "receipt", problems)
    if receipt is None:
        return problems
    only(receipt, RECEIPT_KEYS, "receipt", problems)
    require(
        receipt,
        {
            "schema_version", "record_id", "created_at", "git", "command", "result",
            "reproducible", "ac", "files", "root_sha256",
        },
        "receipt", problems,
    )
    if receipt.get("schema_version") != 1:
        problems.append("receipt.schema_version 必须是 1")
    record_id = receipt.get("record_id")
    if not isinstance(record_id, str) or not RECORD_ID_RE.match(record_id):
        problems.append(f"receipt.record_id 不匹配 {RECORD_ID_RE.pattern}：{record_id!r}")
    created = receipt.get("created_at")
    if isinstance(created, str):
        try:
            datetime.fromisoformat(created.replace("Z", "+00:00"))
        except ValueError:
            problems.append(f"receipt.created_at 不是 ISO 时间：{created!r}")
    else:
        problems.append("receipt.created_at 必须是字符串")

    git = expect_dict(receipt.get("git"), "receipt.git", problems)
    if git is not None:
        only(git, {"commit", "dirty", "branch"}, "receipt.git", problems)
        require(git, {"commit", "dirty"}, "receipt.git", problems)
        commit = git.get("commit")
        if not isinstance(commit, str) or not COMMIT_RE.match(commit):
            problems.append(f"receipt.git.commit 不匹配 {COMMIT_RE.pattern}：{commit!r}")
        if not isinstance(git.get("dirty"), bool):
            problems.append("receipt.git.dirty 必须是布尔")
        if "branch" in git:
            expect_str(git["branch"], "receipt.git.branch", problems)

    env = receipt.get("env")
    if env is not None:
        env_dict = expect_dict(env, "receipt.env", problems)
        if env_dict is not None:
            only(env_dict, {"os", "python", "node", "provider"}, "receipt.env", problems)
            if env_dict.get("provider") not in (None, "mock", "real"):
                problems.append("receipt.env.provider 只能是 mock 或 real")

    command = expect_dict(receipt.get("command"), "receipt.command", problems)
    if command is not None:
        only(command, {"argv", "cwd", "timeout_s"}, "receipt.command", problems)
        require(command, {"argv", "cwd", "timeout_s"}, "receipt.command", problems)
        argv = expect_list(command.get("argv"), "receipt.command.argv", problems)
        if argv is not None and (not argv or not all(isinstance(arg, str) for arg in argv)):
            problems.append("receipt.command.argv 必须是非空字符串数组")
        expect_str(command.get("cwd"), "receipt.command.cwd", problems)
        expect_int(command.get("timeout_s"), "receipt.command.timeout_s", problems, minimum=1)

    result = expect_dict(receipt.get("result"), "receipt.result", problems)
    if result is not None:
        only(
            result, {"exit_code", "duration_ms", "stdout_sha256", "stderr_tail"},
            "receipt.result", problems,
        )
        require(result, {"exit_code", "duration_ms"}, "receipt.result", problems)
        expect_int(result.get("exit_code"), "receipt.result.exit_code", problems)
        expect_int(result.get("duration_ms"), "receipt.result.duration_ms", problems, minimum=0)
        stdout_sha = result.get("stdout_sha256")
        if stdout_sha is not None and (
            not isinstance(stdout_sha, str) or not SHA_RE.match(stdout_sha)
        ):
            problems.append("receipt.result.stdout_sha256 不是 64 位小写 hex")
        tail = result.get("stderr_tail")
        if tail is not None and (
            not isinstance(tail, list) or len(tail) > 40
            or not all(isinstance(line, str) for line in tail)
        ):
            problems.append("receipt.result.stderr_tail 必须是不超过 40 行的字符串数组")

    run = receipt.get("run")
    if run is not None:
        run_dict = expect_dict(run, "receipt.run", problems)
        if run_dict is not None:
            only(
                run_dict,
                {"run_id", "status", "error", "records_index_sha256", "records_index_files"},
                "receipt.run", problems,
            )

    gates = expect_list(receipt.get("gates", []), "receipt.gates", problems)
    if gates is not None:
        for index, gate in enumerate(gates):
            where = f"receipt.gates[{index}]"
            item = expect_dict(gate, where, problems)
            if item is None:
                continue
            only(
                item,
                {"node_key", "kind", "decision", "decided_by", "target_node", "feedback_sha256"},
                where, problems,
            )
            require(item, {"node_key", "kind", "decision"}, where, problems)
            if item.get("decision") not in ("approved", "rejected"):
                problems.append(f"{where}.decision 只能是 approved / rejected")

    usage = receipt.get("usage")
    if usage is not None:
        usage_dict = expect_dict(usage, "receipt.usage", problems)
        if usage_dict is not None:
            only(usage_dict, {"tokens_in", "tokens_out", "budget"}, "receipt.usage", problems)

    ac = expect_list(receipt.get("ac"), "receipt.ac", problems)
    if ac is not None:
        for index, item in enumerate(ac):
            where = f"receipt.ac[{index}]"
            entry = expect_dict(item, where, problems)
            if entry is None:
                continue
            only(entry, {"id", "source", "status", "evidence"}, where, problems)
            require(entry, {"id", "status"}, where, problems)
            ac_id = entry.get("id")
            if not isinstance(ac_id, str) or not AC_RE.match(ac_id):
                problems.append(f"{where}.id 不匹配 {AC_RE.pattern}：{ac_id!r}")
            if entry.get("status") not in ("passed", "failed", "not_run", "skipped"):
                problems.append(f"{where}.status 不在封闭四值内")

    artifacts = expect_list(receipt.get("artifacts", []), "receipt.artifacts", problems)
    if artifacts is not None:
        for index, item in enumerate(artifacts):
            artifact = expect_dict(item, f"receipt.artifacts[{index}]", problems)
            if artifact is None:
                continue
            only(
                artifact, {"kind", "version", "path", "sha256", "status"},
                f"receipt.artifacts[{index}]", problems,
            )

    reproducible = expect_dict(receipt.get("reproducible"), "receipt.reproducible", problems)
    if reproducible is not None:
        only(
            reproducible, {"command", "expected_exit_code", "network"},
            "receipt.reproducible", problems,
        )
        require(reproducible, {"command", "expected_exit_code"}, "receipt.reproducible", problems)
        expect_str(reproducible.get("command"), "receipt.reproducible.command", problems)
        expect_int(
            reproducible.get("expected_exit_code"),
            "receipt.reproducible.expected_exit_code", problems,
        )
        if reproducible.get("network") not in (None, "none", "mock", "real"):
            problems.append("receipt.reproducible.network 只能是 none / mock / real")

    files = expect_list(receipt.get("files"), "receipt.files", problems)
    if files is not None:
        # 计划 §3.4 写 minItems 3，但 §3.5 的示例只有 README + patch 两项；
        # 无截图记录按实际形态落地为 2，见 evidence/README.md。
        if len(files) < 2:
            problems.append("receipt.files 至少 2 项（README + patch）")
        for index, entry in enumerate(files):
            check_file_entry(entry, f"receipt.files[{index}]", FILE_ROLES, problems)
            if isinstance(entry, dict) and entry.get("path") == "receipt.json":
                problems.append("receipt.files 不得包含 receipt.json 自身")

    digest = receipt.get("root_sha256")
    if not isinstance(digest, str) or not SHA_RE.match(digest):
        problems.append("receipt.root_sha256 不是 64 位小写 hex")
    return problems


def validate_bundle(data: object) -> list[str]:
    problems: list[str] = []
    bundle = expect_dict(data, "bundle", problems)
    if bundle is None:
        return problems
    only(bundle, BUNDLE_KEYS, "bundle", problems)
    require(bundle, BUNDLE_KEYS, "bundle", problems)
    if not isinstance(bundle.get("record_id"), str) or not RECORD_ID_RE.match(
        str(bundle.get("record_id"))
    ):
        problems.append("bundle.record_id 不匹配记录目录规则")
    if not isinstance(bundle.get("receipt_sha256"), str) or not SHA_RE.match(
        str(bundle.get("receipt_sha256"))
    ):
        problems.append("bundle.receipt_sha256 不是 64 位小写 hex")
    if not isinstance(bundle.get("root_sha256"), str) or not SHA_RE.match(
        str(bundle.get("root_sha256"))
    ):
        problems.append("bundle.root_sha256 不是 64 位小写 hex")
    files = expect_list(bundle.get("files"), "bundle.files", problems)
    if files is not None:
        if len(files) < 3:
            problems.append("bundle.files 至少 3 项（README + patch + receipt）")
        for index, entry in enumerate(files):
            check_file_entry(entry, f"bundle.files[{index}]", BUNDLE_FILE_ROLES, problems)
        if not any(isinstance(e, dict) and e.get("role") == "receipt" for e in files):
            problems.append("bundle.files 缺少 role=receipt 的回执条目")
    return problems


def read_json(path: Path) -> tuple[object | None, str]:
    try:
        return json.loads(path.read_text(encoding="utf-8")), ""
    except OSError as exc:
        return None, f"读取失败：{exc}"
    except json.JSONDecodeError as exc:
        return None, f"JSON 解析失败：{exc}"


def check_file_hashes(record_dir: Path, receipt: dict, record: str) -> list[Failure]:
    failures: list[Failure] = []
    for entry in receipt["files"]:
        path = record_dir / entry["path"]
        if not path.is_file():
            failures.append(Failure(1, 3, record, f"files[] 指向的文件不存在：{entry['path']}"))
            continue
        data = path.read_bytes()
        if len(data) != entry["bytes"]:
            failures.append(
                Failure(
                    1, 3, record,
                    f"{entry['path']} 字节数不符：{len(data)} != {entry['bytes']}",
                )
            )
        if sha256_bytes(data) != entry["sha256"]:
            failures.append(Failure(1, 3, record, f"{entry['path']} 的 sha256 与 receipt 不符"))
    if root_hash(receipt["files"]) != receipt["root_sha256"]:
        failures.append(Failure(1, 3, record, "receipt.root_sha256 与 files[] 复算不符"))
    return failures


def check_bundle(  # noqa: PLR0912 - 三层 SHA 的逐项比对
    record_dir: Path, receipt: dict, record: str,
) -> list[Failure]:
    failures: list[Failure] = []
    bundle_path = record_dir / "bundle.json"
    if not bundle_path.is_file():
        return [Failure(4, 3, record, "缺少 bundle.json")]
    data, error = read_json(bundle_path)
    if error:
        return [Failure(4, 3, record, f"bundle.json {error}")]
    problems = validate_bundle(data)
    if problems:
        return [Failure(4, 3, record, item) for item in problems]
    bundle = data
    if bundle["record_id"] != record:
        failures.append(Failure(1, 3, record, "bundle.record_id 与记录目录不符"))
    receipt_bytes = (record_dir / "receipt.json").read_bytes()
    if bundle["receipt_sha256"] != sha256_bytes(receipt_bytes):
        failures.append(Failure(1, 3, record, "bundle.receipt_sha256 与 receipt 文件不符"))
    for entry in bundle["files"]:
        path = record_dir / entry["path"]
        if not path.is_file():
            failures.append(
                Failure(1, 3, record, f"bundle.files 指向的文件不存在：{entry['path']}")
            )
        elif sha256_file(path) != entry["sha256"] or path.stat().st_size != entry["bytes"]:
            failures.append(Failure(1, 3, record, f"bundle.files 与磁盘不符：{entry['path']}"))

    receipt_entries = {entry["path"]: entry for entry in receipt["files"]}
    bundle_entries = {entry["path"]: entry for entry in bundle["files"]}
    for path, entry in receipt_entries.items():
        if path not in bundle_entries:
            failures.append(Failure(1, 3, record, f"bundle.files 缺少 receipt 条目：{path}"))
        elif bundle_entries[path]["sha256"] != entry["sha256"]:
            failures.append(Failure(1, 3, record, f"bundle 与 receipt 的 SHA 不一致：{path}"))
    receipt_entry = bundle_entries.get("receipt.json")
    if receipt_entry is None or receipt_entry.get("role") != "receipt":
        failures.append(Failure(1, 3, record, "bundle.files 的 receipt.json 条目缺失或角色不对"))
    if root_hash(bundle["files"]) != bundle["root_sha256"]:
        failures.append(Failure(1, 3, record, "bundle.root_sha256 与 bundle.files 复算不符"))
    return failures


def parse_coverage(text: str) -> tuple[dict[str, str | None] | None, str]:
    """解析 README 的 `覆盖 AC：` 行；``None`` 表示格式不对。"""
    match = COVERAGE_RE.search(text)
    if match is None:
        return None, "README 缺少 `覆盖 AC：` 行"
    raw = match.group(1).strip()
    if raw == "无":
        return {}, ""
    claimed: dict[str, str | None] = {}
    for token in raw.split(","):
        item = token.strip()
        parsed = COVERAGE_ITEM_RE.match(item)
        if parsed is None:
            return None, f"README 覆盖 AC 无法解析：{item!r}"
        ac_id, status = parsed.group(1), parsed.group(2)
        if ac_id in claimed:
            return None, f"README 覆盖 AC 重复：{ac_id}"
        claimed[ac_id] = status
    return claimed, ""


def check_gate1(record_dir: Path, receipt: dict, record: str) -> list[Failure]:
    readme_path = record_dir / "README.md"
    if not readme_path.is_file():
        return [Failure(4, 1, record, "缺少 README.md")]
    text = readme_path.read_text(encoding="utf-8", errors="replace")
    conclusion_match = CONCLUSION_RE.search(text)
    rerun_match = RERUN_RE.search(text)
    if conclusion_match is None:
        return [Failure(4, 1, record, "README 缺少 `结论：` 行")]
    if rerun_match is None:
        return [Failure(4, 1, record, "README 缺少 `复跑：` 行")]

    conclusion = conclusion_match.group(1)
    failures: list[Failure] = []
    exit_code = receipt["result"]["exit_code"]
    expected = receipt["reproducible"]["expected_exit_code"]
    if conclusion == "通过":
        if exit_code != expected:
            failures.append(
                Failure(
                    1, 1, record,
                    f"结论=通过，但 exit_code {exit_code} != expected {expected}",
                )
            )
    elif conclusion in ("失败（预期红）", "失败(预期红)"):
        if exit_code == 0:
            failures.append(Failure(1, 1, record, "结论=失败（预期红），但 exit_code 为 0"))
    else:
        failures.append(
            Failure(
                4, 1, record,
                f"README 结论无法识别：{conclusion!r}（只接受 通过 / 失败（预期红））",
            )
        )
        return failures

    rerun_argv, rerun_cwd = split_rerun(rerun_match.group(1))
    receipt_argv = [str(arg) for arg in receipt["command"]["argv"]]
    if rerun_argv != receipt_argv:
        failures.append(
            Failure(
                1, 1, record,
                f"复跑 argv 与 receipt.command.argv 不一致：{rerun_argv} != {receipt_argv}",
            )
        )
    if rerun_cwd and normalize_dir(rerun_cwd) != normalize_dir(receipt["command"]["cwd"]):
        failures.append(
            Failure(
                1, 1, record,
                f"复跑的 cd 目录 {rerun_cwd!r} 与 receipt.command.cwd "
                f"{receipt['command']['cwd']!r} 不一致",
            )
        )
    reproducible_argv, reproducible_cwd = split_rerun(receipt["reproducible"]["command"])
    if reproducible_argv != rerun_argv:
        failures.append(
            Failure(1, 1, record, "receipt.reproducible.command 与 README 的复跑命令不一致")
        )
    if (
        reproducible_cwd and rerun_cwd
        and normalize_dir(reproducible_cwd) != normalize_dir(rerun_cwd)
    ):
        failures.append(
            Failure(1, 1, record, "receipt.reproducible.command 的 cd 目录与 README 不一致")
        )

    coverage, coverage_error = parse_coverage(text)
    if coverage_error:
        failures.append(Failure(4, 1, record, coverage_error))
    else:
        receipt_ac = {
            str(item.get("id")): str(item.get("status"))
            for item in receipt.get("ac", [])
            if isinstance(item, dict)
        }
        if set(coverage) != set(receipt_ac):
            failures.append(
                Failure(
                    1, 1, record,
                    f"README 覆盖 AC {sorted(coverage)} 与 receipt.ac "
                    f"{sorted(receipt_ac)} 不一致",
                )
            )
        else:
            for ac_id, status in coverage.items():
                if status is not None and status != receipt_ac[ac_id]:
                    failures.append(
                        Failure(
                            1, 1, record,
                            f"{ac_id} 的 README 状态 {status} 与 receipt "
                            f"{receipt_ac[ac_id]} 不一致",
                        )
                    )
    return failures


def git_run(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )


def check_patch(root: Path, record_dir: Path, receipt: dict, record: str) -> list[Failure]:
    failures: list[Failure] = []
    patches = [entry["path"] for entry in receipt["files"] if entry["role"] == "patch"]
    if not patches:
        return failures
    commit = receipt["git"]["commit"]
    for name in patches:
        patch = record_dir / name
        if not patch.is_file():
            failures.append(Failure(3, 2, record, f"patch 不存在：{name}"))
            continue
        if b"\r" in patch.read_bytes():
            failures.append(Failure(3, 2, record, f"{name} 含 CRLF；patch 必须 text eol=lf"))
            continue
        temp = Path(tempfile.mkdtemp(prefix="evidence-check-"))
        worktree = temp / "wt"
        try:
            added = git_run(root, "worktree", "add", "--detach", "--quiet", str(worktree), commit)
            if added.returncode != 0:
                failures.append(
                    Failure(
                        3, 2, record,
                        f"git worktree add {commit} 失败：{added.stderr.strip()[:300]}",
                    )
                )
                continue
            applied = git_run(worktree, "apply", "--check", "--whitespace=nowarn", str(patch))
            if applied.returncode != 0:
                failures.append(
                    Failure(3, 2, record, f"{name} 无法 apply：{applied.stderr.strip()[:300]}")
                )
        finally:
            removed = git_run(root, "worktree", "remove", "--force", str(worktree))
            if removed.returncode != 0:
                shutil.rmtree(worktree, ignore_errors=True)
                git_run(root, "worktree", "prune")
            shutil.rmtree(temp, ignore_errors=True)
    return failures


def check_record(
    root: Path, record_dir: Path, record: str, *, gate2: bool = False,
) -> list[Failure]:
    failures: list[Failure] = []
    readme_path = record_dir / "README.md"
    receipt_path = record_dir / "receipt.json"
    if not readme_path.is_file() or not receipt_path.is_file():
        missing = [name for name, path in (
            ("README.md", readme_path), ("receipt.json", receipt_path),
        ) if not path.is_file()]
        return [Failure(4, 3, record, f"记录缺少必备文件：{missing}")]

    receipt_data, error = read_json(receipt_path)
    if error:
        return [Failure(4, 3, record, f"receipt.json {error}")]
    problems = validate_receipt(receipt_data)
    if problems:
        return [Failure(4, 3, record, item) for item in problems]
    receipt = receipt_data

    failures.extend(check_gate1(record_dir, receipt, record))
    failures.extend(check_file_hashes(record_dir, receipt, record))
    failures.extend(check_bundle(record_dir, receipt, record))
    if gate2:
        failures.extend(check_patch(root, record_dir, receipt, record))
    return failures


def load_top_index(evidence_dir: Path) -> tuple[dict | None, list[Failure]]:
    path = evidence_dir / "bundle.json"
    if not path.is_file():
        return None, [Failure(4, 3, "(index)", "缺少 evidence/bundle.json 顶层索引")]
    data, error = read_json(path)
    if error:
        return None, [Failure(4, 3, "(index)", f"evidence/bundle.json {error}")]
    if not isinstance(data, dict):
        return None, [Failure(4, 3, "(index)", "evidence/bundle.json 必须是对象")]
    if data.get("schema_version") != 1:
        return None, [Failure(4, 3, "(index)", "evidence/bundle.json schema_version 必须是 1")]
    records = data.get("records")
    if not isinstance(records, list):
        return None, [Failure(4, 3, "(index)", "evidence/bundle.json 缺少 records 数组")]
    return data, []


def check_top_index(  # noqa: PLR0912 - 索引 schema、哈希与冗余条目共用一遍
    evidence_dir: Path, records: list[tuple[str, Path]], *, check_extra: bool = True,
) -> list[Failure]:
    data, failures = load_top_index(evidence_dir)
    if data is None:
        return failures
    by_dir: dict[str, dict] = {}
    for index, item in enumerate(data["records"]):
        where = f"evidence/bundle.json records[{index}]"
        if not isinstance(item, dict):
            failures.append(Failure(4, 3, "(index)", f"{where} 必须是对象"))
            continue
        missing = [
            key for key in ("dir", "root_sha256", "bundle_sha256", "verified_at")
            if key not in item
        ]
        if missing:
            failures.append(Failure(4, 3, "(index)", f"{where} 缺少字段 {missing}"))
            continue
        name = str(item["dir"])
        if not SAFE_PATH_RE.match(name) or ".." in Path(name).parts:
            failures.append(Failure(4, 3, "(index)", f"{where}.dir 不安全：{name!r}"))
            continue
        for key in ("root_sha256", "bundle_sha256"):
            if not SHA_RE.match(str(item[key])):
                failures.append(Failure(4, 3, "(index)", f"{where}.{key} 不是 64 位小写 hex"))
        if name in by_dir:
            failures.append(Failure(4, 3, "(index)", f"顶层索引重复条目：{name}"))
            continue
        by_dir[name] = item
    for record, record_dir in records:
        entry = by_dir.get(record)
        if entry is None:
            failures.append(Failure(4, 3, record, "顶层 evidence/bundle.json 缺少条目"))
            continue
        bundle_path = record_dir / "bundle.json"
        if not bundle_path.is_file():
            continue
        bundle_data, error = read_json(bundle_path)
        if error or not isinstance(bundle_data, dict):
            continue
        bundle_sha = sha256_file(bundle_path)
        if entry.get("bundle_sha256") != bundle_sha:
            failures.append(Failure(1, 3, record, "顶层索引的 bundle_sha256 与文件不符"))
        if entry.get("root_sha256") != bundle_data.get("root_sha256"):
            failures.append(Failure(1, 3, record, "顶层索引的 root_sha256 与 bundle 不符"))
    if check_extra:
        for name in by_dir:
            target = evidence_dir / name
            if not target.is_dir():
                failures.append(Failure(4, 3, "(index)", f"顶层索引指向不存在的目录：{name}"))
            elif not SAFE_PATH_RE.match(name) or ".." in Path(name).parts:
                failures.append(Failure(4, 3, "(index)", f"顶层索引的 dir 不安全：{name!r}"))
    return failures


def discover_records(evidence_dir: Path) -> list[tuple[str, Path]]:
    records: list[tuple[str, Path]] = []
    if not evidence_dir.is_dir():
        return records
    for date_dir in sorted(evidence_dir.iterdir()):
        if (
            not date_dir.is_dir() or date_dir.name.startswith("_")
            or not DATE_RE.match(date_dir.name)
        ):
            continue
        for record_dir in sorted(date_dir.iterdir()):
            if not record_dir.is_dir() or record_dir.name.startswith("_"):
                continue
            records.append((f"{date_dir.name}/{record_dir.name}", record_dir))
    return records


def changed_records(root: Path, records: list[tuple[str, Path]]) -> list[tuple[str, Path]]:
    changed: set[str] = set()
    for args in (
        ("diff", "--name-only", "HEAD"),
        ("ls-files", "--others", "--exclude-standard"),
    ):
        proc = git_run(root, *args)
        if proc.returncode == 0:
            changed.update(line.strip().replace("\\", "/") for line in proc.stdout.splitlines())
    if "evidence/bundle.json" in changed:
        return records
    return [
        (record, path) for record, path in records
        if any(name == record or name.startswith(f"{record}/") for name in changed)
    ]


def build_self_test_record(root: Path) -> tuple[Path, str]:
    """在临时根里造一条最小合法记录，供 --self-test 与测试复用。"""
    record = "2026-01-01/self-test"
    record_dir = root / "evidence" / "2026-01-01" / "self-test"
    record_dir.mkdir(parents=True, exist_ok=True)
    readme = (
        "结论：通过\n"
        "复跑：cd backend && python -c pass\n"
        "覆盖 AC：AC-01\n"
        "复核：2026-01-01 仍可复跑\n"
    )
    patch = b"diff --git a/self-test b/self-test\n--- a/self-test\n+++ b/self-test\n"
    (record_dir / "README.md").write_text(readme, encoding="utf-8", newline="\n")
    patch_name = "self-test-abcdef.patch"
    (record_dir / patch_name).write_bytes(patch)
    files = [
        {
            "path": "README.md", "role": "readme",
            "sha256": sha256_bytes(readme.encode("utf-8")),
            "bytes": len(readme.encode("utf-8")),
        },
        {
            "path": patch_name, "role": "patch",
            "sha256": sha256_bytes(patch), "bytes": len(patch),
        },
    ]
    receipt = {
        "schema_version": 1,
        "record_id": record,
        "created_at": "2026-01-01T00:00:00+00:00",
        "git": {"commit": "abcdef0", "dirty": False, "branch": "self-test"},
        "command": {"argv": ["python", "-c", "pass"], "cwd": "backend", "timeout_s": 60},
        "result": {"exit_code": 0, "duration_ms": 0},
        "run": {"run_id": "self-test", "status": "finished", "error": None},
        "gates": [],
        "usage": {"tokens_in": 0, "tokens_out": 0, "budget": None},
        "ac": [{"id": "AC-01", "status": "passed", "evidence": "README.md"}],
        "reproducible": {
            "command": "cd backend && python -c pass",
            "expected_exit_code": 0,
            "network": "none",
        },
        "files": files,
        "root_sha256": root_hash(files),
    }
    receipt_bytes = json.dumps(receipt, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    (record_dir / "receipt.json").write_bytes(receipt_bytes)
    bundle_files = [
        *files,
        {
            "path": "receipt.json", "role": "receipt",
            "sha256": sha256_bytes(receipt_bytes), "bytes": len(receipt_bytes),
        },
    ]
    bundle = {
        "record_id": record,
        "created_at": receipt["created_at"],
        "receipt_sha256": sha256_bytes(receipt_bytes),
        "root_sha256": root_hash(bundle_files),
        "files": bundle_files,
    }
    bundle_bytes = json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    (record_dir / "bundle.json").write_bytes(bundle_bytes)
    index = {
        "schema_version": 1,
        "updated_at": receipt["created_at"],
        "records": [{
            "dir": record,
            "root_sha256": bundle["root_sha256"],
            "bundle_sha256": sha256_bytes(bundle_bytes),
            "verified_at": receipt["created_at"],
        }],
    }
    (root / "evidence" / "bundle.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n",
    )
    return record_dir, record


def self_test() -> int:
    with tempfile.TemporaryDirectory(prefix="evidence-selftest-") as tmp:
        root = Path(tmp)
        record_dir, record = build_self_test_record(root)
        baseline = check_record(root, record_dir, record)
        if baseline:
            print("[self-test] 基线记录就不合法，校验器自身失效：")
            for failure in baseline:
                print(f"  - {failure.detail}")
            return 5
        readme = record_dir / "README.md"
        readme.write_bytes(readme.read_bytes() + b"x")
        tampered = check_record(root, record_dir, record)
        if not tampered:
            print("[self-test] 篡改 1 字节后仍未报错，校验器被架空")
            return 5
        print(f"[self-test] 篡改被捕获（{len(tampered)} 条失败）；exit 1 是预期结果")
        return 1


def exit_code(failures: list[Failure]) -> int:
    codes = {failure.code for failure in failures}
    for code in (4, 3, 1):
        if code in codes:
            return code
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="证据三闸校验器",
        epilog=(
            "退出码：0 全绿；1 内容不符；2 参数/目录缺失；"
            "3 patch 不可 apply；4 schema/索引不符；5 self-test 失效。"
        ),
    )
    parser.add_argument("--all", action="store_true", help="全量记录，并跑 patch apply 闸 2")
    parser.add_argument("--changed", action="store_true", help="只查 git diff 命中的记录目录")
    parser.add_argument("--record", type=Path, help="只查单条记录目录")
    parser.add_argument("--json", action="store_true", help="输出机读汇总")
    parser.add_argument("--self-test", action="store_true", help="篡改 1 字节，预期返回 1")
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根（默认脚本所在仓库）")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()

    root = args.root.resolve()
    evidence_dir = root / "evidence"
    if not evidence_dir.is_dir():
        print(f"[evidence] 根目录不存在：{evidence_dir}", file=sys.stderr)
        return 2

    records = discover_records(evidence_dir)
    if args.record is not None:
        target = args.record if args.record.is_absolute() else Path.cwd() / args.record
        target = target.resolve()
        if not target.is_dir():
            print(f"[evidence] 记录目录不存在：{target}", file=sys.stderr)
            return 2
        try:
            record = target.relative_to(evidence_dir).as_posix()
        except ValueError:
            print(f"[evidence] 记录目录不在 evidence/ 下：{target}", file=sys.stderr)
            return 2
        records = [(record, target)]
    elif args.changed:
        records = changed_records(root, records)

    gate2 = bool(args.all)
    failures: list[Failure] = []
    for record, record_dir in records:
        failures.extend(check_record(root, record_dir, record, gate2=gate2))
    failures.extend(check_top_index(evidence_dir, records, check_extra=args.record is None))

    code = exit_code(failures)
    if args.json:
        payload = {
            "mode": "single" if args.record else ("changed" if args.changed else "all"),
            "gate2": gate2,
            "records": len(records),
            "ok": code == 0,
            "failures": [
                {"code": item.code, "gate": item.gate, "record": item.record, "detail": item.detail}
                for item in failures
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return code

    for item in failures:
        print(f"[gate {item.gate}] {item.record}: {item.detail}")
    print(
        f"\n证据记录 {len(records)} 条；失败 {len(failures)} 条；"
        f"闸 2 {'开启' if gate2 else '关闭'}；退出码 {code}"
    )
    return code


if __name__ == "__main__":
    sys.exit(main())
