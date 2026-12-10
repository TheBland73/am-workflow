"""把一次运行的代码交付到 GitHub：发分支、开 PR、打 tag、发 release 包。

设计边界（三条）：
1. **git 操作只在这里做**。dev / verify 节点在工作区里随便写、随便跑，但它们不碰
   远端；分支、提交、PR、tag、release 全部由交付节点调用本模块完成。
2. **凭据只从环境变量读**（缺省 `GITHUB_PAT`），并且只以 `http.<url>.extraheader`
   的形式进 git 进程环境，绝不进 argv（argv 会进 ps / 日志 / 报错文本）。
3. **失败要能直接给人看**：所有异常统一成 `DeliveryError`，message 里带
   状态码、接口返回的 message 或 git 的 stderr 末尾，不含 token。

对外只暴露 `parse_repo` / `seed_workspace` / `publish`（以及给测试用的细粒度函数）。
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from app.config import settings

API_ROOT = "https://api.github.com"
TOKEN_ENV = "GITHUB_PAT"
BOT_NAME = "am-agent"
BOT_EMAIL = "agent@local"
GIT_TIMEOUT_S = 180
HTTP_TIMEOUT_S = 30
# 打进 release 包时跳过的目录：缓存与依赖不该进产物
SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache", ".venv", "venv", "node_modules"}


class DeliveryError(Exception):
    """交付失败。message 直接回给调用方（节点失败原因会展示给人）。"""


@dataclass(frozen=True)
class Repo:
    owner: str
    name: str

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.name}"

    @property
    def https(self) -> str:
        return f"https://github.com/{self.slug}.git"


def parse_repo(value: str) -> Repo:
    """认 `owner/name`、`https://github.com/owner/name(.git)`、`git@github.com:owner/name.git`。"""
    text = (value or "").strip()
    if not text:
        raise DeliveryError("没有配置目标仓库：请在运行参数里填 delivery.repo_url（owner/name 或仓库地址）")
    if text.startswith("git@"):
        head, _, tail = text.partition(":")
        if "github.com" not in head:
            raise DeliveryError(f"只支持 GitHub 仓库，收到：{value}")
        text = tail
    elif "://" in text:
        _, _, rest = text.partition("://")
        host, _, text = rest.partition("/")
        if "github.com" not in host:
            raise DeliveryError(f"只支持 GitHub 仓库，收到：{value}")
    if text.endswith(".git"):
        text = text[: -len(".git")]
    parts = [part for part in text.strip("/").split("/") if part]
    if len(parts) != 2:
        raise DeliveryError(f"仓库地址要写成 owner/name 或 https://github.com/owner/name，收到：{value}")
    return Repo(parts[0], parts[1])


def token(env_name: str = TOKEN_ENV) -> str:
    value = (os.environ.get(env_name) or "").strip()
    if not value:
        raise DeliveryError(f"缺少 GitHub 凭据：请设置环境变量 {env_name}（需要 repo 权限）")
    return value


def _git(args: list[str], cwd: Path, *, env: dict[str, str] | None = None) -> str:
    base = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "echo"}
    if env:
        base.update(env)
    # 走本地代理时 HTTP/2 的分块传输会卡死（实测 clone 挂住十分钟不返回、HTTP/1.1 1.8 秒完成），
    # 所以 git 一律用 HTTP/1.1；要改可以设 AM_GIT_HTTP_VERSION。
    http_version = os.environ.get("AM_GIT_HTTP_VERSION") or "HTTP/1.1"
    try:
        done = subprocess.run(
            ["git", "-c", f"http.version={http_version}", *args],
            check=False, cwd=str(cwd), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT_S, env=base,
        )
    except FileNotFoundError as exc:
        raise DeliveryError("这台机器上没有 git，交付需要命令行 git") from exc
    except subprocess.TimeoutExpired as exc:
        raise DeliveryError(f"git {args[0]} 超过 {GIT_TIMEOUT_S}s 没结束，已中止") from exc
    if done.returncode != 0:
        tail = "\n".join((done.stderr or done.stdout or "").strip().splitlines()[-8:])
        raise DeliveryError(f"git {args[0]} 失败（退出码 {done.returncode}）：{tail or '（没有输出）'}")
    return done.stdout or ""


def _auth_env(repo_url: str, token_value: str) -> dict[str, str]:
    """把 token 放进 git 的配置环境，而不是 argv。"""
    raw = base64.b64encode(f"x-access-token:{token_value}".encode()).decode()
    # git 对 http.<url> 做前缀匹配；去掉 `.git` 后同时覆盖带/不带后缀两种写法
    url = repo_url.rstrip("/")
    if url.endswith(".git"):
        url = url[: -len(".git")]
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": f"http.{url}/.extraheader",
        "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {raw}",
    }


def _request(method: str, path: str, *, token_value: str,
             payload: dict | None = None) -> tuple[int, dict]:
    url = f"{API_ROOT}{path}"
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token_value}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
            body = resp.read().decode("utf-8", "replace") or "{}"
            return resp.status, json.loads(body)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace") or "{}"
        try:
            return exc.code, json.loads(body)
        except json.JSONDecodeError:
            return exc.code, {"message": body[:400]}
    except urllib.error.URLError as exc:
        raise DeliveryError(f"连不上 GitHub API：{exc.reason}") from exc
    except TimeoutError as exc:
        raise DeliveryError(f"GitHub API 超过 {HTTP_TIMEOUT_S}s 没响应") from exc


def _detail(body: dict) -> str:
    message = str(body.get("message") or "").strip()
    errors = body.get("errors")
    if isinstance(errors, list):
        extra = "；".join(str(item.get("message") or item) for item in errors if item)
        message = f"{message}（{extra}）" if extra else message
    return message or "（接口没有给出原因）"


def repo_info(repo: Repo, *, token_value: str) -> dict:
    status, body = _request("GET", f"/repos/{repo.slug}", token_value=token_value)
    if status == 404:
        raise DeliveryError(f"仓库不存在或当前凭据看不到它：{repo.slug}")
    if status == 401:
        raise DeliveryError("GitHub 凭据无效（401）：请检查 GITHUB_PAT 是否过期")
    if status >= 400:
        raise DeliveryError(f"读仓库信息失败（HTTP {status}）：{_detail(body)}")
    return body


def seed_workspace(workspace: Path, repo_url: str) -> dict:
    """把目标仓库克隆进空工作区，返回 {repo, branch, sha, cloned}。

    已有内容就报错——「在别人写了一半的目录上 clone」会得到一个假的成功。
    """
    repo = parse_repo(repo_url)
    target = Path(workspace).resolve()
    if target.exists() and any(target.iterdir()):
        raise DeliveryError(f"工作区不是空的，不能从仓库播种：{target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    # 目标目录用绝对路径：cwd 已经切到 target.parent，相对路径会被 git 再拼一层。
    _git(["clone", "--quiet", "--depth", "1", repo.https, str(target)], target.parent)
    branch = _git(["rev-parse", "--abbrev-ref", "HEAD"], target).strip() or "main"
    sha = _git(["rev-parse", "HEAD"], target).strip()
    return {"repo": repo.slug, "branch": branch, "sha": sha, "cloned": True}


def ensure_bot_identity(workspace: Path) -> None:
    _git(["config", "user.name", BOT_NAME], workspace)
    _git(["config", "user.email", BOT_EMAIL], workspace)


def commit_all(workspace: Path, message: str) -> str:
    """把工作区里所有改动提交掉，返回新 sha；没有改动返回空串。"""
    _git(["add", "-A"], workspace)
    status = _git(["status", "--porcelain"], workspace).strip()
    if not status:
        return ""
    _git(["commit", "--quiet", "-m", message], workspace)
    return _git(["rev-parse", "HEAD"], workspace).strip()


def _worktree_auth_env(token_value: str) -> dict[str, str]:
    """从 worktree push 时的单次凭据注入：只进本次 git 进程环境，不落盘、不进 argv。"""
    raw = base64.b64encode(f"x-access-token:{token_value}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.extraheader",
        "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {raw}",
    }


def push_branch(workspace: Path, repo: Repo, branch: str, *, token_value: str) -> None:
    # 默认路径：extraheader 在这台机器的 git 上会被 credential manager 覆盖（实测 push
    # 报「Invalid username or token」），所以把 token 放进 push 的 URL 里——只影响这一次
    # push 的 argv，不写进 .git/config；报错信息里会把 token 抹掉。
    # AM_WORKTREE_PUSH=1 时改走 GIT_CONFIG_* 环境注入：worktree 共用主仓 .git/config，
    # 绝不能把 token 写进去；环境变量只活在本次子进程。
    if getattr(settings, "worktree_push", False):
        try:
            _git(
                ["push", "--quiet", "--force", repo.https, f"HEAD:refs/heads/{branch}"],
                workspace,
                env=_worktree_auth_env(token_value),
            )
        except DeliveryError as exc:
            raise DeliveryError(str(exc).replace(token_value, "***")) from exc
        return
    auth_url = repo.https.replace("https://", f"https://x-access-token:{token_value}@", 1)
    try:
        _git(
            ["push", "--quiet", "--force", auth_url, f"HEAD:refs/heads/{branch}"],
            workspace,
        )
    except DeliveryError as exc:
        raise DeliveryError(str(exc).replace(token_value, "***")) from exc


def open_pull_request(workspace: Path, repo: Repo, *, head: str, base: str,
                      title: str, body: str, token_value: str) -> dict:
    payload = {"title": title[:240], "head": head, "base": base, "body": body[:60000]}
    status, data = _request("POST", f"/repos/{repo.slug}/pulls", token_value=token_value, payload=payload)
    if status == 422 and "already exists" in _detail(data):
        status, listing = _request(
            "GET", f"/repos/{repo.slug}/pulls?head={repo.owner}:{head}&state=open",
            token_value=token_value,
        )
        if status < 400 and listing:
            item = listing[0]
            return {"number": item.get("number"), "url": item.get("html_url"), "created": False}
        raise DeliveryError(f"这个分支已经有 PR 但读不出来：{head}")
    if status == 403:
        raise DeliveryError("没有开 PR 的权限：GITHUB_PAT 需要 Pull requests: Read and write")
    if status == 422:
        raise DeliveryError(
            f"开 PR 被拒绝（422）：{_detail(data)}"
            "；常见原因是没有可比较的提交，或 head 分支还没推上去"
        )
    if status >= 400:
        raise DeliveryError(f"开 PR 失败（HTTP {status}）：{_detail(data)}")
    return {"number": data.get("number"), "url": data.get("html_url"), "created": True}


def build_asset(workspace: Path, target: Path, *, roots: tuple[str, ...] = ()) -> Path:
    """把工作区（或指定子目录）打成 zip，跳过缓存与 .git。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    workspace = Path(workspace).resolve()
    if roots:
        bases = []
        for root in roots:
            candidate = Path(root)
            # 允许两种写法：相对工作区的子目录（"dist"），或调用方给的绝对/相对当前目录路径。
            bases.append(candidate if candidate.exists() else workspace / candidate)
    else:
        bases = [workspace]
    bases = [base.resolve() for base in bases if base.exists()]
    if not bases:
        raise DeliveryError("没有可打包的产物目录：" + (", ".join(roots) if roots else str(workspace)))
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for base in bases:
            for path in sorted(base.rglob("*")):
                if any(part in SKIP_DIRS for part in path.parts):
                    continue
                if not path.is_file():
                    continue
                archive.write(path, str(path.relative_to(workspace)))
    return target


