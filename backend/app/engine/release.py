"""发布阶段：交付三件套核验、发布清单、zip + SHA256SUMS + git tag。

入口是 :func:`run_package`：verify 节点在 ``config.mode == "release_package"``
时调用它（见 ``runners/verify.py`` 的 ``_MODE_TARGETS``）。

本模块与工作区导出（bundle）那条线保持独立：不 import 别人的模块，git 操作只用模块内
私有的最小 helper，免得多条线互相拖累。
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from app.artifacts import writer
from app.artifacts.store import artifacts_dir, workspace_dir, write_json_artifact
from app.engine.events import emit
from app.engine.runners.base import NodeContext, NodeFailureError

#: 三件套的固定相对路径。
README_REL = "README.md"
INSTALL_REL = "docs/INSTALL.md"

#: 打包与清单都跳过的目录：版本库、缓存、依赖、运行产物、发布产物、虚拟环境。
SKIP_DIRS = frozenset({
    ".git", "__pycache__", "node_modules", "runs",
    ".pytest-tmp", ".pytest_cache", "dist", ".venv", "venv",
})

#: 字节码碎屑：即便某天 __pycache__ 改了名，也不把 .pyc 打进包。
SKIP_SUFFIXES = frozenset({".pyc", ".pyo"})

#: ``git add`` 的排除路径规格：dist 是发布产物，不该被提交成源码快照。
_EXCLUDE_PATHSPEC = tuple(f":(exclude){name}" for name in sorted(SKIP_DIRS) if name != ".git")

#: git 身份与签名开关：工作区可能是临时目录，不能依赖全局配置，也不许因为签名失败卡住。
_GIT_CONFIG = (
    "-c", "user.name=am-workflow",
    "-c", "user.email=am@local",
    "-c", "commit.gpgsign=false",
    "-c", "tag.gpgSign=false",
)

_CONSOLE_SCRIPTS = (
    (re.compile(r"^\s*\[project\.scripts\]", re.M), "pyproject.toml#project.scripts"),
    (re.compile(r"^\s*\[tool\.poetry\.scripts\]", re.M), "pyproject.toml#poetry.scripts"),
)


# ---------------- 交付三件套 ----------------


def _read_text(path: Path) -> str:
    """读文本文件；坏编码不抛异常，交给调用方按"内容是否符合预期"判断。"""
    return path.read_text(encoding="utf-8", errors="replace")


def _is_skipped(path: Path, workspace: Path) -> bool:
    """路径里带跳过目录（相对工作区判断，避免父目录名误伤）。"""
    try:
        rel_parts = path.relative_to(workspace).parts
    except ValueError:
        return True
    return any(part in SKIP_DIRS for part in rel_parts)


def _rel(path: Path, workspace: Path) -> str:
    return path.relative_to(workspace).as_posix()


def _console_scripts_entry(workspace: Path) -> str:
    """Python 项目在打包元数据里声明的命令入口（``console_scripts``）。"""
    for pattern, label in _CONSOLE_SCRIPTS:
        pyproject = workspace / "pyproject.toml"
        if pyproject.is_file() and pattern.search(_read_text(pyproject)):
            return label
    for name in ("setup.py", "setup.cfg"):
        path = workspace / name
        if path.is_file() and "console_scripts" in _read_text(path):
            return f"{name}#console_scripts"
    return ""


def _node_entry(workspace: Path) -> str:
    """Node 项目入口：``package.json#bin`` 优先，其次 ``bin/*.mjs``。"""
    package = workspace / "package.json"
    if package.is_file():
        try:
            data = json.loads(_read_text(package))
        except ValueError:
            data = None
        if isinstance(data, dict) and data.get("bin"):
            return "package.json#bin"
    bin_dir = workspace / "bin"
    if bin_dir.is_dir():
        for path in sorted(bin_dir.glob("*.mjs")):
            if path.is_file():
                return _rel(path, workspace)
    return ""


def detect_entry(workspace: Path) -> str:
    """探测可执行入口，返回可直接给人看的入口描述；没有入口返回空串。

    判定顺序按"越靠前越像真正的启动方式"排：根 ``__main__.py`` → 任意层
    ``__main__.py`` → ``console_scripts`` → ``package.json#bin`` → ``bin/*.mjs``。
    """
    direct = workspace / "__main__.py"
    if direct.is_file():
        return "__main__.py"
    for path in sorted(workspace.rglob("__main__.py")):
        if path.is_file() and not _is_skipped(path, workspace):
            return _rel(path, workspace)
    return _console_scripts_entry(workspace) or _node_entry(workspace)


