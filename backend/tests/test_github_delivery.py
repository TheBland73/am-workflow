"""交付到 GitHub 的单元用例：地址解析、凭据不外泄、PR 复用、release 组装。"""

from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.engine import github_delivery as gd


def test_parse_repo_accepts_four_forms() -> None:
    assert gd.parse_repo("owner/name").slug == "owner/name"
    assert gd.parse_repo("https://github.com/owner/name.git").slug == "owner/name"
    assert gd.parse_repo("https://github.com/owner/name").slug == "owner/name"
    assert gd.parse_repo("git@github.com:owner/name.git").slug == "owner/name"


def test_parse_repo_rejects_junk() -> None:
    for bad in ("", "owner", "https://gitlab.com/a/b", "a/b/c"):
        with pytest.raises(gd.DeliveryError):
            gd.parse_repo(bad)


def test_token_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_PAT", raising=False)
    with pytest.raises(gd.DeliveryError, match="GITHUB_PAT"):
        gd.token()


def test_auth_env_keeps_token_out_of_argv() -> None:
    env = gd._auth_env("https://github.com/o/r.git", "secret-token")
    assert env["GIT_CONFIG_COUNT"] == "1"
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/o/r/.extraheader"
    value = env["GIT_CONFIG_VALUE_0"]
    assert "secret-token" not in value
    decoded = base64.b64decode(value.split()[-1]).decode()
    assert decoded == "x-access-token:secret-token"


def test_seed_workspace_refuses_non_empty(tmp_path: Path) -> None:
    (tmp_path / "x.txt").write_text("x", encoding="utf-8")
    with pytest.raises(gd.DeliveryError, match="不是空的"):
        gd.seed_workspace(tmp_path, "owner/name")


def test_publish_runs_the_expected_steps(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[str] = []

    monkeypatch.setattr(gd, "token", lambda env_name=gd.TOKEN_ENV: "tok")
    monkeypatch.setattr(gd, "repo_info", lambda repo, *, token_value: {"default_branch": "trunk"})
    monkeypatch.setattr(gd, "ensure_bot_identity", lambda workspace: calls.append("identity"))
    monkeypatch.setattr(gd, "commit_all", lambda workspace, message: calls.append("commit") or "sha1")
    monkeypatch.setattr(gd, "push_branch", lambda ws, repo, branch, *, token_value: calls.append(f"push:{branch}"))
    monkeypatch.setattr(
        gd, "open_pull_request",
        lambda ws, repo, *, head, base, title, body, token_value: calls.append(f"pr:{head}->{base}:{title}")
        or {"number": 7, "url": "u", "created": True},
    )
    monkeypatch.setattr(
        gd, "create_release",
        lambda repo, *, tag, target_commitish, name, body, token_value: calls.append(f"release:{tag}@{target_commitish}")
        or {"id": 3, "url": "r", "tag": tag, "created": True},
    )
    monkeypatch.setattr(
        gd, "upload_asset",
        lambda repo, *, release_id, file, token_value, name=None: calls.append(f"asset:{release_id}:{name}")
        or {"name": name, "size": 12, "url": "a"},
    )

    result = gd.publish(tmp_path, repo_url="owner/name", run_id="r1", title="做点事", body="正文")

    assert calls == ["identity", "commit", "push:delivery/r1", "pr:delivery/r1->trunk:做点事",
                     "release:v0-r1@delivery/r1", "asset:3:v0-r1.zip"]
    assert result["sha"] == "sha1"
    assert result["pr"]["number"] == 7
    assert result["release"]["tag"] == "v0-r1"
    assert result["asset"]["name"] == "v0-r1.zip"


def test_publish_skips_release_when_asked(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(gd, "token", lambda env_name=gd.TOKEN_ENV: "tok")
    monkeypatch.setattr(gd, "repo_info", lambda repo, *, token_value: {"default_branch": "main"})
    monkeypatch.setattr(gd, "ensure_bot_identity", lambda workspace: None)
    monkeypatch.setattr(gd, "commit_all", lambda workspace, message: "sha2")
    monkeypatch.setattr(gd, "push_branch", lambda ws, repo, branch, *, token_value: None)
    monkeypatch.setattr(gd, "open_pull_request", lambda *a, **k: {"number": 1, "url": "u", "created": False})
    monkeypatch.setattr(gd, "create_release", lambda *a, **k: pytest.fail("不该发 release"))

    result = gd.publish(tmp_path, repo_url="owner/name", run_id="r1", title="t", body="b",
                        make_release=False)
    assert result["release"] is None
    assert result["pr"]["created"] is False


def test_open_pr_reuses_existing(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = [
        (422, {"message": "Validation Failed", "errors": [{"message": "A pull request already exists"}]}),
        (200, [{"number": 9, "html_url": "https://github.com/o/r/pull/9"}]),
    ]

    def fake_request(method: str, path: str, *, token_value: str, payload: dict | None = None):
        assert token_value == "tok"
        return responses.pop(0)

    monkeypatch.setattr(gd, "_request", fake_request)
    pr = gd.open_pull_request(Path("."), gd.Repo("o", "r"), head="delivery/r1",
                              base="main", title="t", body="b", token_value="tok")
    assert pr == {"number": 9, "url": "https://github.com/o/r/pull/9", "created": False}


def test_open_pr_403_explains_permission(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gd, "_request", lambda *a, **k: (403, {"message": "Forbidden"}))
    with pytest.raises(gd.DeliveryError, match="Pull requests"):
        gd.open_pull_request(Path("."), gd.Repo("o", "r"), head="h", base="main",
                             title="t", body="b", token_value="tok")


def test_build_asset_skips_caches(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print(1)", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("x", encoding="utf-8")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "a.pyc").write_bytes(b"\x00")
    target = tmp_path.parent / "asset.zip"
    gd.build_asset(tmp_path, target)
    import zipfile

    names = zipfile.ZipFile(target).namelist()
    assert names == ["app.py"]


def test_render_evidence_lists_links() -> None:
    text = gd.render_evidence({
        "repo": "o/r", "base": "main", "branch": "delivery/r1", "sha": "abc",
        "pr": {"number": 2, "url": "https://github.com/o/r/pull/2", "created": True},
        "release": {"tag": "v0-r1", "url": "https://github.com/o/r/releases/tag/v0-r1", "created": True},
        "asset": {"name": "v0-r1.zip", "size": 10, "url": "https://x/v0-r1.zip"},
    })
    assert "P/C" not in text
    assert "Pull request：#2 https://github.com/o/r/pull/2（新建）" in text
    assert "Release：v0-r1 https://github.com/o/r/releases/tag/v0-r1（新建）" in text
    assert "产物包：v0-r1.zip（10 字节）" in text
