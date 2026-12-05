"""P1-2 发布阶段：三件套核验、发布清单、zip/SHA256SUMS、git tag 与 RELEASE.md。

建 run 的方式与 ``tests/test_verify_gates.py`` 一致：``init_db() + seed_defaults()``
走 conftest 指向的临时 sqlite / 临时 runs 目录，不碰仓库里的真实 runs。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from app.artifacts import store
from app.db.base import init_db, session_scope
from app.db.models import Node, Run, Workflow, new_run_id
from app.engine.release import (
    _release_target,
    build_manifest,
    detect_entry,
    ensure_delivery_trio,
    run_package,
)
from app.engine.runners import NodeContext, NodeFailureError
from app.engine.templates import seed_defaults

GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None, reason="环境里没有 git 可执行文件")


@pytest.fixture()
def run_ctx() -> tuple[str, int]:
    """造一条真实 run + package 节点：工件表对 runs 有外键。"""
    init_db()
    seed_defaults()
    with session_scope() as s:
        wf = s.query(Workflow).filter(Workflow.template_key == "sdlc_v1").first()
        run = Run(id=new_run_id(), workflow_id=wf.id, status="running", idea_text="发布打包")
        s.add(run)
        s.flush()
        node = Node(
            run_id=run.id,
            node_key="package",
            type="VERIFY",
            name="发布打包",
            phase="release",
            status="running",
        )
        s.add(node)
        s.flush()
        return run.id, node.id


def _ctx(run_id: str, node_id: int, **config) -> NodeContext:
    return NodeContext(
        run_id=run_id,
        node_id=node_id,
        node_key="package",
        type="VERIFY",
        name="发布打包",
        phase="release",
        config={"type_key": "verify.command", **config},
        assignee={},
        attempt_id=1,
        attempt_no=1,
    )


def _write_trio(workspace: Path, *, readme: str | None = "# demo\n\n跑 `python .`\n",
                install: str | None = "# 安装\n\npython -m venv .venv\n",
                entry: str | None = "print('hi')\n") -> None:
    """铺一份最小交付工作区；传 ``None`` 就故意缺那一件。"""
    workspace.mkdir(parents=True, exist_ok=True)
    if readme is not None:
        (workspace / "README.md").write_text(readme, encoding="utf-8")
    if install is not None:
        (workspace / "docs").mkdir(exist_ok=True)
        (workspace / "docs" / "INSTALL.md").write_text(install, encoding="utf-8")
    if entry is not None:
        (workspace / "__main__.py").write_text(entry, encoding="utf-8")


def _manifest_body(run_id: str) -> dict:
    raw = store.read_artifact(run_id, "delivery_manifest")
    assert raw is not None
    _meta, body = store.parse_front_matter(raw)
    return json.loads(body)


def test_missing_trio_names_the_missing_files(run_ctx: tuple[str, int]) -> None:
    """缺 ``docs/INSTALL.md`` 与入口时，报错要点名到底缺哪个，且是硬失败。"""
    run_id, _node_id = run_ctx
    workspace = store.workspace_dir(run_id)
    _write_trio(workspace, install=None, entry=None)

    with pytest.raises(NodeFailureError) as excinfo:
        ensure_delivery_trio(workspace)
    message = str(excinfo.value)
    assert excinfo.value.fatal is True
    assert message.startswith("交付三件套缺失：")
    assert "docs/INSTALL.md" in message
    assert "入口" in message
    assert "README.md" not in message.split("：", 1)[1]


def test_blank_readme_counts_as_missing(run_ctx: tuple[str, int]) -> None:
    """空 README 等于没写安装/运行/参数/退出码，按缺失处理。"""
    run_id, _node_id = run_ctx
    workspace = store.workspace_dir(run_id)
    _write_trio(workspace, readme="   \n\n")

    with pytest.raises(NodeFailureError) as excinfo:
        ensure_delivery_trio(workspace)
    assert "README.md" in str(excinfo.value)


def test_trio_ok_returns_entry_and_paths(run_ctx: tuple[str, int]) -> None:
    """三件套齐了要返回入口描述与已核验路径。"""
    run_id, _node_id = run_ctx
    workspace = store.workspace_dir(run_id)
    _write_trio(workspace)

    done = ensure_delivery_trio(workspace)
    assert done["ok"] is True
    assert done["entry"] == "__main__.py"
    assert done["paths"] == ["README.md", "docs/INSTALL.md", "__main__.py"]


def test_detect_entry_console_scripts_and_node_bin(tmp_path: Path) -> None:
    """Python 的 console_scripts 与 Node 的 package.json#bin / bin/*.mjs 都要认。"""
    py = tmp_path / "pyproj"
    py.mkdir()
    (py / "pyproject.toml").write_text(
        "[project]\nname = \"demo\"\n\n[project.scripts]\ndemo = \"demo.cli:main\"\n",
        encoding="utf-8",
    )
    assert detect_entry(py) == "pyproject.toml#project.scripts"

    node = tmp_path / "nodeproj"
    (node / "bin").mkdir(parents=True)
    (node / "bin" / "cli.mjs").write_text("#!/usr/bin/env node\n", encoding="utf-8")
    assert detect_entry(node) == "bin/cli.mjs"
    (node / "package.json").write_text('{"name": "demo", "bin": {"demo": "bin/cli.mjs"}}\n',
                                       encoding="utf-8")
    assert detect_entry(node) == "package.json#bin"