def _entry_path(workspace: Path, entry: str) -> Path | None:
    """入口描述 → 真实文件路径（``xxx#section`` 取前面那段）。"""
    text = entry.split("#", 1)[0].strip()
    if not text:
        return None
    path = workspace / text
    return path if path.is_file() else None


def ensure_delivery_trio(workspace: Path) -> dict:
    """核验交付三件套，缺项硬失败并点名到底缺哪个。

    三件套：``README.md``（非空）、可执行入口、``docs/INSTALL.md``（非空）。
    "有文件但空白"与"没有文件"一样算缺——空 README 等于没写安装/运行/参数/退出码。
    """
    missing: list[str] = []
    readme = workspace / README_REL
    if not readme.is_file() or not _read_text(readme).strip():
        missing.append(f"{README_REL}（缺失或内容为空）")
    install = workspace / INSTALL_REL
    if not install.is_file() or not _read_text(install).strip():
        missing.append(f"{INSTALL_REL}（缺失或内容为空）")
    entry = detect_entry(workspace)
    if not entry:
        missing.append(
            "可执行入口（__main__.py / console_scripts / package.json#bin / bin/*.mjs 都没有）"
        )
    if missing:
        raise NodeFailureError(f"交付三件套缺失：{'；'.join(missing)}", fatal=True)
    paths = [README_REL, INSTALL_REL]
    entry_file = _entry_path(workspace, entry)
    if entry_file is not None:
        rel = _rel(entry_file, workspace)
        if rel not in paths:
            paths.append(rel)
    return {"ok": True, "entry": entry, "paths": paths}


# ---------------- 发布清单 ----------------


def _iter_entries(workspace: Path) -> list[Path]:
    """工作区里要写进清单的条目（文件 + 目录），按相对路径排序。"""
    out: list[Path] = []
    for path in sorted(workspace.rglob("*")):
        if _is_skipped(path, workspace):
            continue
        if path.suffix.lower() in SKIP_SUFFIXES:
            continue
        out.append(path)
    return out


def _path_type(rel: str, entry: str, *, is_dir: bool) -> str:
    """清单里的条目类型：``file/dir/zip/bin/apk``。"""
    if is_dir:
        return "dir"
    lowered = rel.lower()
    if lowered.endswith(".zip"):
        return "zip"
    if lowered.endswith(".apk"):
        return "apk"
    if rel == entry.split("#", 1)[0] or lowered.startswith("bin/"):
        return "bin"
    return "file"


