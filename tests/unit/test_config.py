"""config 领域包的单测：只通过包根公开入口 Config / load_config 断言。"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

import se
from se.config import Config, load_config

pytestmark = pytest.mark.unit


def test_load_config_defaults_when_file_missing(tmp_path: Path) -> None:
    config = load_config(tmp_path / "se.toml")

    assert isinstance(config, Config)
    assert config == Config()
    assert config.run.max_concurrency == 3
    assert config.run.attempt_limit == 3
    assert config.timeouts.coding_s == 1800
    assert config.ui.host == "127.0.0.1"
    assert config.ui.port == 4173
    assert config.paths.worktrees_dir == ".se/worktrees"
    assert config.harness.default == "claude"
    assert config.log.level == "info"


def test_load_config_overrides_only_declared_keys(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text(
        """[run]
max_concurrency = 1

[timeouts]
coding_s = 60

[paths]
runs_dir = "out/runs"
""",
        encoding="utf-8",
    )

    config = load_config(config_path)

    assert config.run.max_concurrency == 1
    assert config.run.attempt_limit == 3
    assert config.timeouts.coding_s == 60
    assert config.timeouts.probe_s == 900
    assert config.paths.runs_dir == "out/runs"
    assert config.paths.roles_dir == "roles"


def test_load_config_rejects_non_positive_timeout(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text("[timeouts]\nreview_s = 0\n", encoding="utf-8")

    with pytest.raises(ValueError, match="timeouts.review_s"):
        load_config(config_path)


def test_load_config_rejects_non_integer_timeout(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text('[timeouts]\nreview_s = "600"\n', encoding="utf-8")

    with pytest.raises(TypeError, match="timeouts.review_s"):
        load_config(config_path)


def test_load_config_rejects_bool_for_integer(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text("[run]\nmax_concurrency = true\n", encoding="utf-8")

    with pytest.raises(TypeError, match="run.max_concurrency"):
        load_config(config_path)


@pytest.mark.parametrize(
    ("section", "key", "literal"),
    [
        ("paths", "runs_dir", "3"),
        ("harness", "default", "true"),
        ("log", "level", "5"),
        ("git", "bin", "[]"),
        ("ui", "assets_dir", "false"),
    ],
)
def test_load_config_rejects_non_string_value(
    tmp_path: Path, section: str, key: str, literal: str
) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text(f"[{section}]\n{key} = {literal}\n", encoding="utf-8")

    with pytest.raises(TypeError, match=f"{section}.{key}"):
        load_config(config_path)


@pytest.mark.parametrize(
    ("section", "key"),
    [
        ("paths", "runs_dir"),
        ("paths", "worktrees_dir"),
        ("harness", "claude_bin"),
        ("log", "level"),
        ("ui", "assets_dir"),
    ],
)
def test_load_config_rejects_empty_string(tmp_path: Path, section: str, key: str) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text(f'[{section}]\n{key} = ""\n', encoding="utf-8")

    with pytest.raises(ValueError, match=f"{section}.{key}"):
        load_config(config_path)


def _pyproject_version() -> str:
    """稳妥地从仓库根定位 ``pyproject.toml``，避免断言抄字面量版本号。"""
    for directory in Path(__file__).resolve().parents:
        candidate = directory / "pyproject.toml"
        if candidate.is_file():
            with candidate.open("rb") as stream:
                return str(tomllib.load(stream)["project"]["version"])
    raise AssertionError("找不到仓库根 pyproject.toml")


def test_package_root_exposes_version_matching_pyproject() -> None:
    assert se.__version__ == _pyproject_version()


def test_load_config_without_path_reads_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "se.toml").write_text("[run]\nmax_concurrency = 2\n", encoding="utf-8")

    assert load_config().run.max_concurrency == 2


def test_load_config_without_path_defaults_when_file_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    assert load_config() == Config()


def test_load_config_rejects_unknown_section(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text("[unknown]\nvalue = 1\n", encoding="utf-8")

    with pytest.raises(ValueError, match="未知配置节：unknown"):
        load_config(config_path)


def test_load_config_rejects_non_table_section(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text("run = 1\n", encoding="utf-8")

    with pytest.raises(ValueError, match="配置节 'run' 必须是表"):
        load_config(config_path)


def test_load_config_rejects_unknown_key(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text("[run]\nworkers = 2\n", encoding="utf-8")

    with pytest.raises(ValueError, match="未知配置键：run.workers"):
        load_config(config_path)


def test_load_config_rejects_port_above_65535(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text("[ui]\nport = 65536\n", encoding="utf-8")

    with pytest.raises(ValueError, match="ui.port"):
        load_config(config_path)


def test_load_config_accepts_port_upper_bound(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text("[ui]\nport = 65535\n", encoding="utf-8")

    assert load_config(config_path).ui.port == 65535


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "localhost", "::"])
def test_load_config_rejects_non_loopback_host(tmp_path: Path, host: str) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text(f'[ui]\nhost = "{host}"\n', encoding="utf-8")

    with pytest.raises(ValueError, match="ui.host"):
        load_config(config_path)


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.2", "::1"])
def test_load_config_accepts_loopback_host(tmp_path: Path, host: str) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text(f'[ui]\nhost = "{host}"\n', encoding="utf-8")

    assert load_config(config_path).ui.host == host


def test_load_config_rejects_non_string_host(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text("[ui]\nhost = 8080\n", encoding="utf-8")

    with pytest.raises(TypeError, match="ui.host"):
        load_config(config_path)


def test_load_config_accepts_utf8_bom(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_bytes(b"\xef\xbb\xbf[run]\nmax_concurrency = 2\n")

    assert load_config(config_path).run.max_concurrency == 2


def test_model_defaults_keep_anthropic_and_unset_overrides(tmp_path: Path) -> None:
    model = load_config(tmp_path / "missing.toml").model

    assert model.provider == "anthropic"
    assert model.base_url is None
    assert model.name is None
    assert model.api_key_env is None


def test_load_config_accepts_openai_model_block(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text(
        "\n".join(
            [
                "[model]",
                'provider = "openai"',
                'base_url = "http://127.0.0.1:41998/v1"',
                'name = "deepseek-chat"',
                'api_key_env = "DEEPSEEK_API_KEY"',
                "",
            ]
        ),
        encoding="utf-8",
    )

    model = load_config(config_path).model

    assert model.provider == "openai"
    assert model.base_url == "http://127.0.0.1:41998/v1"
    assert model.name == "deepseek-chat"
    assert model.api_key_env == "DEEPSEEK_API_KEY"


def test_load_config_rejects_unknown_model_provider(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text('[model]\nprovider = "gemini"\n', encoding="utf-8")

    with pytest.raises(ValueError, match="model.provider"):
        load_config(config_path)


@pytest.mark.parametrize("key", ["base_url", "name", "api_key_env"])
def test_load_config_rejects_non_string_model_override(tmp_path: Path, key: str) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text(f"[model]\n{key} = 3\n", encoding="utf-8")

    with pytest.raises(TypeError, match=f"model.{key}"):
        load_config(config_path)


@pytest.mark.parametrize("key", ["base_url", "name", "api_key_env"])
def test_load_config_rejects_empty_model_override(tmp_path: Path, key: str) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text(f'[model]\n{key} = ""\n', encoding="utf-8")

    with pytest.raises(ValueError, match=f"model.{key}"):
        load_config(config_path)


def test_roles_defaults_are_disabled(tmp_path: Path) -> None:
    roles = load_config(tmp_path / "missing.toml").roles

    assert roles.variants_dir is None
    assert roles.enabled == ()
    assert roles.coding_role is None
    assert roles.rework_role is None
    assert roles.review_role is None


def test_load_config_accepts_roles_block(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text(
        "\n".join(
            [
                "[roles]",
                'variants_dir = "examples/role-variants"',
                'enabled = ["reviewer-strict", "coder-python"]',
                'coding_role = "coder-python"',
                'review_role = "reviewer-strict"',
                "",
            ]
        ),
        encoding="utf-8",
    )

    roles = load_config(config_path).roles

    assert roles.variants_dir == "examples/role-variants"
    assert roles.enabled == ("reviewer-strict", "coder-python")
    assert roles.coding_role == "coder-python"
    assert roles.rework_role is None
    assert roles.review_role == "reviewer-strict"


def test_load_config_rejects_enabled_variants_without_dir(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text('[roles]\nenabled = ["reviewer-strict"]\n', encoding="utf-8")

    with pytest.raises(ValueError, match="roles.variants_dir"):
        load_config(config_path)


def test_load_config_rejects_bad_roles_types(tmp_path: Path) -> None:
    config_path = tmp_path / "se.toml"
    config_path.write_text('[roles]\nenabled = "reviewer-strict"\n', encoding="utf-8")

    with pytest.raises(TypeError, match="roles.enabled"):
        load_config(config_path)
