#!/usr/bin/env python3
r"""证据记录器：从一次真实 run 生成 receipt / patch / bundle。

对应 `docs/refactor/plans/04-过程资产.md` §3.3–§3.5。工具负责机器部分，
结论由人通过 `--conclusion` 给出；不在记录生成后改 README，否则会破坏三层 SHA。

数据来源：
* `GET /runs/{run_id}` 快照（`status/error`、`gates[]`、`usage`、`artifacts[]`）；
* `runs/<run_id>/records/.index.json`（该 run 的记录账本 SHA，可缺省）；
* `git diff HEAD`（或 `--patch` 指定现成 patch）、`git rev-parse HEAD`。

用法（仓库根）：
    .\.venv\Scripts\python.exe tools\evidence_record.py --run-id <id> ^
        --topic e2e-reject-rework --conclusion 通过 ^
        --command "..\\.venv\\Scripts\\python.exe scripts/e2e_demo.py --auto --demo-reject"

    # 离线：把快照存成 JSON 再记录
    .\.venv\Scripts\python.exe tools\evidence_record.py --snapshot run.json --topic ...

    # 回执里的退出码与耗时由调用方给（脚本不替人跑命令）
    --exit-code 0 --duration-ms 41230 --network mock --provider mock

    # 逐开关明细：插到 README 的「## 谁读它」前，并随 README 一起算 SHA
    --details switch-matrix.md

    # 非 run 记录：只读报告 / 结构审计，回执不含 run
    .\.venv\Scripts\python.exe tools\evidence_record.py --no-run --topic doc-drift-report ^
        --command "..\.venv\Scripts\python.exe tools/doc_drift.py --json" --conclusion 通过 ^
        --patch docs-fix.patch

退出码：0 = 记录已写入；2 = 参数/目录/数据缺失，记录未写入。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent

TOPIC_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,40}$")
AC_RE = re.compile(r"^AC-[0-9]{2,3}$")
AC_STATUSES = {"passed", "failed", "not_run", "skipped"}
SCREENSHOT_RE = re.compile(r"^(改动前|改动后)-.+\.png$")
MAX_SCREENSHOT_BYTES = 800 * 1024
MAX_RECORD_BYTES = 6 * 1024 * 1024
MAX_RECORD_FILES = 40


class RecordError(RuntimeError):
    """记录无法生成：参数、目录或数据缺失。"""


@dataclass
class RecordOptions:
    topic: str
    day: str
    command: str
    conclusion: str = "待填写"
    cwd: str = "backend"
    timeout_s: int = 900
    exit_code: int = 0
    duration_ms: int = 0
    provider: str = "mock"
    network: str = "mock"
    commit: str | None = None
    dirty: bool | None = None
    branch: str | None = None
    patch_path: Path | None = None
    screenshots: list[Path] = field(default_factory=list)
    ac: list[dict] = field(default_factory=list)
    stdout_path: Path | None = None
    stderr_path: Path | None = None
    notes: str = ""
    no_run: bool = False
    details_path: Path | None = None


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def root_hash(entries: list[dict]) -> str:
    """与 `tools/evidence_check.py` 同一算法：path + "\\0" + sha256 + "\\n" 排序聚合。"""
    lines = sorted((str(item["path"]), str(item["sha256"])) for item in entries)
    payload = "".join(f"{path}\0{digest}\n" for path, digest in lines).encode("utf-8")
    return sha256_bytes(payload)


def split_command(text: str) -> list[str]:
    """与 `tools/evidence_check.split_command` 同一口径（反斜杠按字面保留）。"""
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


def normalize_command(text: str, default_cwd: str) -> tuple[list[str], str, str]:
    """返回 (argv, cwd, 复跑全文)；允许 `--command` 自己带 `cd X && ` 前缀。"""
    argv = split_command(text)
    cwd = default_cwd
    if len(argv) >= 3 and argv[0].lower() == "cd" and argv[2] == "&&":
        cwd = argv[1]
        argv = argv[3:]
        full = text.strip()
    else:
        full = f"cd {cwd} && {text.strip()}"
    if not argv:
        raise RecordError("--command 去掉 cd 前缀后为空")
    return argv, cwd, full


def git(root: Path, *args: str, binary: bool = False) -> bytes | str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=not binary, encoding=None if binary else "utf-8",
        errors=None if binary else "replace", check=False,
    )
    if proc.returncode != 0:
        stderr = proc.stderr if isinstance(proc.stderr, str) else ""
        if binary and proc.stderr:
            stderr = proc.stderr.decode("utf-8", "replace")
        raise RecordError(f"git {' '.join(args)} 失败：{stderr.strip()[:300]}")
    return proc.stdout if binary else proc.stdout.strip()


def env_info(provider: str) -> dict:
    env = {
        "os": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "provider": provider,
    }
    try:
        node = subprocess.run(
            ["node", "--version"], capture_output=True, text=True, check=False, timeout=5,
        )
        if node.returncode == 0 and node.stdout.strip():
            env["node"] = node.stdout.strip().lstrip("v")
    except (OSError, subprocess.TimeoutExpired):
        pass
    return env


def parse_ac(items: list[str]) -> list[dict]:
    parsed: list[dict] = []
    for raw in items:
        if "=" not in raw:
            raise RecordError(f"--ac 需要 AC-01=passed 形式：{raw!r}")
        ac_id, status = raw.split("=", 1)
        ac_id, status = ac_id.strip(), status.strip()
        if not AC_RE.match(ac_id):
            raise RecordError(f"--ac 的 id 不匹配 {AC_RE.pattern}：{ac_id!r}")
        if status not in AC_STATUSES:
            raise RecordError(f"--ac 的 status 不在 {sorted(AC_STATUSES)} 内：{status!r}")
        parsed.append({"id": ac_id, "status": status, "evidence": ""})
    return parsed


def gate_entries(snapshot: dict) -> list[dict]:
    entries: list[dict] = []
    for gate in snapshot.get("gates", []):
        decision = gate.get("status")
        if decision not in ("approved", "rejected"):
            continue
        decision_body = gate.get("decision") if isinstance(gate.get("decision"), dict) else {}
        target = decision_body.get("target_node") or gate.get("reject_target")
        feedback = gate.get("feedback")
        entries.append({
            "node_key": str(gate.get("node_key") or ""),
            "kind": str(gate.get("kind") or "gate"),
            "decision": decision,
            "decided_by": str(gate.get("decided_by") or ""),
            "target_node": str(target) if target else None,
            "feedback_sha256": sha256_text(str(feedback)) if feedback else None,
        })
    return entries


def artifact_entries(snapshot: dict, root: Path) -> list[dict]:
    entries: list[dict] = []
    for artifact in snapshot.get("artifacts", []):
        path = str(artifact.get("path") or "")
        entry = {
            "kind": str(artifact.get("kind") or ""),
            "version": int(artifact.get("version") or 0),
            "path": path,
            "status": str(artifact.get("status") or ""),
        }
        disk = root / path if path else None
        if disk is not None and disk.is_file():
            entry["sha256"] = sha256_file(disk)
        entries.append(entry)
    return entries


def run_entries(snapshot: dict, runs_dir: Path) -> dict:
    run = snapshot.get("run") or {}
    run_id = str(run.get("id") or "")
    if not run_id:
        raise RecordError("快照里没有 run.id")
    entry = {"run_id": run_id, "status": str(run.get("status") or ""), "error": run.get("error")}
    index = runs_dir / run_id / "records" / ".index.json"
    if index.is_file():
        entry["records_index_sha256"] = sha256_file(index)
        try:
            data = json.loads(index.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                entry["records_index_files"] = len(data)
        except (OSError, json.JSONDecodeError):
            pass
    return entry


def usage_entries(snapshot: dict) -> dict:
    usage = snapshot.get("usage") or {}
    budget = usage.get("budget")
    return {
        "tokens_in": int(usage.get("tokens_in") or 0),
        "tokens_out": int(usage.get("tokens_out") or 0),
        "budget": int(budget) if isinstance(budget, int) and budget > 0 else None,
    }


DETAILS_HEADING_RE = re.compile(r"^##\s+谁读它\s*$", re.MULTILINE)


def read_details(path: Path | None) -> str:
    """读取 `--details` 明细：UTF-8 文本，统一成 LF；None 表示没有明细。"""
    if path is None:
        return ""
    if not path.is_file():
        raise RecordError(f"--details 文件不存在：{path}")
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RecordError(f"--details 不是 UTF-8 文本：{path}") from exc
    return text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")


def merge_details(readme: str, details: str) -> str:
    """明细插到 `## 谁读它` 之前；没有该标题就接在结论段之后。"""
    if not details:
        return readme
    block = details + "\n\n"
    heading = DETAILS_HEADING_RE.search(readme)
    if heading is not None:
        return readme[:heading.start()] + block + readme[heading.start():]
    first_blank = readme.find("\n\n", readme.find("结论"))
    if first_blank != -1:
        insert_at = first_blank + 2
        return readme[:insert_at] + block + readme[insert_at:]
    return readme.rstrip("\n") + "\n\n" + block


def readme_text(
    record: str, run: dict | None, options: RecordOptions, full_command: str,
    file_names: list[str], *, details: str = "",
) -> str:
    ac_text = ", ".join(f"{item['id']}({item['status']})" for item in options.ac) or "无"
    rows = [
        "| `README.md` | 评审先读结论与复跑命令 |",
        "| `receipt.json` | `tools/evidence_check.py` 闸 1/3 |",
    ]
    if any(name.endswith(".patch") for name in file_names):
        rows.append(
            f"| `*.patch` | 在 `{options.commit or '(未钉)'}` 上 `git apply --check`（闸 2） |"
        )
    if any(name.endswith(".png") for name in file_names):
        rows.append("| `改动前-*.png` / `改动后-*.png` | 评审看 UI 差异 |")
    run_line = (
        "- 运行：无（非 run 记录，如只读报告或结构审计）\n"
        if run is None
        else f"- 运行：`{run['run_id']}`（{run['status']}）\n"
    )
    head = (
        f"结论：{options.conclusion}\n"
        f"复跑：{full_command}\n"
        f"覆盖 AC：{ac_text}\n"
        f"复核：{options.day}（复核时改为当天）\n"
        f"\n# {options.topic}\n\n"
        f"- 记录：`{record}`\n"
        f"{run_line}"
        f"- 钉住 commit：`{options.commit or '(未钉)'}`\n"
        "- 记录生成：`tools/evidence_record.py`；结论行由人填。\n"
        "\n## 谁读它\n\n"
        "| 文件 | 谁读它 |\n"
        "| --- | --- |\n"
    )
    return merge_details(head + "\n".join(rows) + "\n", details)


def write_json(path: Path, data: dict) -> bytes:
    body = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    path.write_bytes(body)
    return body


def prepare_patch(
    root: Path, target: Path, topic: str, patch_path: Path | None,
) -> tuple[Path, bytes]:
    if patch_path is not None:
        if not patch_path.is_file():
            raise RecordError(f"--patch 文件不存在：{patch_path}")
        patch = patch_path.read_bytes()
    else:
        patch = git(root, "diff", "--binary", "--no-color", "HEAD", binary=True)
        if isinstance(patch, str):
            patch = patch.encode("utf-8")
    if not patch.strip():
        raise RecordError(
            "工作区相对 HEAD 没有 diff；用 --patch 指定现成 patch，或先产生真实改动"
        )
    name = f"{topic}-{sha256_bytes(patch)[:6]}.patch"
    path = target / name
    path.write_bytes(patch)
    return path, patch


def prepare_screenshots(target: Path, screenshots: list[Path]) -> list[Path]:
    written: list[Path] = []
    for source in screenshots:
        if not source.is_file():
            raise RecordError(f"截图不存在：{source}")
        if not SCREENSHOT_RE.match(source.name):
            raise RecordError(f"截图名必须是 改动前-*.png / 改动后-*.png：{source.name}")
        if source.stat().st_size > MAX_SCREENSHOT_BYTES:
            raise RecordError(f"截图超过 800 KB：{source.name}")
        destination = target / source.name
        shutil.copyfile(source, destination)
        written.append(destination)
    return written


def _file_entry(path: Path, role: str) -> dict:
    data = path.read_bytes()
    return {"path": path.name, "role": role, "sha256": sha256_bytes(data), "bytes": len(data)}


def record_from_snapshot(  # noqa: PLR0912, PLR0915 - 一条记录的顺序写盘
    root: Path,
    evidence_dir: Path,
    runs_dir: Path,
    snapshot: dict,
    options: RecordOptions,
) -> dict:
    """写一条记录；返回摘要。失败时清掉本次创建的目录，不留下半截记录。"""
    if not options.no_run and (
        not isinstance(snapshot, dict) or not isinstance(snapshot.get("run"), dict)
    ):
        raise RecordError("快照缺少 run 对象")
    if not TOPIC_RE.match(options.topic):
        raise RecordError(f"topic 不匹配 {TOPIC_RE.pattern}：{options.topic!r}")
    try:
        date.fromisoformat(options.day)
    except ValueError as exc:
        raise RecordError(f"--date 不是 YYYY-MM-DD：{options.day!r}") from exc
    if not options.command.strip():
        raise RecordError("--command 不能为空")
    if options.conclusion not in ("通过", "失败（预期红）", "失败(预期红)", "待填写"):
        raise RecordError(
            f"--conclusion 只能是 通过 / 失败（预期红） / 待填写：{options.conclusion!r}"
        )

    record = f"{options.day}/{options.topic}"
    target = evidence_dir / options.day / options.topic
    if target.exists() and any(target.iterdir()):
        raise RecordError(f"记录已存在，证据只追加：{target}（请换 topic 或日期）")

    if options.commit is None:
        options.commit = str(git(root, "rev-parse", "--short", "HEAD"))
    if options.branch is None:
        options.branch = str(git(root, "rev-parse", "--abbrev-ref", "HEAD"))
    if options.dirty is None:
        options.dirty = bool(str(git(root, "status", "--porcelain")))

    created = False
    index_added = False
    try:
        target.mkdir(parents=True, exist_ok=True)
        created = True
        patch_path, patch_bytes = prepare_patch(root, target, options.topic, options.patch_path)
        screenshots = prepare_screenshots(target, options.screenshots)
        run = None if options.no_run else run_entries(snapshot, runs_dir)

        account = options.ac
        argv, cwd, full_command = normalize_command(options.command, options.cwd)
        details = read_details(options.details_path)
        readme = readme_text(
            record, run, options, full_command,
            [patch_path.name] + [p.name for p in screenshots],
            details=details,
        )
        (target / "README.md").write_text(readme, encoding="utf-8", newline="\n")

        files: list[dict] = [_file_entry(target / "README.md", "readme")]
        files.extend(_file_entry(path, "screenshot") for path in screenshots)
        files.append(_file_entry(patch_path, "patch"))

        receipt: dict = {
            "schema_version": 1,
            "record_id": record,
            "created_at": datetime.now(UTC).astimezone().isoformat(timespec="seconds"),
            "git": {
                "commit": options.commit,
                "dirty": bool(options.dirty),
                "branch": options.branch,
            },
            "env": env_info(options.provider),
            "command": {
                "argv": argv,
                "cwd": cwd,
                "timeout_s": options.timeout_s,
            },
            "result": {
                "exit_code": options.exit_code,
                "duration_ms": options.duration_ms,
            },
            "gates": gate_entries(snapshot),
            "usage": usage_entries(snapshot),
            "ac": account,
            "artifacts": artifact_entries(snapshot, root),
            "reproducible": {
                "command": full_command,
                "expected_exit_code": options.exit_code,
                "network": options.network,
            },
            "files": files,
            "root_sha256": root_hash(files),
        }
        if run is not None:
            receipt["run"] = run
        if options.stdout_path is not None:
            if not options.stdout_path.is_file():
                raise RecordError(f"--stdout 文件不存在：{options.stdout_path}")
            receipt["result"]["stdout_sha256"] = sha256_file(options.stdout_path)
        if options.stderr_path is not None:
            if not options.stderr_path.is_file():
                raise RecordError(f"--stderr 文件不存在：{options.stderr_path}")
            tail = options.stderr_path.read_text(encoding="utf-8", errors="replace").splitlines()
            receipt["result"]["stderr_tail"] = tail[-40:]
        if options.notes:
            receipt["notes"] = options.notes[:2000]

        receipt_bytes = write_json(target / "receipt.json", receipt)
        bundle_files = [
            *files,
            {
                "path": "receipt.json",
                "role": "receipt",
                "sha256": sha256_bytes(receipt_bytes),
                "bytes": len(receipt_bytes),
            },
        ]
        bundle = {
            "record_id": record,
            "created_at": receipt["created_at"],
            "receipt_sha256": sha256_bytes(receipt_bytes),
            "root_sha256": root_hash(bundle_files),
            "files": bundle_files,
        }
        bundle_bytes = write_json(target / "bundle.json", bundle)

        _append_index(evidence_dir, record, bundle, bundle_bytes)
        index_added = True
        _enforce_size(target)
        return {
            "record": record,
            "dir": target.as_posix(),
            "root_sha256": receipt["root_sha256"],
            "receipt_sha256": sha256_bytes(receipt_bytes),
            "bundle_sha256": sha256_bytes(bundle_bytes),
            "patch_bytes": len(patch_bytes),
        }
    except Exception:
        if created:
            shutil.rmtree(target, ignore_errors=True)
        if index_added:
            _drop_index_entry(evidence_dir / "bundle.json", record)
        raise


def _append_index(evidence_dir: Path, record: str, bundle: dict, bundle_bytes: bytes) -> None:
    index_path = evidence_dir / "bundle.json"
    if index_path.is_file():
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RecordError(f"evidence/bundle.json 无法解析：{exc}") from exc
    else:
        index = {"schema_version": 1, "records": []}
    if not isinstance(index, dict) or not isinstance(index.get("records"), list):
        raise RecordError("evidence/bundle.json 结构不对：需要 records 数组")
    if any(item.get("dir") == record for item in index["records"] if isinstance(item, dict)):
        raise RecordError(f"顶层证据索引已有条目：{record}")
    now = datetime.now(UTC).astimezone().isoformat(timespec="seconds")
    index["updated_at"] = now
    index["records"].append({
        "dir": record,
        "root_sha256": bundle["root_sha256"],
        "bundle_sha256": sha256_bytes(bundle_bytes),
        "verified_at": now,
    })
    write_json(index_path, index)


def _drop_index_entry(index_path: Path, record: str) -> None:
    """回滚本次追加的索引条目；其它条目一个字节不动。"""
    if not index_path.is_file():
        return
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
        if not isinstance(index, dict) or not isinstance(index.get("records"), list):
            return
        index["records"] = [
            item for item in index["records"]
            if not (isinstance(item, dict) and item.get("dir") == record)
        ]
        write_json(index_path, index)
    except (OSError, json.JSONDecodeError):
        return


def _enforce_size(target: Path) -> None:
    files = [path for path in target.rglob("*") if path.is_file()]
    if len(files) > MAX_RECORD_FILES:
        raise RecordError(f"单条记录文件数 {len(files)} 超过 {MAX_RECORD_FILES}")
    total = sum(path.stat().st_size for path in files)
    if total > MAX_RECORD_BYTES:
        raise RecordError(f"单条记录体积 {total} 字节超过 {MAX_RECORD_BYTES}")


def fetch_snapshot(base: str, run_id: str) -> dict:
    with httpx.Client(base_url=base, timeout=30.0) as client:
        resp = client.get(f"/runs/{run_id}")
        resp.raise_for_status()
        return resp.json()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="证据记录器：生成 receipt/patch/bundle")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--run-id", help="要记录的 run id（从运行中的服务拉快照）")
    source.add_argument("--snapshot", type=Path, help="离线快照 JSON")
    parser.add_argument(
        "--no-run", action="store_true",
        help="非 run 记录（只读报告 / 结构审计）：回执不含 run，可与 --snapshot 互斥",
    )
    parser.add_argument("--base", default="http://127.0.0.1:8099/api", help="后端 API 前缀")
    parser.add_argument("--topic", required=True, help="记录主题（kebab-case，3–41 字符）")
    parser.add_argument("--date", dest="day", default=date.today().isoformat())
    parser.add_argument("--command", required=True, help="被记录的命令原文；README 的复跑行")
    parser.add_argument(
        "--conclusion", required=True, choices=["通过", "失败（预期红）", "待填写"],
        help="结论由人给出；记录器只负责写字节，避免改 README 后 SHA 失配",
    )
    parser.add_argument("--cwd", default="backend")
    parser.add_argument("--timeout-s", type=int, default=900)
    parser.add_argument("--exit-code", type=int, default=0)
    parser.add_argument("--duration-ms", type=int, default=0)
    parser.add_argument("--network", choices=["none", "mock", "real"], default="mock")
    parser.add_argument("--provider", choices=["mock", "real"], default="mock")
    parser.add_argument("--commit", help="钉住的 commit；缺省 git rev-parse --short HEAD")
    parser.add_argument("--branch", help="分支名；缺省当前分支")
    parser.add_argument("--patch", type=Path, help="现成 patch；缺省导出 git diff HEAD")
    parser.add_argument("--screenshot", type=Path, action="append", default=[])
    parser.add_argument(
        "--ac", action="append", default=[], metavar="AC-01=passed",
        help="覆盖的验收条目；可重复",
    )
    parser.add_argument("--stdout", type=Path, help="原始 stdout 文件（只存 SHA-256）")
    parser.add_argument("--stderr", type=Path, help="原始 stderr 文件（只存末 40 行）")
    parser.add_argument(
        "--details", type=Path,
        help="逐开关明细 Markdown（UTF-8/LF）；插到 README 的「## 谁读它」前并计入 README SHA",
    )
    parser.add_argument("--notes", default="")
    parser.add_argument("--runs-dir", type=Path, help="run 产物根（默认 <root>/runs）")
    parser.add_argument("--evidence-dir", type=Path, help="证据根（默认 <root>/evidence）")
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根（默认脚本所在仓库）")
    parser.add_argument("--json", action="store_true", help="输出机读摘要")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    evidence_dir = (args.evidence_dir or root / "evidence").resolve()
    runs_dir = (args.runs_dir or root / "runs").resolve()
    if args.no_run and (args.run_id or args.snapshot):
        parser.error("--no-run 不能与 --run-id / --snapshot 同时使用")
    if not args.no_run and not (args.run_id or args.snapshot):
        parser.error("需要 --run-id / --snapshot，或显式 --no-run")
    try:
        if args.no_run:
            snapshot: dict = {}
        elif args.snapshot is not None:
            snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
        else:
            snapshot = fetch_snapshot(args.base, args.run_id)
        options = RecordOptions(
            topic=args.topic,
            day=args.day,
            command=args.command,
            conclusion=args.conclusion,
            cwd=args.cwd,
            timeout_s=args.timeout_s,
            exit_code=args.exit_code,
            duration_ms=args.duration_ms,
            provider=args.provider,
            network=args.network,
            commit=args.commit,
            branch=args.branch,
            patch_path=args.patch,
            screenshots=list(args.screenshot),
            ac=parse_ac(args.ac),
            stdout_path=args.stdout,
            stderr_path=args.stderr,
            notes=args.notes,
            no_run=args.no_run,
            details_path=args.details,
        )
        summary = record_from_snapshot(root, evidence_dir, runs_dir, snapshot, options)
    except (RecordError, OSError, json.JSONDecodeError) as exc:
        print(f"[evidence] 记录失败：{exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    print(f"[evidence] 已写入 {summary['record']}")
    print(f"[evidence] receipt sha256：{summary['receipt_sha256']}")
    print(f"[evidence] bundle  sha256：{summary['bundle_sha256']}")
    if args.conclusion == "待填写":
        print(
            "[evidence] 结论仍为待填写，闸 1 会红；请换 topic 重记并传 "
            "`--conclusion 通过` 或 `--conclusion 失败（预期红）`。"
        )
    else:
        print(f"[evidence] 下一步：tools/evidence_check.py --record {summary['record']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