def _sha256_file(path: Path) -> str:
    """流式计算文件摘要，别把大产物整读进内存。"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def build_manifest(run_id: str, workspace: Path, entry: str, *,
                   release: dict | None = None,
                   created_by: str | None = None) -> dict:
    """扫描工作区，把交付清单写成 ``delivery_manifest`` 工件。

    正文是合法 JSON（``write_json_artifact`` 负责序列化）：
    ``{"run_id", "generated_at", "entry", "paths": [...], "release": {...}}``，
    ``paths`` 每项形如 ``{"path", "type", "bytes", "sha256"}``。

    额外附一份 ``declarations``：verify 的交付校验（``runners/verify.py`` 的
    ``_check_delivery``）认的键是 declarations/artifacts/items/files，给同一批**非空文件**
    的 ``{"path","type"}`` 副本，清单就不会被当成"解析不出来的坏正文"。
    目录与 0 字节文件不进 declarations——它们过不了 artifact_check 的存在性校验。
    """
    entries: list[dict] = []
    for path in _iter_entries(workspace):
        is_dir = path.is_dir()
        rel = _rel(path, workspace)
        try:
            size = 0 if is_dir else path.stat().st_size
        except OSError:
            continue
        entries.append({
            "path": rel,
            "type": _path_type(rel, entry, is_dir=is_dir),
            "bytes": size,
            "sha256": "" if is_dir else _sha256_file(path),
        })
    data = {
        "run_id": run_id,
        "generated_at": _now(),
        "entry": entry,
        "paths": entries,
        "release": dict(release or {}),
        "declarations": [
            {"path": item["path"], "type": item["type"]}
            for item in entries
            if item["type"] != "dir" and item["bytes"] > 0
        ],
    }
    record = write_json_artifact(run_id, "delivery_manifest", data, created_by=created_by)
    # 与 acceptance_map 的约定保持一致：工件落库之外，再给磁盘一份纯 JSON 方便外部工具读
    writer.put_json(artifacts_dir(run_id) / "delivery_manifest.json", data, run_id=run_id,
                    kind="delivery_manifest", writer="release")
    return {"manifest": data, "artifact": record}


# ---------------- 打包 ----------------


#: 运行工作区目录名本身就是 ``workspace``，拿它当发布名会得到 ``workspace-v0.1.0.zip``，
#: 发出去没人知道是什么东西；命中这些名字时改用项目元数据或 ``app``。
_GENERIC_DIR_NAMES = frozenset({"workspace", "app-workspace", "repo", "project"})


def _project_name(workspace: Path) -> str:
    """从项目元数据取发布名：``pyproject.toml`` 的 ``[project].name`` 优先，其次 ``package.json``。"""
    pyproject = workspace / "pyproject.toml"
    if pyproject.is_file():
        match = re.search(r'(?ms)^\s*\[project\][^\[]*?^\s*name\s*=\s*"([^"]+)"',
                          _read_text(pyproject))
        if match:
            return match.group(1).strip()
    package = workspace / "package.json"
    if package.is_file():
        try:
            data = json.loads(_read_text(package) or "{}")
        except json.JSONDecodeError:
            data = {}
        if isinstance(data, dict):
            return str(data.get("name") or "").strip()
    return ""


def _release_target(config: dict, workspace: Path) -> tuple[str, str]:
    """取发布名与版本：``config.release`` 显式优先，其次项目元数据，最后 ``app`` + ``0.1.0``。"""
    release = config.get("release") or {}
    name = str(release.get("name") or "").strip()
    if not name:
        name = _project_name(workspace)
    if not name and workspace.name.lower() not in _GENERIC_DIR_NAMES:
        name = workspace.name
    name = re.sub(r"[\\/:\s]+", "-", name).strip("-.") or "app"
    version = str(release.get("version") or "").strip() or "0.1.0"
    version = re.sub(r"[^\w.+-]", "", version).strip(".-") or "0.1.0"
    return name, version


def _create_zip(workspace: Path, archive: Path) -> int:
    """把工作区里的交付文件打成 zip，返回写入的文件数。"""
    count = 0
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in _iter_entries(workspace):
            if path.is_dir():
                continue
            zf.write(path, _rel(path, workspace))
            count += 1
    return count


def _git(workspace: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """在 ``workspace`` 里跑 git，身份/签名一律用命令行配置，不依赖全局设置。"""
    command = ["git", "-C", str(workspace), *_GIT_CONFIG, *args]
    try:
        proc = subprocess.run(
            command, check=False, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=180,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise NodeFailureError(f"git 不可用：{exc}", fatal=True) from exc
    if check and proc.returncode != 0:
        output = (proc.stderr or proc.stdout or "").strip()
        tail = "\n".join(output.splitlines()[-10:])
        raise NodeFailureError(
            f"git {' '.join(args)} 失败（退出码 {proc.returncode}）：{tail or '（无输出）'}",
            fatal=True,
        )
    return proc


def _commit_snapshot(workspace: Path, message: str) -> str:
    """把工作区当前内容提交成快照（dist 除外），返回 HEAD 提交号。"""
    _git(workspace, "add", "-A", "--", ".", *_EXCLUDE_PATHSPEC)
    status = _git(workspace, "status", "--porcelain", "--", ".", *_EXCLUDE_PATHSPEC)
    if status.stdout.strip():
        _git(workspace, "commit", "-m", message)
    head = _git(workspace, "rev-parse", "--verify", "HEAD", check=False)
    if head.returncode != 0:
        raise NodeFailureError("工作区没有可提交的内容，无法打 tag", fatal=True)
    return head.stdout.strip()


def _ensure_tag(workspace: Path, tag: str, run_id: str) -> str:
    """保证 ``tag`` 指向当前工作区快照，返回 HEAD 提交号。

    工作区不是 git 仓库就先 ``git init`` 并首提交；同名的已有 tag 只在指向同一个
    提交时才视为幂等成功——指向别处一律硬失败，绝不悄悄覆盖已发出的发布标签。
    """
    if not (workspace / ".git").exists():
        _git(workspace, "init", "-b", "main")
    head = _commit_snapshot(workspace, f"chore: release snapshot {tag}")
    existing = _git(workspace, "rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}",
                    check=False)
    if existing.returncode == 0:
        target = existing.stdout.strip()
        if target == head:
            return head
        raise NodeFailureError(
            f"tag {tag} 已存在且指向 {target[:12]}，与当前 HEAD {head[:12]} 不一致："
            "拒绝覆盖已有发布标签",
            fatal=True,
        )
    _git(workspace, "tag", "-a", tag, "-m", f"run:{run_id}")
    return head


def _release_md(*, name: str, version: str, entry: str, zip_rel: str, digest: str,
                tag: str, run_id: str, commit: str, files: int) -> str:
    """``dist/RELEASE.md``：装、用、验、已知限制四节，全部写具体值。"""
    entry_file = entry.split("#", 1)[0]
    skipped = "、".join(f"`{name}`" for name in sorted(SKIP_DIRS))
    return (
        f"# 发布说明 {name} v{version}\n\n"
        f"## Install\n\n"
        f"1. 解压 `{zip_rel}` 到目标目录。\n"
        f"2. 按 `{INSTALL_REL}` 安装依赖。\n"
        f"3. 入口：`{entry}`（本次包内共 {files} 个文件）。\n\n"
        f"## Usage\n\n"
        f"- 启动入口：`{entry}`。\n"
        f"- 参数与退出码含义见 `{README_REL}`。\n"
        f"- run_id：`{run_id}`。\n\n"
        f"## Verify\n\n"
        f"- 发布包：`{zip_rel}`\n"
        f"- sha256：`{digest}`\n"
        f"- 摘要清单：`dist/SHA256SUMS`（`<sha256>  <filename>`，可在包目录执行 "
        f"`sha256sum -c SHA256SUMS`）。\n"
        f"- git tag：`{tag}`，提交 `{commit}`。\n"
        f"- 入口文件：`{entry_file}`。\n\n"
        f"## Known-limits\n\n"
        f"- 发布包不含 {skipped}。\n"
        f"- 三件套已核验；入口的冒烟启动不在本步骤内执行，运行问题以 `{README_REL}` 的"
        f"退出码说明为准。\n"
        f"- tag 只是本地标签：远端推送与制品上传不在本步骤范围内。\n"
    )


async def run_package(ctx: NodeContext) -> dict:
    """verify 节点的 ``release_package`` 模式：核验三件套 → 出包 → 摘要 → 打标签 → 清单。"""
    run_id = ctx.run_id
    workspace = workspace_dir(run_id)
    config = ctx.config or {}
    trio = ensure_delivery_trio(workspace)
    entry = trio["entry"]
    # 第一版清单：先把交付文件登记下来，打包失败时也留得下证据
    build_manifest(run_id, workspace, entry, created_by=ctx.node_key)

    name, version = _release_target(config, workspace)
    dist = workspace / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    archive = dist / f"{name}-v{version}.zip"
    if archive.exists():
        archive.unlink()
    files = _create_zip(workspace, archive)
    digest = _sha256_file(archive)
    writer.put_text(dist / "SHA256SUMS", f"{digest}  {archive.name}\n",
                    run_id=run_id, kind="release", writer="release")
    await emit(run_id, "node_log", ctx.node_id,
               {"level": "info",
                "message": f"发布包 {_rel(archive, workspace)}（{files} 个文件，sha256 {digest}）"})

    tag = f"v{version}"
    commit = _ensure_tag(workspace, tag, run_id)
    zip_rel = _rel(archive, workspace)
    writer.put_text(
        dist / "RELEASE.md",
        _release_md(name=name, version=version, entry=entry, zip_rel=zip_rel, digest=digest,
                    tag=tag, run_id=run_id, commit=commit, files=files),
        run_id=run_id, kind="release", writer="release")
    release = {
        "zip": zip_rel,
        "sha256": digest,
        "tag": tag,
        "size": archive.stat().st_size,
    }
    built = build_manifest(run_id, workspace, entry, release=release, created_by=ctx.node_key)
    summary = f"发布包 {zip_rel}（sha256 前 12 位 {digest[:12]}…，tag {tag}）"
    return {"summary": summary, "release": release, "artifact": built["artifact"]}


__all__ = [
    "build_manifest",
    "detect_entry",
    "ensure_delivery_trio",
    "run_package",
]
