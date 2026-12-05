"""验证适配器注册表与 artifact_check：探测优先级、注册契约、产物校验。

这一层的价值是把「按项目类型选测试命令」变成可审计的纯函数：

1. 优先级是固定的注册顺序，命中即止；``fallback`` 永远命中，所以必须最后尝试；
2. 注册表可以扩展，但重名（不同对象）直接报错，不做静默覆盖；
3. ``artifact_check`` 只做纯校验：文件非空、目录至少一个文件、声明的 entry 存在。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.engine.verify_adapters import (
    FALLBACK_COMMAND,
    FALLBACK_NAME,
    VERIFY_ADAPTERS,
    VerifyAdapter,
    artifact_check,
    command_for,
    detect_adapter,
    register_adapter,
    snapshot,
)


def _write(root: Path, name: str, text: str = "") -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# ---------------- 探测优先级 ----------------

def test_builtin_order_is_fixed():
    """优先级是契约：node → go → java → python → fallback，fallback 永远最后。"""
    assert [name for name in VERIFY_ADAPTERS if name != FALLBACK_NAME] == [
        "node", "go", "java", "python",
    ]
    assert list(VERIFY_ADAPTERS)[-1] == FALLBACK_NAME


def test_node_wins_over_python(tmp_path):
    _write(tmp_path, "package.json", '{"scripts": {"test": "jest"}}')
    _write(tmp_path, "pyproject.toml")

    assert detect_adapter(tmp_path) == ("node", "package.json:scripts.test")


def test_go_wins_over_java(tmp_path):
    _write(tmp_path, "go.mod")
    _write(tmp_path, "pom.xml")

    assert detect_adapter(tmp_path) == ("go", "go.mod")


def test_java_wins_over_python(tmp_path):
    _write(tmp_path, "pom.xml")
    _write(tmp_path, "pyproject.toml")

    assert detect_adapter(tmp_path) == ("java", "pom.xml")


def test_python_markers_report_the_first_hit(tmp_path):
    _write(tmp_path, "setup.py")
    _write(tmp_path, "pytest.ini")

    assert detect_adapter(tmp_path) == ("python", "setup.py")


def test_python_tests_directory_is_a_marker(tmp_path):
    (tmp_path / "tests").mkdir()

    assert detect_adapter(tmp_path) == ("python", "tests/")


def test_empty_workspace_falls_back(tmp_path):
    assert detect_adapter(tmp_path) == (FALLBACK_NAME, "未发现已知项目标记")


def test_registered_adapter_is_not_shadowed_by_fallback(monkeypatch, tmp_path):
    """fallback 永远命中，新注册的适配器仍必须先被尝试。"""
    _write(tmp_path, "custom.marker")

    class Custom:
        description = "自定义项目"

        def detect(self, workspace: Path) -> str | None:
            return "custom.marker" if (workspace / "custom.marker").is_file() else None

        def command(self, workspace: Path) -> str:
            return "custom test"

    monkeypatch.setitem(VERIFY_ADAPTERS, "custom", Custom())

    assert detect_adapter(tmp_path) == ("custom", "custom.marker")
    assert command_for("custom", tmp_path) == "custom test"


# ---------------- 命令选择 ----------------

def test_node_command_uses_test_script_when_declared(tmp_path):
    _write(tmp_path, "package.json", '{"scripts": {"test": "jest --ci"}}')

    assert command_for("node", tmp_path) == "npm test --silent"


def test_node_command_falls_back_to_run_test(tmp_path):
    _write(tmp_path, "package.json", '{"scripts": {"build": "tsc"}}')

    assert detect_adapter(tmp_path) == ("node", "package.json（未声明 scripts.test）")
    assert command_for("node", tmp_path) == "npm run test"


def test_node_command_tolerates_broken_package_json(tmp_path):
    _write(tmp_path, "package.json", "{not json")

    assert detect_adapter(tmp_path) == ("node", "package.json（无法解析 scripts，按无 test 脚本处理）")
    assert command_for("node", tmp_path) == "npm run test"


def test_java_command_depends_on_build_system(tmp_path):
    _write(tmp_path, "pom.xml")
    assert command_for("java", tmp_path) == "mvn -q test"

    (tmp_path / "pom.xml").unlink()
    _write(tmp_path, "build.gradle.kts")
    assert detect_adapter(tmp_path) == ("java", "build.gradle.kts")
    assert command_for("java", tmp_path) == "./gradlew test"


def test_python_and_fallback_commands(tmp_path):
    assert command_for("python", tmp_path) == "python -m pytest -q"
    assert command_for(FALLBACK_NAME, tmp_path) == FALLBACK_COMMAND
    assert FALLBACK_COMMAND == 'python -m unittest discover -s . -p "test_*.py"'


def test_command_for_unknown_adapter_raises(tmp_path):
    with pytest.raises(KeyError):
        command_for("nope", tmp_path)


# ---------------- 注册契约 ----------------

def test_register_rejects_object_without_methods():
    with pytest.raises(TypeError):
        register_adapter("broken", object())


def test_register_rejects_empty_name():
    with pytest.raises(ValueError):
        register_adapter("   ", VerifyAdapter("x", "", lambda ws: None, lambda ws: "x"))


def test_register_is_idempotent_for_same_object(monkeypatch, tmp_path):
    adapter = VerifyAdapter("temp-adapter", "", lambda ws: None, lambda ws: "temp test")
    monkeypatch.delitem(VERIFY_ADAPTERS, "temp-adapter", raising=False)

    assert register_adapter("temp-adapter", adapter) is adapter
    assert register_adapter("temp-adapter", adapter) is adapter
    assert command_for("temp-adapter", tmp_path) == "temp test"


def test_register_rejects_same_name_other_object(monkeypatch):
    first = VerifyAdapter("temp-adapter", "", lambda ws: None, lambda ws: "x")
    second = VerifyAdapter("temp-adapter", "", lambda ws: None, lambda ws: "y")
    monkeypatch.setitem(VERIFY_ADAPTERS, "temp-adapter", first)

    with pytest.raises(ValueError):
        register_adapter("temp-adapter", second)
    assert VERIFY_ADAPTERS["temp-adapter"] is first


def test_snapshot_is_a_read_only_copy():
    snap = snapshot()
    assert snap["order"] == list(VERIFY_ADAPTERS)
    assert snap["adapters"]["python"]["name"] == "python"

    snap["order"].append("hacked")
    snap["adapters"]["python"]["description"] = "hacked"

    fresh = snapshot()
    assert "hacked" not in fresh["order"]
    assert fresh["adapters"]["python"]["description"] != "hacked"


# ---------------- artifact_check ----------------

def test_artifact_check_accepts_non_empty_files(tmp_path):
    for kind in ("zip", "bin", "apk"):
        path = tmp_path / f"dist/app.{kind}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"payload")

        result = artifact_check([{"path": str(path), "type": kind}])

        assert result["ok"] is True
        assert result["missing"] == []
        assert result["checked"][0]["size"] == 7
        assert "产物校验通过" in result["summary"]


def test_artifact_check_rejects_missing_file(tmp_path):
    missing = tmp_path / "dist" / "app.zip"

    result = artifact_check([{"path": str(missing), "type": "zip"}])

    assert result["ok"] is False
    assert any("文件不存在" in item for item in result["missing"])
    assert "产物声明未落地" in result["summary"]


def test_artifact_check_rejects_zero_size_file(tmp_path):
    path = tmp_path / "dist" / "app.bin"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")

    result = artifact_check([{"path": str(path), "type": "bin"}])

    assert result["ok"] is False
    assert any("文件为空" in item for item in result["missing"])


def test_artifact_check_dir_requires_at_least_one_file(tmp_path):
    root = tmp_path / "dist"
    root.mkdir()

    empty = artifact_check([{"path": str(root), "type": "dir"}])
    assert empty["ok"] is False
    assert any("目录为空" in item for item in empty["missing"])

    nested = root / "assets" / "index.html"
    nested.parent.mkdir(parents=True)
    nested.write_text("hi", encoding="utf-8")

    ok = artifact_check([{"path": str(root), "type": "dir"}])
    assert ok["ok"] is True
    assert ok["checked"][0]["files"] == 1


def test_artifact_check_dir_entry_must_exist(tmp_path):
    root = tmp_path / "dist"
    root.mkdir()
    (root / "main.py").write_text("print(1)\n", encoding="utf-8")

    assert artifact_check([{"path": str(root), "type": "dir", "entry": "main.py"}])["ok"] is True
    missing = artifact_check([{"path": str(root), "type": "dir", "entry": "nope.py"}])
    assert missing["ok"] is False
    assert any("缺少入口" in item for item in missing["missing"])


def test_artifact_check_file_entry_must_exist(tmp_path):
    package = tmp_path / "dist" / "app.zip"
    package.parent.mkdir(parents=True)
    package.write_bytes(b"payload")
    entry = tmp_path / "app" / "__main__.py"
    entry.parent.mkdir(parents=True)
    entry.write_text("print(1)\n", encoding="utf-8")

    assert artifact_check(
        [{"path": str(package), "type": "zip", "entry": str(entry)}]
    )["ok"] is True
    assert artifact_check(
        [{"path": str(package), "type": "zip", "entry": str(tmp_path / "nope.py")}]
    )["ok"] is False


def test_artifact_check_rejects_bad_declarations(tmp_path):
    assert artifact_check([])["ok"] is False
    assert artifact_check([{"path": str(tmp_path), "type": "exe"}])["ok"] is False
    assert artifact_check([{"path": "", "type": "zip"}])["ok"] is False
    assert artifact_check(["not-a-dict"])["ok"] is False