def test_manifest_lists_paths_with_sha256(run_ctx: tuple[str, int]) -> None:
    """清单要写全 path/type/bytes/sha256，并跳过 .git 与 __pycache__。"""
    run_id, _node_id = run_ctx
    workspace = store.workspace_dir(run_id)
    _write_trio(workspace)
    (workspace / "src").mkdir()
    (workspace / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (workspace / ".git").mkdir()
    (workspace / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (workspace / "__pycache__").mkdir()
    (workspace / "__pycache__" / "app.cpython-313.pyc").write_bytes(b"\x00\x01")

    trio = ensure_delivery_trio(workspace)
    built = build_manifest(run_id, workspace, trio["entry"])
    items = {item["path"]: item for item in built["manifest"]["paths"]}

    readme = workspace / "README.md"
    assert items["README.md"]["sha256"] == hashlib.sha256(readme.read_bytes()).hexdigest()
    assert items["README.md"]["bytes"] == readme.stat().st_size
    assert items["README.md"]["type"] == "file"
    assert items["__main__.py"]["type"] == "bin"
    assert items["src/app.py"]["type"] == "file"
    assert items["src"]["type"] == "dir"
    assert not [p for p in items if p.startswith((".git/", "__pycache__/"))]

    record = store.latest_artifact(run_id, "delivery_manifest")
    assert record["kind"] == "delivery_manifest"
    body = _manifest_body(run_id)
    assert body["run_id"] == run_id
    assert body["entry"] == "__main__.py"
    assert body["release"] == {}
    # verify 的交付校验认 declarations 键，清单不能被它当成"解析不出来的坏正文"
    assert {"path": "README.md", "type": "file"} in body["declarations"]


@needs_git
def test_run_package_builds_zip_sums_tag_and_release_md(run_ctx: tuple[str, int]) -> None:
    """出包全链路：zip 真实产出并排除缓存、SHA256SUMS 与摘要一致、tag 存在、RELEASE.md 四节。"""
    run_id, node_id = run_ctx
    workspace = store.workspace_dir(run_id)
    _write_trio(workspace)
    (workspace / "src").mkdir()
    (workspace / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (workspace / "__pycache__").mkdir()
    (workspace / "__pycache__" / "app.cpython-313.pyc").write_bytes(b"\x00")

    result = asyncio.run(run_package(_ctx(run_id, node_id,
                                          release={"name": "app", "version": "0.1.0"})))

    release = result["release"]
    assert result["summary"] == f"发布包 dist/app-v0.1.0.zip（sha256 前 12 位 " \
                                f"{release['sha256'][:12]}…，tag v0.1.0）"
    assert release["tag"] == "v0.1.0"
    assert release["zip"] == "dist/app-v0.1.0.zip"
    assert result["artifact"]["kind"] == "delivery_manifest"

    archive = workspace / "dist" / "app-v0.1.0.zip"
    assert archive.is_file()
    assert release["size"] == archive.stat().st_size
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert release["sha256"] == digest

    with zipfile.ZipFile(archive) as zf:
        names = zf.namelist()
        assert zf.read("README.md").decode("utf-8").startswith("# demo")
    assert {"README.md", "docs/INSTALL.md", "__main__.py", "src/app.py"} <= set(names)
    assert not [n for n in names if n.startswith((".git/", "__pycache__/", "dist/"))]

    sums = (workspace / "dist" / "SHA256SUMS").read_text(encoding="utf-8")
    assert sums == f"{digest}  app-v0.1.0.zip\n"

    tags = subprocess.run(["git", "-C", str(workspace), "tag", "-l"],
                          capture_output=True, text=True, check=True)
    assert "v0.1.0" in tags.stdout.splitlines()

    release_md = (workspace / "dist" / "RELEASE.md").read_text(encoding="utf-8")
    for section in ("## Install", "## Usage", "## Verify", "## Known-limits"):
        assert section in release_md
    assert digest in release_md
    assert "v0.1.0" in release_md
    assert run_id in release_md
    assert "app-v0.1.0.zip" in release_md

    manifest = _manifest_body(run_id)
    assert manifest["release"] == {
        "zip": "dist/app-v0.1.0.zip", "sha256": digest, "tag": "v0.1.0",
        "size": archive.stat().st_size,
    }
    assert manifest["paths"], "清单不该是空的"
    assert store.latest_artifact(run_id, "delivery_manifest")["version"] == 2
    kinds = {item["kind"] for item in store.list_artifacts(run_id)}
    assert kinds == {"delivery_manifest"}


@needs_git
def test_rerun_keeps_single_tag_at_head(run_ctx: tuple[str, int]) -> None:
    """重跑同版本：tag 不重复、不挪位置，包还是能重新产出来。"""
    run_id, node_id = run_ctx
    workspace = store.workspace_dir(run_id)
    _write_trio(workspace)

    first = asyncio.run(run_package(_ctx(run_id, node_id)))
    second = asyncio.run(run_package(_ctx(run_id, node_id)))
    assert first["release"]["tag"] == second["release"]["tag"]

    tags = subprocess.run(["git", "-C", str(workspace), "tag", "-l"],
                          capture_output=True, text=True, check=True)
    assert tags.stdout.splitlines().count("v0.1.0") == 1
    head = subprocess.run(["git", "-C", str(workspace), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    tagged = subprocess.run(
        ["git", "-C", str(workspace), "rev-parse", "refs/tags/v0.1.0^{commit}"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert tagged == head
    assert (workspace / "dist" / first["release"]["zip"].split("/")[-1]).is_file()


@needs_git
def test_run_package_fails_before_packaging_when_trio_incomplete(
    run_ctx: tuple[str, int],
) -> None:
    """三件套不全时硬失败，且不许留下半截发布包。"""
    run_id, node_id = run_ctx
    workspace = store.workspace_dir(run_id)
    _write_trio(workspace, install=None)

    with pytest.raises(NodeFailureError) as excinfo:
        asyncio.run(run_package(_ctx(run_id, node_id,
                                    release={"name": "app", "version": "0.1.0"})))
    assert excinfo.value.fatal is True
    assert "docs/INSTALL.md" in str(excinfo.value)
    assert not (workspace / "dist" / "app-v0.1.0.zip").exists()


@needs_git
def test_default_name_follows_project_metadata(run_ctx: tuple[str, int]) -> None:
    """不配 ``release.name`` 时取 pyproject 的项目名：绝不能让「workspace-v0.1.0.zip」发出去。"""
    run_id, node_id = run_ctx
    workspace = store.workspace_dir(run_id)
    _write_trio(workspace)
    (workspace / "pyproject.toml").write_text('[project]\nname = "demo-tool"\n', encoding="utf-8")

    result = asyncio.run(run_package(_ctx(run_id, node_id)))

    assert result["release"]["zip"] == "dist/demo-tool-v0.1.0.zip"


def test_default_name_without_metadata_is_app(tmp_path: Path) -> None:
    """既没配名字也没有项目元数据：退成 app；工作区目录名 workspace 不算产品名。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    assert _release_target({}, workspace) == ("app", "0.1.0")
    assert _release_target({"release": {"name": "demo"}}, workspace) == ("demo", "0.1.0")