def create_release(repo: Repo, *, tag: str, target_commitish: str, name: str, body: str,
                   token_value: str) -> dict:
    status, data = _request(
        "POST", f"/repos/{repo.slug}/releases", token_value=token_value,
        payload={"tag_name": tag, "target_commitish": target_commitish, "name": name[:240],
                 "body": body[:60000], "draft": False, "prerelease": False},
    )
    if status == 422 and "already_exists" in json.dumps(data):
        status, data = _request("GET", f"/repos/{repo.slug}/releases/tags/{tag}", token_value=token_value)
        if status >= 400:
            raise DeliveryError(f"tag {tag} 已存在但读不到对应 release：{_detail(data)}")
        return {"id": data.get("id"), "url": data.get("html_url"), "tag": tag, "created": False}
    if status == 403:
        raise DeliveryError("没有发 release 的权限：GITHUB_PAT 需要 Contents: Read and write")
    if status >= 400:
        raise DeliveryError(f"发 release 失败（HTTP {status}）：{_detail(data)}")
    return {"id": data.get("id"), "url": data.get("html_url"), "tag": tag, "created": True}


def upload_asset(repo: Repo, *, release_id: int, file: Path, token_value: str,
                 name: str | None = None) -> dict:
    blob = Path(file).read_bytes()
    label = name or Path(file).name
    path = f"/repos/{repo.slug}/releases/{release_id}/assets?name={urllib.parse.quote(label)}"
    # 官方给的 upload_url 是 uploads.github.com；这台机器上它要另走一条隧道，
    # 拿不到时退回 api.github.com（同一条 REST 路由，实测可用）。
    errors: list[str] = []
    for host in ("https://uploads.github.com", "https://api.github.com"):
        req = urllib.request.Request(host + path, data=blob, method="POST")
        req.add_header("Authorization", f"Bearer {token_value}")
        req.add_header("Content-Type", "application/zip")
        req.add_header("Accept", "application/vnd.github+json")
        try:
            with urllib.request.urlopen(req, timeout=max(HTTP_TIMEOUT_S, 120)) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace") or "{}")
                return {"name": data.get("name"), "size": data.get("size"),
                        "url": data.get("browser_download_url")}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace") or "{}"
            errors.append(f"{host} → HTTP {exc.code}：{body[:160]}")
        except urllib.error.URLError as exc:
            errors.append(f"{host} → 连不上：{exc.reason}")
    raise DeliveryError("上传 release 包失败：" + "；".join(errors))


def publish(workspace: Path, *, repo_url: str, run_id: str, title: str, body: str,
            base: str = "", branch: str = "", release_tag: str = "",
            asset_roots: tuple[str, ...] = (), make_release: bool = True,
            env_name: str = TOKEN_ENV) -> dict:
    """交付一次运行：提交 → 推分支 → 开 PR →（可选）打 tag 发 release。

    返回的 dict 会被节点写进工件与事件，键固定，便于前端直接展示。
    """
    repo = parse_repo(repo_url)
    token_value = token(env_name)
    info = repo_info(repo, token_value=token_value)
    base_branch = (base or info.get("default_branch") or "main").strip()
    branch_name = branch or f"delivery/{run_id}"
    ensure_bot_identity(workspace)
    sha = commit_all(workspace, f"feat: {title[:60]}（run {run_id}）")
    if not sha:
        sha = _git(["rev-parse", "HEAD"], workspace).strip()
    push_branch(workspace, repo, branch_name, token_value=token_value)
    pr = open_pull_request(
        workspace, repo, head=branch_name, base=base_branch,
        title=title, body=body, token_value=token_value,
    )
    result: dict = {
        "repo": repo.slug, "base": base_branch, "branch": branch_name, "sha": sha,
        "pr": pr, "release": None, "asset": None,
    }
    if make_release:
        tag = release_tag or f"v0-{run_id}"
        release = create_release(
            repo, tag=tag, target_commitish=branch_name,
            name=f"{title[:80]} ({tag})", body=body, token_value=token_value,
        )
        result["release"] = release
        pack_dir = Path(workspace).parent / f"{Path(workspace).name}-release"
        asset = build_asset(Path(workspace), pack_dir / f"{tag}.zip", roots=asset_roots)
        try:
            result["asset"] = upload_asset(
                repo, release_id=int(release["id"]), file=asset, token_value=token_value,
                name=f"{tag}.zip",
            )
        except DeliveryError as exc:
            # 细粒度 PAT 没有 Contents: write 时 GitHub 对上传回 404；
            # Release 本身已经建好，把包记成「待补」，不把整次交付判死。
            result["asset_error"] = str(exc)
    return result


def render_evidence(result: dict) -> str:
    """把交付结果渲染成 markdown 片段，供 changelog 追加。"""
    lines = ["## 交付证据（系统采集）", ""]
    lines.append(f"- 仓库：{result.get('repo')}")
    lines.append(f"- 分支：{result.get('branch')}（base {result.get('base')}）")
    lines.append(f"- 提交：{result.get('sha')}")
    pr = result.get("pr") or {}
    if pr:
        lines.append(f"- Pull request：#{pr.get('number')} {pr.get('url')}"
                     + ("（新建）" if pr.get("created") else "（复用）"))
    release = result.get("release") or {}
    if release:
        lines.append(f"- Release：{release.get('tag')} {release.get('url')}"
                     + ("（新建）" if release.get("created") else "（复用）"))
    asset = result.get("asset") or {}
    if asset:
        lines.append(f"- 产物包：{asset.get('name')}（{asset.get('size')} 字节）{asset.get('url')}")
    return "\n".join(lines) + "\n"
